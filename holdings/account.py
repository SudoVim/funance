import datetime
from collections.abc import Iterable
from decimal import Decimal
from typing import cast

from django.db import transaction
from django_rq import job

from holdings.fidelity import ActivityParser, StatementParser, statement_filename_date
from holdings.models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountDocument,
    HoldingAccountGeneration,
    HoldingAccountPosition,
    HoldingAccountSale,
    HoldingAccountSymbolRename,
)
from holdings.positions.position import Position
from holdings.positions.position_set import PositionSet

_PRICE = Decimal("0.00000001")


@job("low")
def parse_and_sync_positions(self: HoldingAccount) -> None:
    """
    Parse positions and then sync them to the database.
    """
    positions = parse_positions(self)
    sync_positions(self, positions)


def parse_positions(self: HoldingAccount) -> PositionSet:
    """
    Parse the positions from the given :class:`HoldingAccount` into a
    :class:`PositionSet`.
    """
    statement = (
        self.documents.filter(
            document_type=HoldingAccountDocument.DocumentType.STATEMENT,
        )
        .order_by("-created_at")
        .first()
    )
    positions = PositionSet()
    if statement is not None:
        positions = StatementParser(statement).parse_positions()

    aliases = self.aliases_dict
    activities = self.documents.filter(
        document_type=HoldingAccountDocument.DocumentType.ACTIVITY,
    ).order_by("order", "created_at")
    for activity in activities:
        parser = ActivityParser(activity, account_number=self.number, aliases=aliases)
        positions = parser.parse_positions(positions)

    return positions


def latest_statement_date(self: HoldingAccount) -> datetime.date | None:
    """
    Filename date of the latest statement document, or ``None``.

    Reads the stored filename only. Does not open the uploaded file.
    """
    statement = (
        self.documents.filter(
            document_type=HoldingAccountDocument.DocumentType.STATEMENT,
        )
        .order_by("-created_at")
        .first()
    )
    if statement is None:
        return None
    try:
        return statement_filename_date(statement)
    except (AssertionError, IndexError, ValueError):
        # A stored name such as statement.csv is not a statement-MMDDYYYY
        # filename. As-of cost still FIFO-replays actions; it just has no
        # statement-day opening-buy exception.
        return None


@transaction.atomic
def sync_positions(self: HoldingAccount, positions: PositionSet) -> None:
    """
    Sync actions for the given *positions*.

    Actions and sales are rewritten from the parsed set so stored rows stay
    in the current split- and distribution-adjusted share units. Positions
    whose symbols are absent from *positions* are removed, which drops the
    old ticker after a reverse split or merger rename.
    """
    parsed_symbols = set(positions)
    for position in positions.values():
        ha_position, _ = self.positions.get_or_create(ticker_symbol=position.symbol)
        sync_position_actions(ha_position, position)
        sync_position_sales(ha_position, position)
        shore_up_buy_actions(ha_position)
        sync_position_generations(ha_position, position)

        ha_position.quantity = position.quantity
        ha_position.cost_basis = position.cost_basis
        ha_position.save()

    sync_symbol_renames(self, positions)

    # An empty parse (no documents) must not wipe stored positions. A
    # non-empty parse is the current book, so symbols that disappeared
    # after a reverse split or merger rename are removed with their rows.
    if parsed_symbols:
        _ = self.positions.exclude(ticker_symbol__in=parsed_symbols).delete()


def sync_symbol_renames(self: HoldingAccount, positions: PositionSet) -> None:
    """
    Record reverse-split and merger renames observed on this parse.

    Mappings stay after the old ``HoldingAccountPosition`` is deleted, so
    an older allocation to the previous ticker can still find the live row.
    """
    for from_symbol, to_symbol in positions.renames.items():
        if from_symbol == to_symbol:
            continue
        _ = HoldingAccountSymbolRename.objects.update_or_create(
            holding_account=self,
            from_symbol=from_symbol,
            defaults={"to_symbol": to_symbol},
        )


def sync_position_actions(self: HoldingAccountPosition, position: Position) -> None:
    """
    Replace stored actions with the parsed *position* actions.
    """
    _ = self.actions.all().delete()

    def get_actions_insert():
        for action in position.actions:
            yield HoldingAccountAction(
                position=self,
                purchased_on=action.date,
                action=action.action,
                quantity=action.quantity,
                remaining_quantity=(
                    action.quantity
                    if action.action == HoldingAccountAction.Action.BUY
                    else None
                ),
                has_remaining_quantity=(
                    True if action.action == HoldingAccountAction.Action.BUY else False
                ),
                price=action.price.quantize(_PRICE),
            )

    _ = self.actions.bulk_create(get_actions_insert())


def sync_position_sales(self: HoldingAccountPosition, position: Position) -> None:
    """
    Replace stored sales with the parsed *position* sales.
    """
    _ = self.sales.all().delete()

    def get_sales_insert():
        for sale in position.sales:
            yield HoldingAccountSale(
                position=self,
                quantity=sale.quantity,
                purchase_date=sale.purchase_date,
                purchase_price=sale.purchase_price.quantize(_PRICE),
                sale_date=sale.sale_date,
                sale_price=sale.sale_price.quantize(_PRICE),
            )

    _ = self.sales.bulk_create(get_sales_insert())


def shore_up_buy_actions(self: HoldingAccountPosition) -> None:
    """
    Shore up buy actions by marking up the remaining quantity
    """

    def get_spent_buys():
        remaining_sales = Decimal(sum(s.quantity for s in self.sales.iterator()))
        for action in self.actions.order_by("purchased_on").iterator():
            if action.action != HoldingAccountAction.Action.BUY:
                action.remaining_quantity = None
                action.has_remaining_quantity = False
                yield action
                continue

            if remaining_sales <= 0:
                action.remaining_quantity = action.quantity
                action.has_remaining_quantity = True
                yield action
                continue

            remaining_sales -= action.quantity
            if remaining_sales > 0:
                action.remaining_quantity = Decimal("0")
                action.has_remaining_quantity = False
                yield action
                continue

            action.remaining_quantity = -remaining_sales
            action.has_remaining_quantity = cast(Decimal, action.remaining_quantity) > 0
            yield action

    _ = self.actions.bulk_update(
        get_spent_buys(),
        fields=[
            "remaining_quantity",
            "has_remaining_quantity",
        ],
    )


def sync_position_generations(self: HoldingAccountPosition, position: Position) -> None:
    """
    Sync generations for the given *positions* for the given *symbol*.
    """

    def get_generations_insert():
        latest_generation = self.generations.order_by("-date").first()
        for generation in position.generations:
            if latest_generation and generation.date <= latest_generation.date:
                continue

            yield HoldingAccountGeneration(
                position=self,
                date=generation.date,
                event=generation.generation_type,
                amount=generation.amount,
                cost_basis=generation.cost_basis,
            )

    _ = self.generations.bulk_create(get_generations_insert())


def _action_in_as_of(
    purchased_on: datetime.date,
    as_of: datetime.date,
    statement_date: datetime.date | None,
) -> bool:
    if purchased_on <= as_of:
        return True
    # Statement seeds are dated on the statement day and stand for holdings
    # already held before that snapshot. Activity files start after it.
    return (
        statement_date is not None
        and purchased_on == statement_date
        and as_of < statement_date
    )


def position_cost_basis_as_of(
    self: HoldingAccountPosition,
    as_of: datetime.date,
    statement_date: datetime.date | None = None,
) -> Decimal:
    """
    Remaining FIFO purchase cost of stored actions through *as_of*.

    Replays ``HoldingAccountAction`` rows only. Does not read documents.
    """
    lots: list[list[Decimal]] = []
    for action in self.actions.order_by("purchased_on", "action"):
        if not _action_in_as_of(action.purchased_on, as_of, statement_date):
            continue
        if action.action == HoldingAccountAction.Action.BUY:
            lots.append([action.quantity, action.price])
            continue

        remaining = action.quantity
        while remaining > 0 and lots:
            lot = lots[0]
            take = min(lot[0], remaining)
            lot[0] -= take
            remaining -= take
            if lot[0] == 0:
                _ = lots.pop(0)

    return Decimal(sum((quantity * price for quantity, price in lots), Decimal("0")))


def follow_symbol_rename(symbol: str, renames: dict[str, str]) -> str:
    """
    Walk old-to-new ticker mappings, stopping on a cycle.
    """
    seen: set[str] = set()
    current = symbol
    while current in renames and current not in seen:
        seen.add(current)
        nxt = renames[current]
        if nxt == current:
            break
        current = nxt
    return current


def resolve_positions_for_symbols(
    positions: Iterable[HoldingAccountPosition],
    symbols: Iterable[str],
    renames: dict[str, str],
) -> list[HoldingAccountPosition]:
    """
    Match allocated tickers to live positions, following rename chains.

    A live row for the allocated symbol wins. Otherwise the chain is
    followed to the current ticker. Resolved position primary keys are
    deduplicated so OLD and NEW do not count the same holding twice.
    """
    by_symbol = {position.ticker_symbol: position for position in positions}
    resolved: list[HoldingAccountPosition] = []
    seen: set[object] = set()
    for symbol in symbols:
        position = by_symbol.get(symbol)
        if position is None:
            position = by_symbol.get(follow_symbol_rename(symbol, renames))
        if position is None or position.pk in seen:
            continue
        seen.add(position.pk)
        resolved.append(position)
    return resolved


def cost_basis_as_of(
    self: HoldingAccount,
    as_of: datetime.date,
    symbols: Iterable[str] | None = None,
) -> Decimal:
    """
    Remaining purchase cost of this account's stored positions through *as_of*.

    Uses Postgres rows written by ``sync_positions``. Does not open uploaded
    statement or activity files. An allocated symbol that was renamed is
    resolved through ``HoldingAccountSymbolRename``.
    """
    statement_date = latest_statement_date(self)
    positions: Iterable[HoldingAccountPosition] = self.positions.all()
    if symbols is not None:
        positions = resolve_positions_for_symbols(
            positions,
            symbols,
            self.symbol_renames_dict,
        )

    total = Decimal("0")
    for position in positions:
        total += position_cost_basis_as_of(position, as_of, statement_date)
    return total
