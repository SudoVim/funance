"""
Structured brokerage activity for one portfolio version window.

Rows reuse ``portfolio_version_report`` action and generation aggregation
for the same calendar window. Closed versions match that report's bounds.
Active versions with no ``ended_at`` cap ``window_end`` at local today;
the report keeps an open upper bound until the version closes.

``actions`` (share trades, including ``sell``) and ``sales`` (FIFO lots) are
complementary blotter views. Do not sum proceeds from both for one disposal.

The HTTP activity endpoint reads this module; ``version_summary`` prose is
unchanged.
"""

from __future__ import annotations

import datetime
from typing import Any
from uuid import UUID

from django.utils import timezone

from funds.models import FundVersionAllocation
from funds.portfolio.models import PortfolioVersion
from funds.portfolio.version_summary import (
    decimal_string,
    version_position_action_rows,
    version_position_generation_rows,
    version_window_date_bounds,
)
from holdings.models import HoldingAccountSale


def activity_window_end(version: PortfolioVersion) -> datetime.date | None:
    """
    Inclusive end date for brokerage rows in the version window.

    Closed versions use ``ended_at``. The active version uses local today when
    ``ended_at`` is unset. Inactive rows with neither ``ended_at`` nor
    ``active`` get no upper cap (``None``); that state is abnormal data.
    """
    _, end = version_window_date_bounds(version)
    if end is not None:
        return end
    if version.active:
        return timezone.localdate()
    return None


def _funds_entries_by_ticker(
    version: PortfolioVersion,
) -> dict[str, list[dict[str, str]]]:
    entries: dict[str, list[dict[str, str]]] = {}
    allocations = FundVersionAllocation.objects.filter(
        version__portfolio_version=version,
    ).select_related("version__fund", "ticker")
    for allocation in allocations:
        symbol = allocation.ticker.symbol
        bucket = entries.setdefault(symbol, [])
        fund_id = str(allocation.version.fund.pk)
        if any(row["id"] == fund_id for row in bucket):
            continue
        bucket.append(
            {
                "id": fund_id,
                "name": allocation.version.fund.name,
            }
        )
    for bucket in entries.values():
        bucket.sort(key=lambda row: row["name"])
    return entries


def _fund_names_by_ticker(
    funds_entries: dict[str, list[dict[str, str]]],
) -> dict[str, list[str]]:
    return {
        symbol: [row["name"] for row in rows] for symbol, rows in funds_entries.items()
    }


def _tickers_for_fund(version: PortfolioVersion, fund_id: str) -> set[str]:
    symbols = FundVersionAllocation.objects.filter(
        version__portfolio_version=version,
        version__fund_id=fund_id,
    ).values_list("ticker__symbol", flat=True)
    return {symbol for symbol in symbols if symbol}


def _sales_during_version(
    version: PortfolioVersion,
    *,
    window_end: datetime.date | None,
) -> list[HoldingAccountSale]:
    start, end = version_window_date_bounds(version)
    if window_end is not None:
        end = window_end
    sales = HoldingAccountSale.objects.filter(
        position__holding_account__portfolio=version.portfolio,
    ).select_related("position")
    if start is not None:
        sales = sales.filter(sale_date__gte=start)
    if end is not None:
        sales = sales.filter(sale_date__lte=end)
    return list(sales.order_by("sale_date", "pk"))


def _sale_rows(
    version: PortfolioVersion,
    funds_entries: dict[str, list[dict[str, str]]],
    *,
    window_end: datetime.date | None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for sale in _sales_during_version(version, window_end=window_end):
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


def _with_fund_objects(
    rows: list[dict[str, Any]],
    funds_entries: dict[str, list[dict[str, str]]],
) -> list[dict[str, Any]]:
    shaped: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["funds"] = funds_entries.get(row["ticker"], [])
        shaped.append(item)
    return shaped


def filter_activity_rows(
    rows: list[dict[str, Any]],
    *,
    fund_id: str | None,
    fund_tickers: set[str] | None,
    ticker: str | None,
) -> list[dict[str, Any]]:
    """Optional fund and ticker filters for structured activity rows."""
    return _apply_filters(
        rows,
        fund_id=fund_id,
        fund_tickers=fund_tickers,
        ticker=ticker,
    )


def _apply_filters(
    rows: list[dict[str, Any]],
    *,
    fund_id: str | None,
    fund_tickers: set[str] | None,
    ticker: str | None,
) -> list[dict[str, Any]]:
    ticker_fold = ticker.casefold() if ticker else None
    filtered: list[dict[str, Any]] = []
    for row in rows:
        symbol = row["ticker"]
        if fund_tickers is not None and symbol not in fund_tickers:
            continue
        if ticker_fold is not None and symbol.casefold() != ticker_fold:
            continue
        funds = row["funds"]
        if fund_id is not None:
            funds = [fund for fund in funds if fund["id"] == fund_id]
            if not funds:
                continue
        item = dict(row)
        item["funds"] = funds
        filtered.append(item)
    return filtered


def portfolio_version_activity(
    version: PortfolioVersion,
    *,
    fund_id: str | None = None,
    ticker: str | None = None,
) -> dict[str, Any]:
    """
    Structured ledger rows for *version*'s brokerage window.

    Optional *fund_id* and *ticker* narrow rows without extra round trips.
    *ticker* is case-insensitive. Unfiltered closed-version payloads match
    ``portfolio_version_report`` position actions and generations for the
    same ``window_start`` / ``window_end`` calendar bounds. Active open-ended
    versions differ only by capping ``window_end`` at local today.
    """
    window_end = activity_window_end(version)
    funds_entries = _funds_entries_by_ticker(version)
    funds_by_name = _fund_names_by_ticker(funds_entries)

    actions, _, _ = version_position_action_rows(
        version,
        funds_by_name,
        window_end=window_end,
    )
    generations, _ = version_position_generation_rows(
        version,
        funds_by_name,
        window_end=window_end,
    )
    sales = _sale_rows(
        version,
        funds_entries,
        window_end=window_end,
    )

    action_rows = _with_fund_objects(actions, funds_entries)
    generation_rows = _with_fund_objects(generations, funds_entries)

    fund_tickers = _tickers_for_fund(version, fund_id) if fund_id else None
    action_rows = _apply_filters(
        action_rows,
        fund_id=fund_id,
        fund_tickers=fund_tickers,
        ticker=ticker,
    )
    generation_rows = _apply_filters(
        generation_rows,
        fund_id=fund_id,
        fund_tickers=fund_tickers,
        ticker=ticker,
    )
    sales = _apply_filters(
        sales,
        fund_id=fund_id,
        fund_tickers=fund_tickers,
        ticker=ticker,
    )

    started_at, _ = version_window_date_bounds(version)
    return {
        "portfolio_version_id": str(version.pk),
        "active": version.active,
        "started_at": (
            version.started_at.isoformat() if version.started_at is not None else None
        ),
        "ended_at": (
            version.ended_at.isoformat() if version.ended_at is not None else None
        ),
        "window_start": started_at.isoformat() if started_at is not None else None,
        "window_end": window_end.isoformat() if window_end is not None else None,
        "actions": action_rows,
        "sales": sales,
        "generations": generation_rows,
    }


def fund_in_portfolio_version(version: PortfolioVersion, fund_id: str) -> bool:
    try:
        parsed = UUID(fund_id)
    except ValueError:
        return False
    return version.fund_versions.filter(fund_id=parsed).exists()
