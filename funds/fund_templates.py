"""
Fund template weight computation, target sync, and DCA glide toward targets.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Protocol, cast

from django.db import transaction
from django_rq import job
from django.db.models import prefetch_related_objects
from django.utils import timezone

from funds.models import (
    Fund,
    FundHoldingsSnapshot,
    FundTemplate,
    FundVersion,
    FundVersionAllocation,
)
from tickers.models import Ticker

logger = logging.getLogger(__name__)


class TemplateWeightsSource(Protocol):
    def raw_weights(self) -> dict[str, Decimal]: ...


class InternalFundSource:
    def __init__(self, fund: Fund, weight_basis: str) -> None:
        self.fund = fund
        self.weight_basis = weight_basis

    def raw_weights(self) -> dict[str, Decimal]:
        active_version = self.fund.active_version
        if active_version is None:
            raise ValueError("Source fund has no active version.")
        version: FundVersion = active_version
        prefetch_related_objects(
            [version],
            *FundVersion.Prefetch.PositionValue,
        )
        allocations: list[FundVersionAllocation] = list(
            version.allocations.select_related("ticker").all()
        )
        if not allocations:
            raise ValueError("Source fund active version has no allocations.")

        if self.weight_basis == FundTemplate.WeightBasis.BROKERAGE:
            values: dict[str, Decimal] = {}
            total = Decimal("0")
            for allocation in allocations:
                value = allocation.position_value
                if value <= 0:
                    continue
                symbol = allocation.ticker.symbol
                values[symbol] = values.get(symbol, Decimal("0")) + value
                total += value
        else:
            values = {}
            total = Decimal("0")
            for allocation in allocations:
                if allocation.shares <= 0:
                    continue
                symbol = allocation.ticker.symbol
                values[symbol] = Decimal(allocation.shares)
                total += Decimal(allocation.shares)

        if total <= 0:
            raise ValueError("Source fund has zero total weight.")

        return {symbol: value / total for symbol, value in values.items()}


class ExternalHoldingsSource:
    def __init__(self, snapshot: FundHoldingsSnapshot) -> None:
        self.snapshot = snapshot

    def raw_weights(self) -> dict[str, Decimal]:
        rows = list(self.snapshot.holdings.select_related("ticker").all())
        if not rows:
            raise ValueError("Holdings snapshot has no rows.")
        total = sum((row.weight for row in rows), Decimal("0"))
        if total <= 0:
            raise ValueError("Holdings snapshot weights sum to zero.")
        return {row.ticker.symbol: row.weight / total for row in rows}


def _as_str_set(value: object) -> set[str]:
    if not value:
        return set()
    if isinstance(value, (list, tuple)):
        return {str(item) for item in cast(Sequence[object], value)}
    return {str(value)}


def _parse_filter_decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def apply_filter_rules(
    raw: dict[str, Decimal],
    rules: Mapping[str, object],
    sectors_by_symbol: Mapping[str, str],
) -> dict[str, Decimal]:
    if not raw:
        raise ValueError("Template source returned no weights.")

    filtered = {symbol: w for symbol, w in raw.items() if w > 0}

    sectors = rules.get("sectors")
    if sectors:
        sector_set = _as_str_set(sectors)
        filtered = {
            symbol: w
            for symbol, w in filtered.items()
            if sectors_by_symbol.get(symbol, "") in sector_set
        }

    min_weight = _parse_filter_decimal(rules.get("min_weight"))
    if min_weight is not None:
        filtered = {symbol: w for symbol, w in filtered.items() if w >= min_weight}

    max_positions = rules.get("max_positions")
    if max_positions is not None:
        limit = int(max_positions)  # pyright: ignore[reportArgumentType]
        ordered = sorted(filtered.items(), key=lambda item: item[1], reverse=True)
        filtered = dict(ordered[:limit])

    min_cum = _parse_filter_decimal(rules.get("min_cumulative_weight"))
    if min_cum is not None:
        ordered = sorted(filtered.items(), key=lambda item: item[1], reverse=True)
        cumulative = Decimal("0")
        kept: dict[str, Decimal] = {}
        for symbol, weight in ordered:
            kept[symbol] = weight
            cumulative += weight
            if cumulative >= min_cum:
                break
        filtered = kept

    exclude = rules.get("exclude_symbols")
    if exclude:
        exclude_set = _as_str_set(exclude)
        filtered = {
            symbol: w for symbol, w in filtered.items() if symbol not in exclude_set
        }

    include = rules.get("include_symbols")
    if include:
        include_set = _as_str_set(include)
        filtered = {
            symbol: w for symbol, w in filtered.items() if symbol in include_set
        }

    if not filtered:
        raise ValueError("Template filters removed every symbol.")

    total = sum(filtered.values(), Decimal("0"))
    if total <= 0:
        raise ValueError("Filtered template weights sum to zero.")

    return {symbol: w / total for symbol, w in filtered.items()}


def _target_budget(
    version: FundVersion,
    template: FundTemplate,
) -> int:
    pool = version.shares
    if template.renormalize_mode == FundTemplate.RenormalizeMode.CASH_SLEEVE:
        invested = template.target_invested_percent
        if invested < 0 or invested > 100:
            raise ValueError("target_invested_percent must be between 0 and 100.")
        return pool * invested // 100
    return pool


def distribute_integer_shares(
    weights: dict[str, Decimal],
    pool: int,
) -> dict[str, int]:
    if pool < 0:
        raise ValueError("Share pool cannot be negative.")
    if pool == 0:
        return dict.fromkeys(weights, 0)
    if not weights:
        return {}

    symbols = list(weights.keys())
    raw = {symbol: weights[symbol] * Decimal(pool) for symbol in symbols}
    floors = {symbol: int(raw[symbol]) for symbol in symbols}
    assigned = sum(floors.values())
    remainder = pool - assigned
    order = sorted(symbols, key=lambda s: raw[s] - floors[s], reverse=True)
    result = floors.copy()
    for symbol in order[:remainder]:
        result[symbol] += 1
    return result


def compute_template_target_shares(
    template: FundTemplate,
    version: FundVersion,
) -> dict[str, int]:
    source = _template_source(template)
    raw = source.raw_weights()
    sectors = _sectors_for_symbols(list(raw.keys()))
    rules = cast(Mapping[str, object], template.filter_rules or {})
    normalized = apply_filter_rules(raw, rules, sectors)
    budget = _target_budget(version, template)
    return distribute_integer_shares(normalized, budget)


def _sectors_for_symbols(symbols: list[str]) -> dict[str, str]:
    return {
        row.symbol: row.sector or ""
        for row in Ticker.objects.filter(symbol__in=symbols).only("symbol", "sector")
    }


def _template_source(template: FundTemplate) -> TemplateWeightsSource:
    if template.source_type == FundTemplate.SourceType.INTERNAL_FUND:
        if template.source_fund is None:
            raise ValueError("Template is missing source_fund.")
        return InternalFundSource(template.source_fund, template.weight_basis)
    if template.holdings_snapshot is None:
        raise ValueError("Template is missing holdings_snapshot.")
    return ExternalHoldingsSource(template.holdings_snapshot)


@transaction.atomic
def sync_fund_template_targets(template: FundTemplate) -> FundVersion:
    fund = template.derived_fund
    active_version = fund.active_version
    if active_version is None:
        raise ValueError("Derived fund has no active version.")
    version: FundVersion = active_version
    if not version.active:
        raise ValueError("Template target sync only updates the active fund version.")

    target_by_symbol = compute_template_target_shares(template, version)
    template_symbols = set(target_by_symbol.keys())

    allocation_rows: list[FundVersionAllocation] = list(
        version.allocations.select_related("ticker").all()
    )
    existing: dict[str, FundVersionAllocation] = {
        allocation.ticker.symbol: allocation for allocation in allocation_rows
    }

    to_update: list[FundVersionAllocation] = []
    to_create: list[FundVersionAllocation] = []

    for symbol, target_shares in target_by_symbol.items():
        allocation = existing.get(symbol)
        if allocation is None:
            ticker, _ = Ticker.objects.get_or_create(symbol=symbol)
            to_create.append(
                FundVersionAllocation(
                    version=version,
                    ticker=ticker,
                    shares=0,
                    target_shares=target_shares,
                )
            )
        else:
            allocation.target_shares = target_shares
            to_update.append(allocation)

    for symbol, allocation in existing.items():
        if symbol in template_symbols:
            continue
        if allocation.target_shares != 0:
            allocation.target_shares = 0
            to_update.append(allocation)

    if to_create:
        _ = FundVersionAllocation.objects.bulk_create(to_create)
    if to_update:
        _ = FundVersionAllocation.objects.bulk_update(
            to_update, fields=["target_shares"]
        )

    template.last_targets_synced_at = timezone.now()
    template.save(update_fields=["last_targets_synced_at", "updated_at"])
    return version


def _proposed_glide_shares(
    allocation: FundVersionAllocation,
    shift: int,
) -> int:
    delta = allocation.target_shares - allocation.shares
    if delta == 0:
        return allocation.shares
    step = int(abs(delta) * shift / 100)
    if step == 0:
        return allocation.shares
    if delta > 0:
        return allocation.shares + min(delta, step)
    return allocation.shares - min(-delta, step)


def _trim_excess_proposed(
    proposed: dict[FundVersionAllocation, int],
    pool: int,
) -> None:
    excess = sum(proposed.values()) - pool
    if excess <= 0:
        return

    def donor_key(allocation: FundVersionAllocation) -> tuple[int, int, int]:
        shares = proposed[allocation]
        target = allocation.target_shares
        above_target = shares > target
        zero_target = target == 0
        return (
            0 if above_target else 1,
            0 if zero_target else 1,
            -shares,
        )

    donors = sorted(proposed.keys(), key=donor_key)
    for allocation in donors:
        if excess <= 0:
            break
        current = proposed[allocation]
        if current <= 0:
            continue
        take = min(current, excess)
        proposed[allocation] = current - take
        excess -= take

    if excess > 0:
        raise ValueError(
            "DCA glide could not reduce planning shares within the share pool."
        )


@transaction.atomic
def advance_fund_template_dca(fund_version: FundVersion) -> None:
    if not fund_version.active:
        raise ValueError("DCA glide only updates the active fund version.")

    allocations: list[FundVersionAllocation] = list(fund_version.allocations.all())
    shift = fund_version.template_shift_percentage
    proposed = {
        allocation: _proposed_glide_shares(allocation, shift)
        for allocation in allocations
    }
    _trim_excess_proposed(proposed, fund_version.shares)

    to_update: list[FundVersionAllocation] = []
    for allocation, shares in proposed.items():
        if allocation.shares != shares:
            allocation.shares = shares
            to_update.append(allocation)

    if to_update:
        _ = FundVersionAllocation.objects.bulk_update(to_update, fields=["shares"])


def sync_fund_template_targets_for_version(fund_version: FundVersion) -> FundVersion:
    template = FundTemplate.objects.filter(derived_fund=fund_version.fund).first()
    if template is None:
        raise ValueError("Fund has no template.")
    active = fund_version.fund.active_version
    if active is None or fund_version.pk != active.pk:
        raise ValueError("Template sync applies to the fund's active version only.")
    return sync_fund_template_targets(template)


def copy_template_shift_to_new_version(
    fund_version: FundVersion,
    template: FundTemplate | None,
) -> int:
    if template is None:
        return fund_version.template_shift_percentage
    return template.template_shift_percentage


def sync_auto_fund_template_targets() -> int:
    """
    Sync ``target_shares`` for every template with ``auto_sync_targets`` enabled.

    Manual ``POST …/sync_targets/`` and ``POST …/sync_template_targets/`` remain
    available for any template regardless of this flag.
    """
    templates = FundTemplate.objects.filter(auto_sync_targets=True).select_related(
        "derived_fund",
        "derived_fund__active_version",
        "source_fund",
        "holdings_snapshot",
    )
    synced = 0
    for template in templates:
        try:
            _ = sync_fund_template_targets(template)
        except ValueError:
            logger.exception(
                "Auto fund template target sync failed for template pk=%s",
                template.pk,
            )
            continue
        synced += 1
    return synced


@job("low")
def sync_auto_fund_template_targets_job() -> None:
    _ = sync_auto_fund_template_targets()
