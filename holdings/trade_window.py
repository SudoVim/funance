"""
Recent buy and sell dates inside a calendar trade window.

Purpose: support wash-sale awareness in the fund version UI. For each
allocated ticker, return the most recent realized buy date and sell date
that fall in the inclusive window ``[as_of - window_days, as_of]`` across
all holding accounts on the portfolio.

Assumptions:

- Dates are calendar ``datetime.date`` values from synced Postgres rows.
  The API accepts ``as_of`` from the client so the UI can align with the
  user's local calendar; when omitted, the server uses
  ``datetime.date.today()`` in the process timezone.
- Scope is one portfolio's linked holding accounts, not per-fund isolation.
- A buy is a ``HoldingAccountAction`` with ``action=buy``; its trade date
  is ``purchased_on``.
- A sell date is the union of ``HoldingAccountSale.sale_date`` and
  ``HoldingAccountAction`` rows with ``action=sell`` using ``purchased_on``.
  The same calendar date from both sources counts once when picking the
  most recent sell.
- Only synced brokerage rows count. Planned ``version_action`` /
  ``modify_shares`` on fund allocations are ignored.
- Symbols resolve through ``HoldingAccountSymbolRename`` (pattern id
  ``symbol-rename-mapping``) so allocations that still name a pre-rename
  ticker see trades on the live position.
- Warnings are informational; this module never blocks writes.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass

from holdings.account import resolve_positions_for_symbols
from holdings.models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountPosition,
    HoldingAccountSale,
    HoldingAccountSymbolRename,
)

TRADE_WINDOW_DAYS = 30


def parse_as_of(raw: str | None) -> datetime.date:
    """
    Parse an ``as_of`` query string as ``YYYY-MM-DD``.

    Raises ``ValueError`` when the string is present but not a valid date.
    """
    if not raw:
        return datetime.date.today()
    return datetime.date.fromisoformat(raw)


def window_bounds(
    as_of: datetime.date,
    window_days: int = TRADE_WINDOW_DAYS,
) -> tuple[datetime.date, datetime.date]:
    """
    Inclusive calendar start and end for the backward trade window.
    """
    start = as_of - datetime.timedelta(days=window_days)
    return start, as_of


def _in_window(day: datetime.date, start: datetime.date, end: datetime.date) -> bool:
    return start <= day <= end


@dataclass(frozen=True)
class RecentTradeDates:
    """Most recent buy and sell dates inside the window, if any."""

    last_buy_on: datetime.date | None
    last_sell_on: datetime.date | None


class PortfolioTradeWindowIndex:
    """
    One batched load of trades for a portfolio's holding accounts.

    Built once per HTTP request and shared across fund version allocations
    for that portfolio.
    """

    def __init__(self, portfolio_id: object) -> None:
        self._actions_by_position: dict[object, list[HoldingAccountAction]] = (
            defaultdict(list)
        )
        for action in HoldingAccountAction.objects.filter(
            position__holding_account__portfolio_id=portfolio_id,
        ).iterator():
            self._actions_by_position[action.position_id].append(action)  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]

        self._sales_by_position: dict[object, list[HoldingAccountSale]] = defaultdict(
            list
        )
        for sale in HoldingAccountSale.objects.filter(
            position__holding_account__portfolio_id=portfolio_id,
        ).iterator():
            self._sales_by_position[sale.position_id].append(sale)  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]

        self._positions_by_account: dict[object, list[HoldingAccountPosition]] = (
            defaultdict(list)
        )
        positions = HoldingAccountPosition.objects.filter(
            holding_account__portfolio_id=portfolio_id,
        )
        for position in positions:
            account_id = position.holding_account_id  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
            self._positions_by_account[account_id].append(position)

        self._renames_by_account: dict[object, dict[str, str]] = defaultdict(dict)
        for rename in HoldingAccountSymbolRename.objects.filter(
            holding_account__portfolio_id=portfolio_id,
        ):
            account_id = rename.holding_account_id  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
            self._renames_by_account[account_id][rename.from_symbol] = rename.to_symbol

        self._accounts = list(
            HoldingAccount.objects.filter(portfolio_id=portfolio_id),
        )

    def recent_trades_for_symbol(
        self,
        symbol: str,
        as_of: datetime.date,
        window_days: int = TRADE_WINDOW_DAYS,
    ) -> RecentTradeDates:
        """
        Return the latest buy and sell dates for *symbol* inside the window.
        """
        start, end = window_bounds(as_of, window_days)
        last_buy: datetime.date | None = None
        sell_dates: set[datetime.date] = set()

        for account in self._accounts:
            positions = resolve_positions_for_symbols(
                self._positions_by_account[account.pk],
                [symbol],
                self._renames_by_account[account.pk],
            )
            for position in positions:
                for action in self._actions_by_position.get(position.pk, []):
                    day = action.purchased_on
                    if not _in_window(day, start, end):
                        continue
                    if action.action == HoldingAccountAction.Action.BUY:
                        if last_buy is None or day > last_buy:
                            last_buy = day
                    elif action.action == HoldingAccountAction.Action.SELL:
                        sell_dates.add(day)
                for sale in self._sales_by_position.get(position.pk, []):
                    day = sale.sale_date
                    if _in_window(day, start, end):
                        sell_dates.add(day)

        last_sell = max(sell_dates) if sell_dates else None
        return RecentTradeDates(last_buy_on=last_buy, last_sell_on=last_sell)


def trade_window_indexes_for_portfolios(
    portfolio_ids: set[object],
) -> dict[object, PortfolioTradeWindowIndex]:
    """
    Build one index per portfolio id in *portfolio_ids*.
    """
    return {
        portfolio_id: PortfolioTradeWindowIndex(portfolio_id)
        for portfolio_id in portfolio_ids
    }


def trade_window_serializer_context(
    as_of: datetime.date,
    portfolio_ids: set[object],
) -> dict[str, object]:
    """
    Serializer context keys for nested allocation trade-window fields.
    """
    return {
        "trade_window_as_of": as_of,
        "trade_window_days": TRADE_WINDOW_DAYS,
        "trade_window_indexes": trade_window_indexes_for_portfolios(portfolio_ids),
    }
