"""
Interest still available on unsold lots.

This is the value-weighted annualized return of remaining purchases marked to
today's price (``AvailablePurchases.total_interest``). It is not
``PortfolioWeek.sale_interest``, which is the bond-equivalent yield of sales
that already closed that week.
"""

from collections.abc import Iterable
from decimal import Decimal
from typing import cast

from django.db.models import QuerySet

from funds.models import Fund, FundVersion
from funds.portfolio.models import Portfolio
from holdings.models import HoldingAccount, HoldingAccountPosition

RATE = Decimal("0.00000001")

PREFETCH: tuple[str, ...] = (
    "holding_accounts__positions__ticker",
    "holding_accounts__positions__actions",
    "funds__active_version__allocations__ticker",
    "funds__active_version__fund__portfolio__holding_accounts__positions__ticker",
    "funds__active_version__fund__portfolio__holding_accounts__positions__actions",
)


def portfolio_interest(portfolio: Portfolio) -> dict[str, object]:
    loaded = Portfolio.objects.filter(pk=portfolio.pk).prefetch_related(*PREFETCH).get()
    funds = sorted(loaded.funds.all(), key=lambda fund: fund.name.lower())
    return {
        "available_interest": _rate(_positions(loaded.holding_accounts.all())),
        "funds": [
            {
                "id": str(fund.id),
                "name": fund.name,
                "available_interest": _rate(_fund_positions(fund)),
                "tickers": _fund_ticker_rates(fund),
            }
            for fund in funds
        ],
    }


def ticker_interest(
    portfolio: Portfolio, fund_id: str, symbol: str
) -> dict[str, str | None] | None:
    """
    Open-lot yield for one ticker in one fund.

    ``None`` means the fund or ticker is not there. A present ticker with no
    open lots returns ``available_interest: None``.
    """
    fund = portfolio.funds.filter(pk=fund_id).first()
    if fund is None:
        return None
    version = fund.active_version
    if version is None:
        return None
    if not version.allocations.filter(ticker__symbol=symbol).exists():
        return None
    positions = (
        HoldingAccountPosition.objects.filter(
            holding_account__portfolio=portfolio,
            ticker__symbol=symbol,
        )
        .select_related("ticker")
        .prefetch_related("actions")
    )
    return {"available_interest": _rate(positions)}


def _positions(
    accounts: QuerySet[HoldingAccount],
) -> Iterable[HoldingAccountPosition]:
    for account in accounts:
        yield from account.positions.all()


def _fund_positions(fund: Fund) -> Iterable[HoldingAccountPosition]:
    version = cast(FundVersion | None, fund.active_version)
    if version is None:
        return
    for allocation in version.allocations.all():
        yield from allocation.positions


def _fund_ticker_rates(fund: Fund) -> list[dict[str, str | None]]:
    version = cast(FundVersion | None, fund.active_version)
    if version is None:
        return []
    rows: list[dict[str, str | None]] = []
    for allocation in version.allocations.all():
        symbol = allocation.ticker.symbol
        rows.append(
            {
                "symbol": symbol,
                "available_interest": _rate(allocation.positions),
            }
        )
    rows.sort(key=lambda row: row["symbol"] or "")
    return rows


def _rate(positions: Iterable[HoldingAccountPosition]) -> str | None:
    weighted = Decimal("0")
    total = Decimal("0")
    seen: set[object] = set()
    for position in positions:
        if position.pk in seen:
            continue
        seen.add(position.pk)
        ticker = position.ticker
        if ticker is None or not ticker.price:
            continue
        purchases = position.available_purchases
        if len(purchases) == 0:
            continue
        try:
            value = purchases.potential_value(ticker.price)
            rate = purchases.total_interest(ticker.price)
        except (ZeroDivisionError, ArithmeticError):
            continue
        if value == 0:
            continue
        weighted += rate * value
        total += value
    if total == 0:
        return None
    return format((weighted / total).quantize(RATE), "f")
