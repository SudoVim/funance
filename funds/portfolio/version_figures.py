"""
Cash and basis figures for one portfolio version.

Sale revenue is closed-sale proceeds in the version window.
Dividend revenue is dividend generations in that window.
Cost basis is the remaining purchase cost of this version's fund tickers.
A closed version reconstructs that cost through the end date. An open
version uses live position cost. Start cost is remaining purchase cost
before the start date. Reconstruction prefers a document parse as of
that day, so splits, reverse splits, merger splits, and distributions
keep buy and sell quantities in one unit. When an account has no
documents, remaining cost is stored buy cost minus stored sale-lot cost.
Value change separate from cost basis is the change in unrealized gain:
market-value change minus cost-basis change.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from decimal import Decimal

from funds.models import FundVersionAllocation
from funds.portfolio.models import PortfolioVersion
from holdings.account import parse_positions
from holdings.models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountGeneration,
    HoldingAccountPosition,
    HoldingAccountSale,
)
from holdings.positions.position_set import PositionSet

MONEY = Decimal("0.00000001")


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


def _stored_cost_as_of(
    position: HoldingAccountPosition, as_of: datetime.date
) -> Decimal:
    """
    Remaining cost from stored buys and sale lots.

    Split-adjusted quantity and price keep ``quantity * price`` unchanged,
    so this stays correct when earlier buys are still in pre-split units
    and later sales are in post-split units.
    """
    buy_cost = Decimal("0")
    for action in position.actions.all():
        if action.purchased_on > as_of:
            continue
        if action.action == HoldingAccountAction.Action.BUY:
            buy_cost += action.quantity * action.price
    sold_cost = Decimal("0")
    for sale in position.sales.all():
        if sale.sale_date > as_of:
            continue
        sold_cost += sale.quantity * sale.purchase_price
    return buy_cost - sold_cost


def _parsed_positions_as_of(
    account: HoldingAccount,
    as_of: datetime.date,
    cache: dict[object, PositionSet],
) -> PositionSet:
    cached = cache.get(account.pk)
    if cached is not None:
        return cached
    parsed = parse_positions(account, as_of)
    cache[account.pk] = parsed
    return parsed


def _account_has_documents(account: HoldingAccount) -> bool:
    return account.documents.exists()


def _reconstructed_cost_basis(
    version: PortfolioVersion,
    as_of: datetime.date,
) -> Decimal:
    accounts = list(version.portfolio.holding_accounts.all())
    parsed_by_account: dict[object, PositionSet] = {}
    stored_positions = list(
        HoldingAccountPosition.objects.filter(
            holding_account__portfolio=version.portfolio,
        )
        .select_related("holding_account")
        .prefetch_related("actions", "sales")
    )
    total = Decimal("0")
    for tickers in _version_tickers_by_fund(version):
        for account in accounts:
            if _account_has_documents(account):
                positions = _parsed_positions_as_of(account, as_of, parsed_by_account)
                for symbol in tickers:
                    if symbol in positions:
                        total += positions[symbol].cost_basis
                continue
            for position in stored_positions:
                if position.holding_account.pk != account.pk:
                    continue
                if position.ticker_symbol not in tickers:
                    continue
                total += _stored_cost_as_of(position, as_of)
    return _money(total)


def _live_cost_basis(version: PortfolioVersion) -> Decimal:
    total = Decimal("0")
    for fund_version in version.fund_versions.all():
        total += fund_version.cost_basis
    return _money(total)


def start_cost_basis(version: PortfolioVersion) -> Decimal | None:
    start, _ = _version_dates(version)
    if start is None:
        return None
    return _reconstructed_cost_basis(version, start - datetime.timedelta(days=1))


def current_cost_basis(version: PortfolioVersion) -> Decimal:
    if version.active:
        return _live_cost_basis(version)
    _, end = _version_dates(version)
    if end is None:
        return _live_cost_basis(version)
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
