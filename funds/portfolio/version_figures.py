"""
Cash and basis figures for one portfolio version.

Sale revenue is closed-sale proceeds in the version window.
Dividend revenue is dividend generations in that window.
Cost basis is the remaining purchase cost of this version's allocated
tickers. Start cost is remaining purchase cost before the start date.
A closed version's current cost is remaining purchase cost through the
end date. An open version's current cost is remaining purchase cost of
the stored book. Both ends use the same Postgres FIFO as
``holdings.account.cost_basis_as_of``. They match positions by
``ticker_symbol``, including rows whose ``ticker`` foreign key is still
null. An allocated ticker that was renamed is resolved through
``HoldingAccountSymbolRename``. They do not open
``HoldingAccountDocument`` files.
Value change separate from cost basis is the change in unrealized gain:
market-value change minus cost-basis change.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal

from funds.models import FundVersionAllocation
from funds.portfolio.models import Portfolio, PortfolioVersion
from holdings.account import latest_statement_date, resolve_positions_for_symbols
from holdings.models import (
    HoldingAccountAction,
    HoldingAccountGeneration,
    HoldingAccountPosition,
    HoldingAccountSale,
    HoldingAccountSymbolRename,
)

MONEY = Decimal("0.00000001")
_OPEN_AS_OF = datetime.date.max


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY)


def _version_dates(
    version: PortfolioVersion,
) -> tuple[datetime.date | None, datetime.date | None]:
    start = version.started_at.date() if version.started_at is not None else None
    end = version.ended_at.date() if version.ended_at is not None else None
    return start, end


def _in_window(
    day: datetime.date,
    start: datetime.date | None,
    end: datetime.date | None,
) -> bool:
    if start is not None and day < start:
        return False
    if end is not None and day > end:
        return False
    return True


def sale_revenue(version: PortfolioVersion) -> Decimal:
    start, end = _version_dates(version)
    total = Decimal("0")
    sales = HoldingAccountSale.objects.filter(
        position__holding_account__portfolio=version.portfolio,
    )
    for sale in sales.iterator():
        if _in_window(sale.sale_date, start, end):
            total += sale.quantity * sale.sale_price
    return _money(total)


def dividend_revenue(version: PortfolioVersion) -> Decimal:
    start, end = _version_dates(version)
    total = Decimal("0")
    dividends = HoldingAccountGeneration.objects.filter(
        position__holding_account__portfolio=version.portfolio,
        event=HoldingAccountGeneration.Event.DIVIDEND,
    )
    for dividend in dividends.iterator():
        if _in_window(dividend.date, start, end):
            total += dividend.amount
    return _money(total)


def _version_tickers_by_fund(version: PortfolioVersion) -> list[set[str]]:
    tickers: dict[object, set[str]] = defaultdict(set)
    allocations = FundVersionAllocation.objects.filter(
        version__portfolio_version=version,
    ).select_related("ticker", "version__fund")
    for allocation in allocations:
        tickers[allocation.version.fund.pk].add(allocation.ticker.symbol)
    return list(tickers.values())


def _action_counts(
    purchased_on: datetime.date,
    as_of: datetime.date,
    statement_date: datetime.date | None,
) -> bool:
    if purchased_on <= as_of:
        return True
    return (
        statement_date is not None
        and purchased_on == statement_date
        and as_of < statement_date
    )


def _remaining_cost(
    actions: list[HoldingAccountAction],
    as_of: datetime.date,
    statement_date: datetime.date | None,
) -> Decimal:
    """
    Remaining FIFO purchase cost of stored actions through *as_of*.

    Same replay as ``holdings.account.position_cost_basis_as_of``.
    """
    lots: list[list[Decimal]] = []
    for action in actions:
        if not _action_counts(action.purchased_on, as_of, statement_date):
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


class _PortfolioCostBook:
    """
    Synced actions for one portfolio, loaded once for a version list.

    ``holdings.account.cost_basis_as_of`` is the per-account helper. This
    book applies that same FIFO to rows already loaded from Postgres.
    """

    def __init__(self, portfolio: Portfolio) -> None:
        self.accounts = list(portfolio.holding_accounts.all())
        self.statement_dates = {
            account.pk: latest_statement_date(account) for account in self.accounts
        }
        positions = list(
            HoldingAccountPosition.objects.filter(
                holding_account__portfolio=portfolio,
            )
        )
        actions_by_position: dict[object, list[HoldingAccountAction]] = defaultdict(
            list
        )
        for action in HoldingAccountAction.objects.filter(
            position__holding_account__portfolio=portfolio,
        ).order_by("purchased_on", "action"):
            position_id = action.position_id  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
            actions_by_position[position_id].append(action)

        self.positions_by_account: dict[object, list[HoldingAccountPosition]] = (
            defaultdict(list)
        )
        self.actions_by_position = actions_by_position
        self.renames_by_account: dict[object, dict[str, str]] = defaultdict(dict)
        for position in positions:
            account_id = position.holding_account_id  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
            self.positions_by_account[account_id].append(position)
        for rename in HoldingAccountSymbolRename.objects.filter(
            holding_account__portfolio=portfolio,
        ):
            account_id = rename.holding_account_id  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
            self.renames_by_account[account_id][rename.from_symbol] = rename.to_symbol

    def cost_as_of(self, as_of: datetime.date, symbols: set[str]) -> Decimal:
        total = Decimal("0")
        for account in self.accounts:
            statement_date = self.statement_dates[account.pk]
            for position in resolve_positions_for_symbols(
                self.positions_by_account[account.pk],
                symbols,
                self.renames_by_account[account.pk],
            ):
                total += _remaining_cost(
                    self.actions_by_position[position.pk],
                    as_of,
                    statement_date,
                )
        return total


def _cost_book(portfolio: Portfolio) -> _PortfolioCostBook:
    book = getattr(portfolio, "_version_cost_book", None)
    if isinstance(book, _PortfolioCostBook):
        return book
    book = _PortfolioCostBook(portfolio)
    setattr(portfolio, "_version_cost_book", book)
    return book


def attach_cost_books(versions: Iterable[PortfolioVersion]) -> None:
    """
    Load one cost book per portfolio and share it across *versions*.

    List serialization builds a separate ``Portfolio`` instance per row,
    so caching on one instance would rebuild the book for every version.
    """
    books: dict[object, _PortfolioCostBook] = {}
    for version in versions:
        portfolio = version.portfolio
        book = books.get(portfolio.pk)
        if book is None:
            book = _PortfolioCostBook(portfolio)
            books[portfolio.pk] = book
        setattr(portfolio, "_version_cost_book", book)


def _reconstructed_cost_basis(
    version: PortfolioVersion,
    as_of: datetime.date,
) -> Decimal:
    book = _cost_book(version.portfolio)
    total = Decimal("0")
    for tickers in _version_tickers_by_fund(version):
        total += book.cost_as_of(as_of, tickers)
    return _money(total)


def start_cost_basis(version: PortfolioVersion) -> Decimal | None:
    start, _ = _version_dates(version)
    if start is None:
        return None
    return _reconstructed_cost_basis(version, start - datetime.timedelta(days=1))


def current_cost_basis(version: PortfolioVersion) -> Decimal:
    if version.active:
        return _reconstructed_cost_basis(version, _OPEN_AS_OF)
    _, end = _version_dates(version)
    if end is None:
        return _reconstructed_cost_basis(version, _OPEN_AS_OF)
    return _reconstructed_cost_basis(version, end)


def cost_basis_change(version: PortfolioVersion) -> Decimal | None:
    start = start_cost_basis(version)
    if start is None:
        return None
    return _money(current_cost_basis(version) - start)


def value_change_ex_basis(version: PortfolioVersion) -> Decimal | None:
    basis_change = cost_basis_change(version)
    if version.start_value is None or basis_change is None:
        return None
    market_change = version.current_value - version.start_value
    return _money(market_change - basis_change)
