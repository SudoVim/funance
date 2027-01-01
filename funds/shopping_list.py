"""
Brokerage shopping list for one portfolio.

The list nets each active allocation's ``budget`` across funds, compares
that dollar target with the shares the portfolio actually holds, and
turns the gap into whole-share BUY or SELL rows. It does not place
orders.
"""

import datetime
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import TypedDict

from django.utils import timezone

from funds.models import Fund, FundVersion, ShoppingListCheck
from funds.portfolio.models import Portfolio, PortfolioVersion
from holdings.models import HoldingAccountPosition
from holdings.trade_window import (
    TRADE_WINDOW_DAYS,
    PortfolioTradeWindowIndex,
    parse_as_of,
    sale_order_session_date,
)
from tickers.models import Ticker

DEFAULT_THRESHOLD = Decimal("200")
MONEY = Decimal("0.01")
QUANTITY = Decimal("0.00000001")

PREFETCH: tuple[str, ...] = (
    "funds__active_version__portfolio_version__portfolio",
    "funds__active_version__allocations__ticker",
    "holding_accounts__positions__ticker",
)


class ShoppingListFund(TypedDict):
    fund_id: str
    fund_name: str
    budget: str


class ShoppingListItem(TypedDict):
    ticker: str
    side: str
    shares: int
    estimated_amount: str
    current_price: str
    held_quantity: str
    target_budget: str
    current_value: str
    budget_delta: str
    close_out: bool
    checked: bool
    funds: list[ShoppingListFund]
    trade_window_as_of: str
    last_buy_on: str | None
    last_sell_on: str | None


class SkippedTicker(TypedDict):
    ticker: str
    reason: str


class ShoppingListTotals(TypedDict):
    sell_amount: str
    buy_amount: str
    net_cash_delta: str


class ShoppingListPayload(TypedDict):
    portfolio_id: str
    portfolio_version_id: str | None
    threshold: str
    trade_window_days: int
    items: list[ShoppingListItem]
    skipped_no_price: list[SkippedTicker]
    totals: ShoppingListTotals


class ShoppingListCheckPayload(TypedDict):
    portfolio_version: str
    ticker: str
    side: str
    checked: bool
    checked_at: datetime.datetime | None


@dataclass
class _FundBudget:
    fund_id: str
    fund_name: str
    budget: Decimal


@dataclass
class _TickerNet:
    ticker: Ticker
    total_budget: Decimal = Decimal("0")
    funds: list[_FundBudget] = field(default_factory=list)


def parse_threshold(raw: str | None) -> Decimal:
    """
    Optional ``threshold`` query value. Missing or blank uses 200.
    """
    if raw is None or raw == "":
        return DEFAULT_THRESHOLD
    try:
        value = Decimal(raw)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Enter a non-negative decimal.") from exc
    if not value.is_finite() or value < 0:
        raise ValueError("Enter a non-negative decimal.")
    return value


def shopping_list(
    portfolio: Portfolio,
    threshold: Decimal = DEFAULT_THRESHOLD,
    *,
    reference_as_of: datetime.date | None = None,
) -> ShoppingListPayload:
    loaded = _load_portfolio(portfolio)
    version_id = (
        str(loaded.active_version.pk) if loaded.active_version is not None else None
    )
    buy_as_of = (
        reference_as_of
        if reference_as_of is not None
        else parse_as_of(None)
    )
    sell_as_of = sale_order_session_date(buy_as_of)
    empty = _empty_payload(loaded, version_id, threshold)
    if loaded.active_version is None:
        return empty

    nets = _net_active_allocations(loaded)
    if not nets:
        return empty

    held = _held_quantities(loaded)
    checked = _checked_keys(loaded.active_version)
    items: list[ShoppingListItem] = []
    skipped: list[SkippedTicker] = []
    sell_amount = Decimal("0")
    buy_amount = Decimal("0")

    trade_indexes: dict[str, PortfolioTradeWindowIndex] = {}

    def trade_index(as_of: datetime.date) -> PortfolioTradeWindowIndex:
        key = as_of.isoformat()
        cached = trade_indexes.get(key)
        if cached is not None:
            return cached
        index = PortfolioTradeWindowIndex(loaded.pk, as_of, TRADE_WINDOW_DAYS)
        trade_indexes[key] = index
        return index

    for symbol in sorted(nets):
        net = nets[symbol]
        price = net.ticker.current_price
        if price <= 0:
            skipped.append({"ticker": symbol, "reason": "missing_price"})
            continue

        held_quantity = held.get(symbol, Decimal("0"))
        current_value = held_quantity * price
        budget_delta = net.total_budget - current_value
        close_out = net.total_budget == 0 and held_quantity > 0
        planned = _plan_trade(
            close_out=close_out,
            budget_delta=budget_delta,
            held_quantity=held_quantity,
            price=price,
            threshold=threshold,
        )
        if planned is None:
            continue
        side, shares = planned
        estimated_amount = (Decimal(shares) * price).quantize(MONEY)
        if side == "SELL":
            sell_amount += estimated_amount
        else:
            buy_amount += estimated_amount
        row_as_of = sell_as_of if side == "SELL" else buy_as_of
        recent = trade_index(row_as_of).recent_trades_for_symbol(symbol)
        items.append(
            {
                "ticker": symbol,
                "side": side,
                "shares": shares,
                "estimated_amount": _money(estimated_amount),
                "current_price": _money(price),
                "held_quantity": _quantity(held_quantity),
                "target_budget": _money(net.total_budget),
                "current_value": _money(current_value),
                "budget_delta": _money(budget_delta),
                "close_out": close_out,
                "checked": (symbol, side) in checked,
                "funds": [
                    {
                        "fund_id": row.fund_id,
                        "fund_name": row.fund_name,
                        "budget": _money(row.budget),
                    }
                    for row in sorted(net.funds, key=lambda row: row.fund_name)
                ],
                "trade_window_as_of": row_as_of.isoformat(),
                "last_buy_on": (
                    recent.last_buy_on.isoformat()
                    if recent.last_buy_on is not None
                    else None
                ),
                "last_sell_on": (
                    recent.last_sell_on.isoformat()
                    if recent.last_sell_on is not None
                    else None
                ),
            }
        )

    items.sort(key=_item_order)
    skipped.sort(key=lambda row: row["ticker"])
    return {
        "portfolio_id": str(loaded.id),
        "portfolio_version_id": version_id,
        "threshold": _money(threshold),
        "trade_window_days": TRADE_WINDOW_DAYS,
        "items": items,
        "skipped_no_price": skipped,
        "totals": {
            "sell_amount": _money(sell_amount),
            "buy_amount": _money(buy_amount),
            "net_cash_delta": _money(sell_amount - buy_amount),
        },
    }


def _load_portfolio(portfolio: Portfolio) -> Portfolio:
    cache = getattr(portfolio, "_prefetched_objects_cache", None)
    if cache is not None and "funds" in cache and "holding_accounts" in cache:
        return portfolio
    return (
        Portfolio.objects.filter(pk=portfolio.pk)
        .select_related("active_version")
        .prefetch_related(*PREFETCH)
        .get()
    )


def _empty_payload(
    portfolio: Portfolio,
    version_id: str | None,
    threshold: Decimal,
) -> ShoppingListPayload:
    return {
        "portfolio_id": str(portfolio.id),
        "portfolio_version_id": version_id,
        "threshold": _money(threshold),
        "trade_window_days": TRADE_WINDOW_DAYS,
        "items": [],
        "skipped_no_price": [],
        "totals": {
            "sell_amount": "0.00",
            "buy_amount": "0.00",
            "net_cash_delta": "0.00",
        },
    }


def _net_active_allocations(portfolio: Portfolio) -> dict[str, _TickerNet]:
    nets: dict[str, _TickerNet] = {}
    active_portfolio_version = portfolio.active_version
    if active_portfolio_version is None:
        return nets
    funds = list(portfolio.funds.all())
    in_scope: list[tuple[Fund, FundVersion]] = []
    for fund in funds:
        version = fund.active_version
        if version is None:
            continue
        linked = version.portfolio_version
        if linked is None or linked.pk != active_portfolio_version.pk:
            continue
        in_scope.append((fund, version))
    if not in_scope:
        return nets
    for fund, version in in_scope:
        _add_version_allocations(nets, fund, version)
    return nets


def _add_version_allocations(
    nets: dict[str, _TickerNet],
    fund: Fund,
    version: FundVersion,
) -> None:
    for allocation in version.allocations.all():
        ticker = allocation.ticker
        net = nets.get(ticker.symbol)
        if net is None:
            net = _TickerNet(ticker=ticker)
            nets[ticker.symbol] = net
        budget = allocation.budget
        net.total_budget += budget
        net.funds.append(
            _FundBudget(
                fund_id=str(fund.id),
                fund_name=fund.name,
                budget=budget,
            )
        )


def _checked_keys(version: PortfolioVersion) -> set[tuple[str, str]]:
    rows = ShoppingListCheck.objects.filter(
        portfolio_version=version,
        checked=True,
    ).values_list("ticker__symbol", "side")
    return {(ticker, side) for ticker, side in rows}


def save_shopping_list_check(
    portfolio_version: PortfolioVersion,
    ticker: Ticker,
    side: str,
    checked: bool,
) -> ShoppingListCheckPayload:
    checked_at = timezone.now() if checked else None
    row, _created = ShoppingListCheck.objects.update_or_create(
        portfolio_version=portfolio_version,
        ticker=ticker,
        side=side,
        defaults={
            "checked": checked,
            "checked_at": checked_at,
        },
    )
    return {
        "portfolio_version": str(portfolio_version.pk),
        "ticker": ticker.symbol,
        "side": row.side,
        "checked": row.checked,
        "checked_at": row.checked_at,
    }


def _held_symbol(position: HoldingAccountPosition) -> str:
    if position.ticker is not None:
        return position.ticker.symbol
    return position.ticker_symbol


def _held_quantities(portfolio: Portfolio) -> dict[str, Decimal]:
    held: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    for account in portfolio.holding_accounts.all():
        for position in account.positions.all():
            if position.quantity is None:
                continue
            held[_held_symbol(position)] += position.quantity
    return held


def _plan_trade(
    *,
    close_out: bool,
    budget_delta: Decimal,
    held_quantity: Decimal,
    price: Decimal,
    threshold: Decimal,
) -> tuple[str, int] | None:
    if close_out:
        shares = int(held_quantity)
        if shares <= 0:
            return None
        return "SELL", shares

    if abs(budget_delta) < threshold:
        return None

    if budget_delta < 0:
        wanted = int(abs(budget_delta) // price)
        shares = min(wanted, int(held_quantity))
        if shares <= 0:
            return None
        return "SELL", shares

    if budget_delta > 0:
        shares = int(budget_delta // price)
        if shares <= 0:
            return None
        return "BUY", shares

    return None


def _item_order(item: ShoppingListItem) -> tuple[int, Decimal, str]:
    side_rank = 0 if item["side"] == "SELL" else 1
    return (side_rank, -Decimal(item["estimated_amount"]), item["ticker"])


def _money(value: Decimal) -> str:
    return format(value.quantize(MONEY), "f")


def _quantity(value: Decimal) -> str:
    return format(value.quantize(QUANTITY), "f")
