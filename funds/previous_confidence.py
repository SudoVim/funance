"""
Prior portfolio version rolled-up confidence for API serializers.

Purpose: let the fund version UI show how fund- and position-level conviction
changed since the last portfolio rebalance (the prior ``PortfolioVersion`` in
the ``parent`` chain).

Assumptions:

- "Previous" is ``fund_version.portfolio_version.parent``, not
  ``FundVersion.parent`` alone (they align after ``create_new_versions``).
- The matching prior fund row is the ``FundVersion`` for the same ``fund`` on
  that parent portfolio version; when absent, fund-level previous is ``null``.
- Position previous is that row's allocation for the same ticker symbol; a
  ticker newly added in the current version yields ``null``.
- Values use the same rolled-up decimals as ``confidence_percentage`` and
  ``position_confidence_percentage`` (not raw weekly/monthly/quarterly ints).
- Parent rows are loaded in one queryset per HTTP request with allocation
  prefetches needed to compute those percentages.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.db.models import prefetch_related_objects

from funds.models import FundVersion, FundVersionAllocation


class PreviousConfidenceIndex:
    """
    Lookup prior-snapshot confidence without per-row queries.
    """

    def __init__(
        self,
        fund_version_by_fund_and_portfolio: dict[tuple[object, object], FundVersion],
    ) -> None:
        self._fund_version_by_fund_and_portfolio = fund_version_by_fund_and_portfolio
        self._position_by_parent_version_and_ticker: dict[
            tuple[object, object], FundVersionAllocation
        ] = {}
        for fund_version in fund_version_by_fund_and_portfolio.values():
            for allocation in fund_version.allocations.all():
                self._position_by_parent_version_and_ticker[
                    (fund_version.pk, allocation.ticker.pk)
                ] = allocation

    def previous_fund_confidence(self, fund_version: FundVersion) -> Decimal | None:
        portfolio_version = fund_version.portfolio_version
        parent_portfolio_version = (
            None if portfolio_version is None else portfolio_version.parent
        )
        if parent_portfolio_version is None:
            return None
        parent_row = self._fund_version_by_fund_and_portfolio.get(
            (fund_version.fund.pk, parent_portfolio_version.pk)
        )
        if parent_row is None:
            return None
        return parent_row.confidence_percentage

    def previous_position_confidence(
        self, allocation: FundVersionAllocation
    ) -> Decimal | None:
        portfolio_version = allocation.version.portfolio_version
        parent_portfolio_version = (
            None if portfolio_version is None else portfolio_version.parent
        )
        if parent_portfolio_version is None:
            return None
        parent_fund_version = self._fund_version_by_fund_and_portfolio.get(
            (allocation.version.fund.pk, parent_portfolio_version.pk)
        )
        if parent_fund_version is None:
            return None
        parent_allocation = self._position_by_parent_version_and_ticker.get(
            (parent_fund_version.pk, allocation.ticker.pk)
        )
        if parent_allocation is None:
            return None
        return parent_allocation.position_confidence_percentage


_EMPTY = PreviousConfidenceIndex({})


def _parent_portfolio_version_ids(
    fund_versions: Iterable[FundVersion],
) -> set[object]:
    parent_ids: set[object] = set()
    for fund_version in fund_versions:
        portfolio_version = fund_version.portfolio_version
        if portfolio_version is None or portfolio_version.parent is None:
            continue
        parent_ids.add(portfolio_version.parent.pk)
    return parent_ids


def _portfolio_ids_for_fund_versions(
    fund_versions: Iterable[FundVersion],
) -> set[object]:
    portfolio_ids: set[object] = set()
    for fund_version in fund_versions:
        portfolio = fund_version.fund.portfolio
        if portfolio is not None:
            portfolio_ids.add(portfolio.pk)
    return portfolio_ids


def previous_confidence_index_for_fund_versions(
    fund_versions: Iterable[FundVersion],
    *,
    owner: AbstractBaseUser | AnonymousUser | None = None,
) -> PreviousConfidenceIndex:
    fund_versions = list(fund_versions)
    parent_ids = _parent_portfolio_version_ids(fund_versions)
    if not parent_ids:
        return _EMPTY

    prefetch_related_objects(
        fund_versions,
        "portfolio_version",
        "portfolio_version__parent",
        "fund",
        "fund__portfolio",
    )

    parent_queryset = FundVersion.objects.filter(
        portfolio_version__pk__in=parent_ids,
    )
    if owner is not None:
        parent_queryset = parent_queryset.filter(fund__owner=owner)
    portfolio_ids = _portfolio_ids_for_fund_versions(fund_versions)
    if portfolio_ids:
        parent_queryset = parent_queryset.filter(fund__portfolio_id__in=portfolio_ids)

    parent_fund_versions = list(
        parent_queryset.select_related("fund", "portfolio_version").prefetch_related(
            *FundVersion.Prefetch.PositionPercentage
        )
    )

    by_fund_and_portfolio: dict[tuple[object, object], FundVersion] = {}
    for parent_fund_version in parent_fund_versions:
        portfolio_version = parent_fund_version.portfolio_version
        if portfolio_version is None:
            continue
        by_fund_and_portfolio[(parent_fund_version.fund.pk, portfolio_version.pk)] = (
            parent_fund_version
        )
    return PreviousConfidenceIndex(by_fund_and_portfolio)


def previous_confidence_index_for_allocations(
    allocations: Iterable[FundVersionAllocation],
    *,
    owner: AbstractBaseUser | AnonymousUser | None = None,
) -> PreviousConfidenceIndex:
    fund_versions = [allocation.version for allocation in allocations]
    return previous_confidence_index_for_fund_versions(fund_versions, owner=owner)


def previous_confidence_serializer_context(
    fund_versions: Iterable[FundVersion] | None = None,
    allocations: Iterable[FundVersionAllocation] | None = None,
    *,
    owner: AbstractBaseUser | AnonymousUser | None = None,
) -> dict[str, object]:
    if fund_versions is not None:
        index = previous_confidence_index_for_fund_versions(fund_versions, owner=owner)
    elif allocations is not None:
        index = previous_confidence_index_for_allocations(allocations, owner=owner)
    else:
        index = _EMPTY
    return {"previous_confidence_index": index}
