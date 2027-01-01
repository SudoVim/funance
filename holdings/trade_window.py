"""
Recent buy and sell dates inside a calendar trade window.

Purpose: support wash-sale awareness in the fund version UI. For each
allocated ticker, return the most recent realized buy date and sell date
that fall in the inclusive backward window
``[as_of - window_days, as_of]`` across all holding accounts on the
portfolio.

Assumptions:

- Dates are calendar ``datetime.date`` values from synced Postgres rows.
  When the client omits ``as_of``, the default anchor is
  ``django.utils.timezone.localdate()`` (Django ``TIME_ZONE``, currently
  UTC in settings). The UI should pass ``as_of`` for the user's local
  calendar when it differs. This API is backward-only; symmetric ±30
  around a sale session lives in :doc:`sale-review`.
- The window includes both endpoints, so ``window_days=30`` spans up to
  31 calendar dates (trade on ``as_of - 30`` through ``as_of``).
- Scope is the portfolio's linked holding accounts. Active and closed
  fund versions both read **live** synced brokerage rows, not trades
  limited to the version's ``started_at`` / ``ended_at``.
- **Counts as a buy:** ``HoldingAccountAction`` with ``action=buy``
  (includes Fidelity dividend reinvestments, which parse as buys).
- **Counts as a sell:** union of ``HoldingAccountSale.sale_date`` and
  ``action=sell`` ``purchased_on``; same calendar date counted once.
- **Does not count:** ``HoldingAccountGeneration`` cash events (dividends,
  interest, cap gains, return of capital), Fidelity credit/debit
  transfers, splits/reverse splits/mergers (they reshape rows), and
  planned fund ``version_action`` / ``modify_shares``.
- Symbols resolve through ``HoldingAccountSymbolRename`` (pattern id
  ``symbol-rename-mapping``).
- Warnings are informational; this module never blocks writes.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass

from django.utils import timezone

from holdings.account import resolve_positions_for_symbols
from holdings.models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountPosition,
    HoldingAccountSale,
    HoldingAccountSymbolRename,
)

TRADE_WINDOW_DAYS = 30


def default_trade_window_as_of() -> datetime.date:
    """
    Calendar anchor when the client omits ``as_of``.

    Uses Django's active timezone (``settings.TIME_ZONE`` with
    ``USE_TZ``), not the host's system clock alone.
    """
    return timezone.localdate()


def sale_order_session_date(
    reference: datetime.date | None = None,
) -> datetime.date:
    """
    Monday calendar date for the next brokerage sale order session.

    Matches the Funance UI ``saleOrderSessionCalendarDay``: on Monday that
    session is today; on Sunday it is the next day; otherwise the next Monday.
    """
    day = reference if reference is not None else default_trade_window_as_of()
    weekday = day.weekday()
    if weekday == 0:
        return day
    if weekday == 6:
        return day + datetime.timedelta(days=1)
    return day + datetime.timedelta(days=7 - weekday)


def parse_as_of(raw: str | None) -> datetime.date:
    """
    Parse an ``as_of`` query string as ``YYYY-MM-DD``.

    Raises ``ValueError`` when the string is present but not a valid date.
    """
    if not raw:
        return default_trade_window_as_of()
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


@dataclass(frozen=True)
class RecentTradeDates:
    """Most recent buy and sell dates inside the window, if any."""

    last_buy_on: datetime.date | None
    last_sell_on: datetime.date | None


def _max_date(
    current: datetime.date | None,
    candidate: datetime.date,
) -> datetime.date:
    if current is None or candidate > current:
        return candidate
    return current


class PortfolioTradeWindowIndex:
    """
    One batched load of in-window trades for a portfolio's holding accounts.

    Querysets are filtered in SQL to the window. Per-position max buy and
    sell dates are computed once; per-allocation symbol lookups memoize.
    """

    def __init__(
        self,
        portfolio_id: object,
        as_of: datetime.date,
        window_days: int = TRADE_WINDOW_DAYS,
    ) -> None:
        self._as_of = as_of
        self._window_days = window_days
        start, end = window_bounds(as_of, window_days)

        last_buy_by_position: dict[object, datetime.date] = {}
        sell_dates_by_position: dict[object, set[datetime.date]] = defaultdict(set)

        for action in HoldingAccountAction.objects.filter(
            position__holding_account__portfolio_id=portfolio_id,
            purchased_on__gte=start,
            purchased_on__lte=end,
        ).iterator():
            position_id: object = action.position_id  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
            day = action.purchased_on
            if action.action == HoldingAccountAction.Action.BUY:
                previous = last_buy_by_position.get(position_id)  # pyright: ignore[reportUnknownArgumentType]
                last_buy_by_position[position_id] = (
                    day if previous is None else _max_date(previous, day)
                )
            elif action.action == HoldingAccountAction.Action.SELL:
                sell_dates_by_position[position_id].add(day)

        for sale in HoldingAccountSale.objects.filter(
            position__holding_account__portfolio_id=portfolio_id,
            sale_date__gte=start,
            sale_date__lte=end,
        ).iterator():
            sale_position_id: object = sale.position_id  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
            sell_dates_by_position[sale_position_id].add(sale.sale_date)

        self._by_position: dict[object, RecentTradeDates] = {}
        position_ids = set(last_buy_by_position) | set(sell_dates_by_position)
        for position_id in position_ids:
            sells = sell_dates_by_position.get(position_id, set())
            self._by_position[position_id] = RecentTradeDates(
                last_buy_on=last_buy_by_position.get(position_id),
                last_sell_on=max(sells) if sells else None,
            )

        self._positions_by_account: dict[object, list[HoldingAccountPosition]] = (
            defaultdict(list)
        )
        for position in HoldingAccountPosition.objects.filter(
            holding_account__portfolio_id=portfolio_id,
        ):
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
        self._symbol_cache: dict[str, RecentTradeDates] = {}

    def recent_trades_for_symbol(self, symbol: str) -> RecentTradeDates:
        """
        Return the latest buy and sell dates for *symbol* inside the window.
        """
        cached = self._symbol_cache.get(symbol)
        if cached is not None:
            return cached

        last_buy: datetime.date | None = None
        sell_dates: set[datetime.date] = set()

        for account in self._accounts:
            positions = resolve_positions_for_symbols(
                self._positions_by_account[account.pk],
                [symbol],
                self._renames_by_account[account.pk],
            )
            for position in positions:
                recent = self._by_position.get(position.pk)
                if recent is None:
                    continue
                if recent.last_buy_on is not None:
                    last_buy = _max_date(last_buy, recent.last_buy_on)
                if recent.last_sell_on is not None:
                    sell_dates.add(recent.last_sell_on)

        result = RecentTradeDates(
            last_buy_on=last_buy,
            last_sell_on=max(sell_dates) if sell_dates else None,
        )
        self._symbol_cache[symbol] = result
        return result


def trade_window_indexes_for_portfolios(
    portfolio_ids: set[object],
    as_of: datetime.date,
    window_days: int = TRADE_WINDOW_DAYS,
) -> dict[object, PortfolioTradeWindowIndex]:
    """
    Build one index per portfolio id in *portfolio_ids*.
    """
    return {
        portfolio_id: PortfolioTradeWindowIndex(portfolio_id, as_of, window_days)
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
        "trade_window_indexes": trade_window_indexes_for_portfolios(
            portfolio_ids,
            as_of,
        ),
    }
