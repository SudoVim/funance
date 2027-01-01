"""
Portfolio drift: template, planning, and holding weights per ticker.

Weights roll up the same ticker across active fund versions on the
portfolio's active version. Holding weights use live ``position_value``
at portfolio scope, matching the shopping list.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal, TypedDict

from funds.models import FundTemplate, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio
from funds.shopping_list import PREFETCH as SHOPPING_LIST_PREFETCH
from holdings.models import HoldingAccountPosition
from tickers.models import Ticker

WEIGHT_PLACES = Decimal("0.00000001")

DriftBasis = Literal[
    "planning_vs_template", "holdings_vs_planning", "holdings_vs_template"
]

DEFAULT_BASIS: DriftBasis = "holdings_vs_planning"

PREFETCH: tuple[str, ...] = SHOPPING_LIST_PREFETCH


class DriftTickerRow(TypedDict):
    ticker: str
    template_weight: str | None
    planning_weight: str
    holding_weight: str
    planning_vs_template: str | None
    holdings_vs_planning: str
    holdings_vs_template: str | None
    planning_vs_template_breach: bool | None
    holdings_vs_planning_breach: bool | None
    holdings_vs_template_breach: bool | None


class DriftPayload(TypedDict):
    portfolio_id: str
    portfolio_version_id: str | None
    basis: str
    absolute_band_pct: str | None
    as_of: str
    tickers: list[DriftTickerRow]


@dataclass
class _TickerRollup:
    ticker: Ticker
    planning_budget: Decimal = Decimal("0")
    template_budget: Decimal = Decimal("0")
    funds_missing_template: bool = False


def parse_basis(raw: str | None) -> DriftBasis:
    if raw is None or raw == "":
        return DEFAULT_BASIS
    value = raw.strip()
    if value == "planning_vs_template":
        return "planning_vs_template"
    if value == "holdings_vs_planning":
        return "holdings_vs_planning"
    if value == "holdings_vs_template":
        return "holdings_vs_template"
    raise ValueError(
        "Use planning_vs_template, holdings_vs_planning, or holdings_vs_template."
    )


def parse_absolute_band_pct(raw: str | None) -> Decimal | None:
    if raw is None or raw == "":
        return None
    try:
        value = Decimal(raw)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Enter a non-negative decimal.") from exc
    if not value.is_finite() or value < 0:
        raise ValueError("Enter a non-negative decimal.")
    return value


def portfolio_drift(
    portfolio: Portfolio,
    *,
    basis: DriftBasis = DEFAULT_BASIS,
    absolute_band_pct: Decimal | None = None,
    as_of: datetime.date,
) -> DriftPayload:
    loaded = _load_portfolio_drill(portfolio)
    version_id = (
        str(loaded.active_version.pk) if loaded.active_version is not None else None
    )
    empty: DriftPayload = {
        "portfolio_id": str(loaded.id),
        "portfolio_version_id": version_id,
        "basis": basis,
        "absolute_band_pct": _band_echo(absolute_band_pct),
        "as_of": as_of.isoformat(),
        "tickers": [],
    }
    if loaded.active_version is None:
        return empty

    rollups, total_planning_budget = _rollup_allocations(loaded)
    if not rollups:
        return empty

    held = _held_quantities(loaded)
    holding_values: dict[str, Decimal] = {}
    total_holding_value = Decimal("0")
    for symbol, rollup in rollups.items():
        price = rollup.ticker.current_price
        quantity = held.get(symbol, Decimal("0"))
        value = quantity * price if price > 0 else Decimal("0")
        holding_values[symbol] = value
        total_holding_value += value

    band = absolute_band_pct / Decimal("100") if absolute_band_pct is not None else None
    rows: list[DriftTickerRow] = []
    for symbol in sorted(rollups):
        rollup = rollups[symbol]
        planning_weight = (
            rollup.planning_budget / total_planning_budget
            if total_planning_budget > 0
            else Decimal("0")
        )
        holding_weight = (
            holding_values[symbol] / total_holding_value
            if total_holding_value > 0
            else Decimal("0")
        )
        template_weight: Decimal | None
        if rollup.funds_missing_template:
            template_weight = None
        elif total_planning_budget > 0:
            template_weight = rollup.template_budget / total_planning_budget
        else:
            template_weight = Decimal("0")

        planning_vs_template = (
            planning_weight - template_weight if template_weight is not None else None
        )
        holdings_vs_planning = holding_weight - planning_weight
        holdings_vs_template = (
            holding_weight - template_weight if template_weight is not None else None
        )
        rows.append(
            {
                "ticker": symbol,
                "template_weight": (
                    _weight_str(template_weight)
                    if template_weight is not None
                    else None
                ),
                "planning_weight": _weight_str(planning_weight),
                "holding_weight": _weight_str(holding_weight),
                "planning_vs_template": (
                    _weight_str(planning_vs_template)
                    if planning_vs_template is not None
                    else None
                ),
                "holdings_vs_planning": _weight_str(holdings_vs_planning),
                "holdings_vs_template": (
                    _weight_str(holdings_vs_template)
                    if holdings_vs_template is not None
                    else None
                ),
                "planning_vs_template_breach": _breach(planning_vs_template, band),
                "holdings_vs_planning_breach": _breach(holdings_vs_planning, band),
                "holdings_vs_template_breach": _breach(holdings_vs_template, band),
            }
        )

    rows.sort(key=lambda row: row["ticker"])
    return {
        "portfolio_id": str(loaded.id),
        "portfolio_version_id": version_id,
        "basis": basis,
        "absolute_band_pct": _band_echo(absolute_band_pct),
        "as_of": as_of.isoformat(),
        "tickers": rows,
    }


def _load_portfolio_drill(portfolio: Portfolio) -> Portfolio:
    cache = getattr(portfolio, "_prefetched_objects_cache", None)
    if cache is not None and "funds" in cache and "holding_accounts" in cache:
        return portfolio
    return (
        Portfolio.objects.filter(pk=portfolio.pk)
        .select_related("active_version")
        .prefetch_related(*PREFETCH)
        .get()
    )


def _rollup_allocations(
    portfolio: Portfolio,
) -> tuple[dict[str, _TickerRollup], Decimal]:
    rollups: dict[str, _TickerRollup] = {}
    total_planning = Decimal("0")
    active_portfolio_version = portfolio.active_version
    if active_portfolio_version is None:
        return rollups, total_planning

    funds = list(portfolio.funds.all())
    template_fund_ids = set(
        FundTemplate.objects.filter(
            derived_fund_id__in=[fund.pk for fund in funds],
        ).values_list("derived_fund_id", flat=True)
    )
    for fund in funds:
        raw_version = fund.active_version
        if raw_version is None:
            continue
        version: FundVersion = raw_version
        linked = version.portfolio_version
        if linked is None or linked.pk != active_portfolio_version.pk:
            continue
        has_template = fund.pk in template_fund_ids
        allocations: list[FundVersionAllocation] = list(version.allocations.all())
        for allocation in allocations:
            symbol = allocation.ticker.symbol
            rollup = rollups.get(symbol)
            if rollup is None:
                rollup = _TickerRollup(ticker=allocation.ticker)
                rollups[symbol] = rollup
            budget = allocation.budget
            rollup.planning_budget += budget
            total_planning += budget
            if has_template:
                template_fraction = (
                    Decimal(allocation.target_shares) / Decimal(version.shares)
                    if version.shares > 0
                    else Decimal("0")
                )
                rollup.template_budget += version.budget * template_fraction
            else:
                rollup.funds_missing_template = True

    return rollups, total_planning


def _held_quantities(portfolio: Portfolio) -> dict[str, Decimal]:
    held: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    for account in portfolio.holding_accounts.all():
        for position in account.positions.all():
            if position.quantity is None:
                continue
            held[_held_symbol(position)] += position.quantity
    return held


def _held_symbol(position: HoldingAccountPosition) -> str:
    if position.ticker is not None:
        return position.ticker.symbol
    return position.ticker_symbol


def _band_echo(absolute_band_pct: Decimal | None) -> str | None:
    if absolute_band_pct is None:
        return None
    return _weight_str(absolute_band_pct / Decimal("100"))


def _breach(delta: Decimal | None, band: Decimal | None) -> bool | None:
    if band is None or delta is None:
        return None
    return abs(delta) > band


def _weight_str(value: Decimal) -> str:
    return format(value.quantize(WEIGHT_PLACES), "f")
