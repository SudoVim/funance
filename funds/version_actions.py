from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from django.db import transaction

from django_helpers.prefetch import prefetch
from funds.funds import reset_portfolio_to_value
from funds.models import FundVersion, FundVersionAllocation


def apply_portfolio_share_action(fund_version: FundVersion) -> None:
    """
    Add or remove portfolio shares on the given *fund_version*.

    This does not apply allocation actions. A missing action leaves portfolio
    shares unchanged.
    """
    match fund_version.version_action:
        case FundVersion.VersionAction.HOLD:
            delta = 0
            reset_portfolio_to_value(fund_version)
        case FundVersion.VersionAction.HOLD_AND_ADD:
            reset_portfolio_to_value(fund_version)
            delta = fund_version.modify_shares
        case FundVersion.VersionAction.ADD:
            delta = fund_version.modify_shares
        case FundVersion.VersionAction.HOLD_AND_REMOVE:
            reset_portfolio_to_value(fund_version)
            delta = -fund_version.modify_shares
        case FundVersion.VersionAction.REMOVE:
            delta = -fund_version.modify_shares
        case _:
            return

    fund_version.portfolio_shares = max(0, fund_version.portfolio_shares + delta)
    fund_version.save(update_fields=["portfolio_shares", "updated_at"])


def apply_version_actions(fund_version: FundVersion) -> None:
    """
    Apply all version actions for the given *fund_version*.
    """
    with transaction.atomic():
        _apply_version_actions(fund_version)


@dataclass(frozen=True)
class AllocationActionOverride:
    """
    Unsaved allocation action used only for a dry-run preview.
    """

    id: UUID
    version_action: str | None = None
    modify_shares: int | None = None


@dataclass(frozen=True)
class AllocationBudgetPreview:
    id: UUID
    ticker: str
    budget: Decimal
    budget_delta: Decimal
    budget_delta_shares: Decimal


@dataclass(frozen=True)
class VersionActionsPreview:
    id: UUID
    budget: Decimal
    budget_delta: Decimal
    allocations: list[AllocationBudgetPreview]


def preview_version_actions(
    fund_version: FundVersion,
    overrides: Sequence[AllocationActionOverride] = (),
) -> VersionActionsPreview:
    """
    Project budget figures after ``apply_version_actions`` without keeping
    the writes.

    Optional *overrides* replace saved ``version_action`` and
    ``modify_shares`` on matching allocations for this run only. The
    apply runs inside a savepoint that is always rolled back, so preview
    and apply share one implementation.
    """
    with transaction.atomic():
        savepoint = transaction.savepoint()
        try:
            _overlay_allocation_actions(fund_version, overrides)
            apply_version_actions(fund_version)
            return _budget_preview(fund_version.pk)
        finally:
            transaction.savepoint_rollback(savepoint)


def _overlay_allocation_actions(
    fund_version: FundVersion,
    overrides: Sequence[AllocationActionOverride],
) -> None:
    if not overrides:
        return

    allocations = {
        allocation.pk: allocation
        for allocation in FundVersionAllocation.objects.filter(version=fund_version)
    }
    seen: set[UUID] = set()
    for override in overrides:
        if override.id in seen:
            raise ValueError(f"Duplicate allocation {override.id}.")
        seen.add(override.id)
        allocation = allocations.get(override.id)
        if allocation is None:
            raise ValueError(f"Allocation {override.id} is not on this fund version.")
        update_fields: list[str] = []
        if override.version_action is not None:
            allocation.version_action = override.version_action
            update_fields.append("version_action")
        if override.modify_shares is not None:
            allocation.modify_shares = override.modify_shares
            update_fields.append("modify_shares")
        if not update_fields:
            raise ValueError(
                f"Allocation {override.id} needs version_action or modify_shares."
            )
        update_fields.append("updated_at")
        allocation.save(update_fields=update_fields)


def _budget_preview(fund_version_id: UUID) -> VersionActionsPreview:
    fund_version = (
        FundVersion.objects.select_related(
            "fund",
            "portfolio_version",
            "portfolio_version__portfolio",
        )
        .prefetch_related(
            *(FundVersion.Prefetch.PositionValue | prefetch("allocations", "ticker"))
        )
        .get(pk=fund_version_id)
    )
    allocations = [
        AllocationBudgetPreview(
            id=allocation.pk,
            ticker=allocation.ticker.symbol,
            budget=allocation.budget,
            budget_delta=allocation.budget_delta,
            budget_delta_shares=allocation.budget_delta_shares,
        )
        for allocation in sorted(
            fund_version.allocations.all(),
            key=lambda allocation: allocation.ticker.symbol,
        )
    ]
    return VersionActionsPreview(
        id=fund_version.pk,
        budget=fund_version.budget,
        budget_delta=fund_version.budget_delta,
        allocations=allocations,
    )


def _position_aligned_budget_delta_shares(
    allocation: FundVersionAllocation,
    fund_budget: Decimal,
    total_position_value: Decimal,
) -> Decimal:
    """
    Brokerage-share gap between this allocation's position and the budget it
    would have if fund shares matched position weight.

    Stored ``shares`` are a previous plan. Using them here adds that plan's
    gap on top of ``modify_shares``.
    """
    price = allocation.ticker.current_price
    if price == 0 or total_position_value == 0:
        return Decimal("0")
    implied_budget = fund_budget * allocation.position_value / total_position_value
    return ((implied_budget - allocation.position_value) / price).quantize(
        Decimal("0.01")
    )


def _apply_version_actions(fund_version: FundVersion) -> None:
    portfolio_version = fund_version.portfolio_version
    if portfolio_version is None:
        raise AssertionError("No portfolio version for fund version")

    allocations = list(fund_version.allocations.select_related("ticker"))
    fund_budget = fund_version.budget
    total_position_value = sum(
        (allocation.position_value for allocation in allocations),
        Decimal("0"),
    )

    # Portfolio-share change for the explicit sale or buy. The gap is the one
    # a fresh position allocation would have, so a stale share split does not
    # move the fund.
    value_delta = Decimal("0")
    for allocation in allocations:
        match allocation.version_action:
            case FundVersionAllocation.VersionAction.SELL_REMOVE_SHARES:
                aligned_delta = _position_aligned_budget_delta_shares(
                    allocation,
                    fund_budget,
                    total_position_value,
                )
                share_delta = aligned_delta - allocation.modify_shares
            case FundVersionAllocation.VersionAction.BUY:
                aligned_delta = _position_aligned_budget_delta_shares(
                    allocation,
                    fund_budget,
                    total_position_value,
                )
                share_delta = aligned_delta + allocation.modify_shares
            case _:
                continue

        value_delta += allocation.ticker.current_price * share_delta

    # Figure out how much the portfolio shares should be modified by
    portfolio_share_value = (
        portfolio_version.start_budget / portfolio_version.current_shares
    )
    if portfolio_share_value is None:
        raise AssertionError("Portfolio share value is $0")

    portfolio_share_delta = value_delta / portfolio_share_value
    fund_version.portfolio_shares += int(
        Decimal(portfolio_share_delta).quantize(Decimal("1"))
    )
    fund_version.save(update_fields=["portfolio_shares", "updated_at"])

    # Next, we can figure out which positions need their shares adjusted
    # because of an explicit hold, sell, buy operation.
    for allocation in allocations:
        share_delta = 0
        match allocation.version_action:
            case FundVersionAllocation.VersionAction.HOLD:
                share_delta = 0
            case FundVersionAllocation.VersionAction.SELL_REALLOCATE_SHARES:
                share_delta = -allocation.modify_shares
            case FundVersionAllocation.VersionAction.SELL_REMOVE_SHARES:
                share_delta = -allocation.modify_shares
            case FundVersionAllocation.VersionAction.BUY:
                share_delta = allocation.modify_shares
            case _:
                continue

        new_value = (
            Decimal(allocation.position_shares + share_delta)
            * allocation.ticker.current_price
        )
        allocation.shares = int(
            Decimal(new_value / fund_version.budget * fund_version.shares).quantize(
                Decimal("1")
            )
        )
        allocation.save(update_fields=["shares", "updated_at"])

    explicit_shares = sum(
        allocation.shares
        for allocation in allocations
        if allocation.version_action != FundVersionAllocation.VersionAction.FLOAT
    )
    remaining_shares = fund_version.shares - explicit_shares
    float_allocations = [
        allocation
        for allocation in allocations
        if allocation.version_action == FundVersionAllocation.VersionAction.FLOAT
    ]
    float_value = sum(
        (allocation.position_value for allocation in float_allocations),
        Decimal("0"),
    )
    if float_value == 0:
        return

    # Give the unallocated pool to FLOAT names by position value. Stored
    # shares would otherwise keep a previous plan's weights. Quantize each
    # name alone, then put the leftover shares on the last FLOAT so the pool
    # still sums to remaining_shares.
    assigned = 0
    last_index = len(float_allocations) - 1
    for index, allocation in enumerate(float_allocations):
        if index == last_index:
            allocation.shares = remaining_shares - assigned
        else:
            allocation.shares = int(
                Decimal(
                    allocation.position_value / float_value * remaining_shares
                ).quantize(Decimal("1"))
            )
            assigned += allocation.shares
        allocation.save(update_fields=["shares", "updated_at"])
