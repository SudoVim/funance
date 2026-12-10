"""
Lifetime trading results for one fund.

Purchases, sales, and dividends are the lots whose ticker is in the fund's
active version. Sale interest is the bond-equivalent yield of those closed
sales. Dividend share is dividend revenue divided by net cost basis.
Total profit is sale profit plus dividend revenue.
"""

from collections.abc import Iterable
from decimal import Decimal
from typing import cast

from funds.models import Fund, FundVersion
from funds.portfolio.models import Portfolio
from holdings.models import (
    HoldingAccountAction,
    HoldingAccountGeneration,
    HoldingAccountPosition,
    HoldingAccountSale,
)
from holdings.positions.sale import PositionSale
from holdings.positions.sale_list import SaleList

MONEY = Decimal("0.00000001")


def fund_activity(
    portfolio: Portfolio,
    fund_id: str,
    symbol: str | None = None,
) -> dict[str, object] | None:
    fund = portfolio.funds.filter(pk=fund_id).first()
    if fund is None:
        return None

    symbols = _symbols(fund)
    if symbol is not None:
        if symbol not in symbols:
            return None
        symbols = [symbol]
    positions = HoldingAccountPosition.objects.filter(
        holding_account__portfolio=portfolio,
        ticker__symbol__in=symbols,
    )
    actions = HoldingAccountAction.objects.filter(position__in=positions)
    sales = HoldingAccountSale.objects.filter(position__in=positions).select_related(
        "position"
    )
    dividends = HoldingAccountGeneration.objects.filter(
        position__in=positions,
        event=HoldingAccountGeneration.Event.DIVIDEND,
    )

    purchased = Decimal("0")
    sold_cost = Decimal("0")
    for action in actions.iterator():
        amount = action.quantity * action.price
        if action.action == HoldingAccountAction.Action.BUY:
            purchased += amount
        else:
            sold_cost += amount

    sale_amount = Decimal("0")
    sale_profit = Decimal("0")
    closed: list[PositionSale] = []
    for sale in sales.iterator():
        sale_amount += sale.quantity * sale.sale_price
        sale_profit += (sale.sale_price - sale.purchase_price) * sale.quantity
        closed.append(sale.position_sale)

    dividend_revenue = Decimal("0")
    for dividend in dividends.iterator():
        dividend_revenue += dividend.amount

    net_cost_basis = purchased - sold_cost
    dividend_share = None
    if net_cost_basis > 0:
        dividend_share = dividend_revenue / net_cost_basis

    return {
        "purchased": _money(purchased),
        "sale_amount": _money(sale_amount),
        "net_cost_basis": _money(net_cost_basis),
        "sale_profit": _money(sale_profit),
        "sale_interest": (
            None if len(closed) == 0 else _money(SaleList(closed).total_interest())
        ),
        "dividend_revenue": _money(dividend_revenue),
        "dividend_cost_share": (
            None if dividend_share is None else _money(dividend_share)
        ),
        "total_profit": _money(sale_profit + dividend_revenue),
    }


def _symbols(fund: Fund) -> list[str]:
    version = cast(FundVersion | None, fund.active_version)
    if version is None:
        return []
    symbols = cast(
        Iterable[str | None],
        version.allocations.values_list("ticker__symbol", flat=True),
    )
    return [symbol for symbol in symbols if symbol]


def _money(value: Decimal) -> str:
    return format(value.quantize(MONEY), "f")
