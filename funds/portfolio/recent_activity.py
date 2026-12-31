"""
Structured brokerage activity for the backward trade window.

Rows match ``portfolio_version_activity`` action, sale, and generation shapes.
The calendar window is ``holdings.trade_window.window_bounds`` (30 days through
``as_of``), not the active portfolio version's ``started_at``. Symbol filters
resolve through ``symbol-rename-mapping`` like ``PortfolioTradeWindowIndex``.
"""

from __future__ import annotations

import datetime
from typing import Any, cast

from funds.models import Fund, FundVersion
from funds.portfolio.models import Portfolio
from funds.portfolio.version_activity import filter_activity_rows
from funds.portfolio.version_summary import decimal_string
from holdings.account import resolve_positions_for_symbols
from holdings.models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountGeneration,
    HoldingAccountPosition,
    HoldingAccountSale,
)
from holdings.trade_window import TRADE_WINDOW_DAYS, window_bounds


class FundMissingError(Exception):
    """Raised when ``fund_id`` does not belong to the portfolio."""


def fund_allocation_version(fund: Fund) -> FundVersion | None:
    """
    Active fund version, or the newest by ``created_at`` when none is active.
    """
    active = cast(FundVersion | None, fund.active_version)
    if active is not None:
        return active
    return fund.versions.order_by("-created_at").first()


def allocation_symbols(fund: Fund) -> list[str]:
    version = fund_allocation_version(fund)
    if version is None:
        return []
    symbols = version.allocations.values_list("ticker__symbol", flat=True)
    return [symbol for symbol in symbols if symbol]


def _funds_entries_by_ticker(portfolio: Portfolio) -> dict[str, list[dict[str, str]]]:
    entries: dict[str, list[dict[str, str]]] = {}
    for fund in portfolio.funds.order_by("name"):
        version = fund_allocation_version(fund)
        if version is None:
            continue
        for allocation in version.allocations.select_related("ticker"):
            symbol = allocation.ticker.symbol
            bucket = entries.setdefault(symbol, [])
            fund_id = str(fund.pk)
            if any(row["id"] == fund_id for row in bucket):
                continue
            bucket.append({"id": fund_id, "name": fund.name})
    for bucket in entries.values():
        bucket.sort(key=lambda row: row["name"])
    return entries


def _expand_funds_entries_for_renames(
    entries: dict[str, list[dict[str, str]]],
    renames: dict[str, str],
) -> dict[str, list[dict[str, str]]]:
    expanded = {symbol: list(rows) for symbol, rows in entries.items()}
    for from_symbol, to_symbol in renames.items():
        rows = entries.get(from_symbol)
        if not rows:
            continue
        bucket = expanded.setdefault(to_symbol, [])
        for row in rows:
            if any(existing["id"] == row["id"] for existing in bucket):
                continue
            bucket.append(dict(row))
        bucket.sort(key=lambda item: item["name"])
    return expanded


def _merged_renames(portfolio: Portfolio) -> dict[str, str]:
    merged: dict[str, str] = {}
    for account in HoldingAccount.objects.filter(portfolio=portfolio):
        merged.update(account.symbol_renames_dict)
    return merged


def _positions_by_account(
    portfolio: Portfolio,
) -> dict[object, list[HoldingAccountPosition]]:
    by_account: dict[object, list[HoldingAccountPosition]] = {}
    for position in HoldingAccountPosition.objects.filter(
        holding_account__portfolio=portfolio,
    ).select_related("holding_account"):
        account_pk: object = position.holding_account.pk
        by_account.setdefault(account_pk, []).append(position)
    return by_account


def _position_ids_for_symbols(
    portfolio: Portfolio,
    symbols: list[str],
) -> set[object]:
    if not symbols:
        return set()
    by_account = _positions_by_account(portfolio)
    ids: set[object] = set()
    for account in HoldingAccount.objects.filter(portfolio=portfolio):
        positions = by_account.get(account.pk, [])
        for position in resolve_positions_for_symbols(
            positions,
            symbols,
            account.symbol_renames_dict,
        ):
            ids.add(position.pk)
    return ids


def _query_symbols_for_ticker(portfolio: Portfolio, ticker: str) -> list[str]:
    """
    Case-insensitive ticker query strings for ``resolve_positions_for_symbols``.
    """
    fold = ticker.casefold()
    symbols: set[str] = {ticker}
    for position in HoldingAccountPosition.objects.filter(
        holding_account__portfolio=portfolio,
    ):
        if position.ticker_symbol.casefold() == fold:
            symbols.add(position.ticker_symbol)
    for fund in portfolio.funds.all():
        version = fund_allocation_version(fund)
        if version is None:
            continue
        for symbol in version.allocations.values_list("ticker__symbol", flat=True):
            if symbol and symbol.casefold() == fold:
                symbols.add(symbol)
    return list(symbols)


def _allowed_position_ids(
    portfolio: Portfolio,
    *,
    fund_id: str | None,
    ticker: str | None,
) -> set[object] | None:
    symbol_sets: list[list[str]] = []
    if fund_id is not None:
        fund = portfolio.funds.filter(pk=fund_id).first()
        if fund is None:
            raise FundMissingError(fund_id)
        symbol_sets.append(allocation_symbols(fund))
    if ticker is not None:
        symbol_sets.append(_query_symbols_for_ticker(portfolio, ticker))
    if not symbol_sets:
        return None

    allowed: set[object] | None = None
    for symbols in symbol_sets:
        ids = _position_ids_for_symbols(portfolio, symbols)
        if allowed is None:
            allowed = ids
        else:
            allowed &= ids
    return allowed or set()


def _action_rows(
    portfolio: Portfolio,
    *,
    start: datetime.date,
    end: datetime.date,
    funds_entries: dict[str, list[dict[str, str]]],
    allowed_position_ids: set[object] | None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    actions = (
        HoldingAccountAction.objects.filter(
            position__holding_account__portfolio=portfolio,
            purchased_on__gte=start,
            purchased_on__lte=end,
        )
        .select_related("position")
        .order_by("purchased_on", "action")
    )
    for action in actions:
        position_id: object = action.position_id  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
        if allowed_position_ids is not None and position_id not in allowed_position_ids:
            continue
        notional = action.quantity * action.price
        symbol = action.position.ticker_symbol
        rows.append(
            {
                "ticker": symbol,
                "date": action.purchased_on.isoformat(),
                "action": action.action,
                "quantity": decimal_string(action.quantity),
                "price": decimal_string(action.price),
                "notional": decimal_string(notional),
                "funds": funds_entries.get(symbol, []),
            }
        )
    return rows


def _generation_rows(
    portfolio: Portfolio,
    *,
    start: datetime.date,
    end: datetime.date,
    funds_entries: dict[str, list[dict[str, str]]],
    allowed_position_ids: set[object] | None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    generations = (
        HoldingAccountGeneration.objects.filter(
            position__holding_account__portfolio=portfolio,
            date__gte=start,
            date__lte=end,
        )
        .select_related("position")
        .order_by("date", "event")
    )
    for generation in generations:
        generation_position_id: object = generation.position_id  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
        if (
            allowed_position_ids is not None
            and generation_position_id not in allowed_position_ids
        ):
            continue
        symbol = generation.position.ticker_symbol
        rows.append(
            {
                "ticker": symbol,
                "date": generation.date.isoformat(),
                "event": generation.event,
                "amount": decimal_string(generation.amount),
                "cost_basis": decimal_string(generation.cost_basis),
                "funds": funds_entries.get(symbol, []),
            }
        )
    return rows


def _sale_rows(
    portfolio: Portfolio,
    *,
    start: datetime.date,
    end: datetime.date,
    funds_entries: dict[str, list[dict[str, str]]],
    allowed_position_ids: set[object] | None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    sales = (
        HoldingAccountSale.objects.filter(
            position__holding_account__portfolio=portfolio,
            sale_date__gte=start,
            sale_date__lte=end,
        )
        .select_related("position")
        .order_by("sale_date", "pk")
    )
    for sale in sales:
        sale_position_id: object = sale.position_id  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
        if (
            allowed_position_ids is not None
            and sale_position_id not in allowed_position_ids
        ):
            continue
        symbol = sale.position.ticker_symbol
        proceeds = sale.quantity * sale.sale_price
        rows.append(
            {
                "ticker": symbol,
                "sale_date": sale.sale_date.isoformat(),
                "quantity": decimal_string(sale.quantity),
                "sale_price": decimal_string(sale.sale_price),
                "proceeds": decimal_string(proceeds),
                "purchase_date": sale.purchase_date.isoformat(),
                "purchase_price": decimal_string(sale.purchase_price),
                "realized_gain": decimal_string(sale.profit),
                "funds": funds_entries.get(symbol, []),
            }
        )
    return rows


def portfolio_recent_activity(
    portfolio: Portfolio,
    *,
    as_of: datetime.date,
    fund_id: str | None = None,
    ticker: str | None = None,
) -> dict[str, Any]:
    """
    Ledger rows for the inclusive backward trade window through *as_of*.

    Optional *fund_id* and *ticker* narrow rows. *ticker* is case-insensitive
    and follows rename chains. Raises ``FundMissingError`` when *fund_id* is set
    but not on *portfolio*.
    """
    start, end = window_bounds(as_of, TRADE_WINDOW_DAYS)
    allowed_position_ids = _allowed_position_ids(
        portfolio,
        fund_id=fund_id,
        ticker=ticker,
    )
    funds_entries = _expand_funds_entries_for_renames(
        _funds_entries_by_ticker(portfolio),
        _merged_renames(portfolio),
    )

    actions = _action_rows(
        portfolio,
        start=start,
        end=end,
        funds_entries=funds_entries,
        allowed_position_ids=allowed_position_ids,
    )
    generations = _generation_rows(
        portfolio,
        start=start,
        end=end,
        funds_entries=funds_entries,
        allowed_position_ids=allowed_position_ids,
    )
    sales = _sale_rows(
        portfolio,
        start=start,
        end=end,
        funds_entries=funds_entries,
        allowed_position_ids=allowed_position_ids,
    )

    # Row ``ticker`` is the live position symbol; ``ticker=`` query may name a
    # pre-rename allocation symbol already enforced via ``allowed_position_ids``.
    row_ticker_filter = None if ticker is not None and allowed_position_ids else ticker
    actions = filter_activity_rows(
        actions,
        fund_id=fund_id,
        fund_tickers=None,
        ticker=row_ticker_filter,
    )
    generations = filter_activity_rows(
        generations,
        fund_id=fund_id,
        fund_tickers=None,
        ticker=row_ticker_filter,
    )
    sales = filter_activity_rows(
        sales,
        fund_id=fund_id,
        fund_tickers=None,
        ticker=row_ticker_filter,
    )

    return {
        "portfolio_id": str(portfolio.pk),
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "trade_window_days": TRADE_WINDOW_DAYS,
        "actions": actions,
        "sales": sales,
        "generations": generations,
    }
