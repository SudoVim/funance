import datetime
import uuid
from collections.abc import Sequence
from decimal import Decimal
from functools import cached_property
from typing import TYPE_CHECKING

from django.db import models
from django.db.models import QuerySet
from typing_extensions import override

from funds.confidence import Confidence, ConfidenceList
from funds.portfolio.models import *
from funds.prefetch import (
    FuncVersionAllocationPrefetch,
    FundPrefetch,
    FundVersionPrefetch,
)

if TYPE_CHECKING:
    from accounts.models import Account
    from holdings.models import HoldingAccountPosition, HoldingAccountSale
    from tickers.models import Ticker


class Fund(models.Model):
    """
    The Fund model represents a single fund
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    owner = models.ForeignKey["Account"](
        "accounts.Account", on_delete=models.CASCADE, related_name="funds"
    )

    portfolio = models.ForeignKey["Portfolio"](
        "Portfolio",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="funds",
    )

    active_version = models.OneToOneField(
        "FundVersion",
        on_delete=models.SET_NULL,
        related_name="+",
        blank=True,
        null=True,
    )

    versions: QuerySet["FundVersion"]  # pyright: ignore[reportUninitializedInstanceVariable]

    #: Name of the fund
    name = models.CharField(max_length=64)

    Prefetch = FundPrefetch

    @property
    def position_value(self) -> Decimal:
        if self.active_version is None:
            return Decimal("0")
        return self.active_version.position_value

    @property
    def cost_basis(self) -> Decimal:
        if self.active_version is None:
            return Decimal("0")
        return self.active_version.cost_basis

    @property
    def position_percentage(self) -> Decimal:
        if self.active_version is None:
            return Decimal("0")
        return self.active_version.position_percentage

    @property
    def portfolio_shares(self) -> int:
        if self.active_version is None:
            return 0
        return self.active_version.portfolio_shares

    @property
    def shares(self) -> int:
        if self.active_version is None:
            return 0
        return self.active_version.shares

    @property
    def remaining_shares(self) -> int:
        if self.active_version is None:
            return 0
        return self.active_version.remaining_shares

    @property
    def portfolio_percentage(self) -> Decimal:
        if self.active_version is None:
            return Decimal("0")
        return self.active_version.portfolio_percentage

    @property
    def budget(self) -> Decimal:
        if self.active_version is None:
            return Decimal("0")
        return self.active_version.budget

    @property
    def budget_delta(self) -> Decimal:
        return self.budget - self.position_value

    @property
    def suggested_portfolio_change(self) -> int:
        if self.active_version is None:
            return 0
        return self.active_version.suggested_portfolio_change

    @property
    def suggested_portfolio_shares(self) -> int:
        if self.active_version is None:
            return 0
        return self.active_version.suggested_portfolio_shares

    @property
    def suggested_portfolio_change_percent(self) -> int:
        if self.active_version is None:
            return 0
        return self.active_version.suggested_portfolio_change_percent

    @property
    def suggested_portfolio_change_value(self) -> int:
        if self.active_version is None:
            return 0
        return self.active_version.suggested_portfolio_change_value

    @override
    def __str__(self) -> str:
        return self.name


class FundVersion(models.Model):
    """
    The FundVersion model represents a version of a single fund
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    fund = models.ForeignKey["Fund"](
        "Fund", on_delete=models.CASCADE, related_name="versions"
    )

    parent = models.ForeignKey["FundVersion"](
        "FundVersion",
        on_delete=models.CASCADE,
        related_name="children",
        blank=True,
        null=True,
    )

    portfolio_version = models.ForeignKey(
        "PortfolioVersion",
        on_delete=models.SET_NULL,
        related_name="fund_versions",
        blank=True,
        null=True,
    )

    active = models.BooleanField(default=False)

    portfolio_shares = models.PositiveIntegerField(default=1000)

    portfolio_modifier = models.IntegerField(default=100)

    #: Total number of shares available to allocate
    shares = models.PositiveIntegerField(default=1000)

    confidence_shift_percentage = models.PositiveIntegerField(default=20)

    template_shift_percentage = models.PositiveIntegerField(default=20)

    start_value = models.DecimalField(
        max_digits=32,
        decimal_places=8,
        blank=True,
        null=True,
    )

    end_value = models.DecimalField(
        max_digits=32,
        decimal_places=8,
        blank=True,
        null=True,
    )

    class VersionAction(models.TextChoices):
        FLOAT = "FLOAT"
        HOLD = "HOLD"
        ADD = "ADD"
        HOLD_AND_ADD = "HOLD_AND_ADD"
        REMOVE = "REMOVE"
        HOLD_AND_REMOVE = "HOLD_AND_REMOVE"

    #: Preselected portfolio-share action. None until one is chosen.
    version_action = models.CharField(
        max_length=32,
        choices=VersionAction.choices,
        blank=True,
        null=True,
        default=VersionAction.HOLD,
    )

    #: Portfolio shares to add or remove when the action is applied.
    modify_shares = models.PositiveIntegerField(default=0)

    allocations: QuerySet["FundVersionAllocation"]  # pyright: ignore[reportUninitializedInstanceVariable]
    children: QuerySet["FundVersion"]  # pyright: ignore[reportUninitializedInstanceVariable]

    Prefetch = FundVersionPrefetch

    class Meta:
        indexes = [
            models.Index(fields=["active"]),
        ]

    @property
    def portfolio_percentage(self) -> Decimal:
        if self.portfolio_version is None:
            return Decimal("0")
        if self.portfolio_version.current_shares == 0:
            return Decimal("0")
        return Decimal(self.portfolio_shares) / self.portfolio_version.current_shares

    @property
    def budget(self) -> Decimal:
        if self.portfolio_version is None:
            return Decimal("0")
        return self.portfolio_percentage * self.portfolio_version.start_budget

    @property
    def budget_delta(self) -> Decimal:
        return self.budget - self.position_value

    @property
    def budget_delta_percent(self) -> Decimal:
        return self.budget_delta / self.position_value

    @property
    def share_value(self) -> Decimal:
        if self.shares == 0:
            return Decimal("0")
        return self.budget / self.shares

    @property
    def remaining_shares(self) -> int:
        return self.shares - sum(
            allocation.shares for allocation in self.allocations.all()
        )

    @cached_property
    def ticker_set(self) -> set[str]:
        def iterate_tickers():
            for allocation in self.allocations.all():
                yield allocation.ticker.symbol

        return set(iterate_tickers())

    @cached_property
    def position_value(self) -> Decimal:
        def iterate_positions():
            if self.fund.portfolio is None:
                return
            for holding_account in self.fund.portfolio.holding_accounts.all():
                for (
                    ticker_symbol,
                    position,
                ) in holding_account.positions_by_ticker.items():
                    if ticker_symbol not in self.ticker_set:
                        continue
                    if position.value is None:
                        continue
                    yield position.value

        return Decimal(sum(iterate_positions()))

    @cached_property
    def cost_basis(self) -> Decimal:
        def iterate_cost():
            if self.fund.portfolio is None:
                return
            for holding_account in self.fund.portfolio.holding_accounts.all():
                for (
                    ticker_symbol,
                    position,
                ) in holding_account.positions_by_ticker.items():
                    if ticker_symbol not in self.ticker_set:
                        continue
                    if position.cost_basis is None:
                        continue
                    yield position.cost_basis

        return Decimal(sum(iterate_cost()))

    @property
    def position_percentage(self) -> Decimal:
        if self.fund.portfolio is None:
            return Decimal("0")
        portfolio_value = self.fund.portfolio.total_value
        if portfolio_value == 0:
            return Decimal("0")
        return self.position_value / portfolio_value

    @cached_property
    def confidence(self) -> ConfidenceList:
        def iterate_confidence():
            for allocation in self.allocations.all():
                for confidence in allocation.confidence:
                    yield confidence

        return ConfidenceList(iterate_confidence())

    @cached_property
    def confidence_shares(self) -> Decimal:
        return self.confidence.confidence_shares

    @cached_property
    def confidence_percentage(self) -> Decimal:
        return self.confidence.confidence

    @cached_property
    def unmodified_suggested_shares(self) -> int:
        return sum(a.unmodified_suggested_shares for a in self.allocations.all())

    @property
    def portfolio_confidence_percentage(self) -> Decimal:
        if (
            self.portfolio_version is None
            or self.portfolio_version.total_confidence == 0
        ):
            return Decimal("0")
        return self.confidence_percentage / self.portfolio_version.total_confidence

    @property
    def unmodified_portfolio_confidence_change(self) -> int:
        if self.portfolio_version is None:
            return 0
        total_shares = int(
            self.portfolio_confidence_percentage * self.portfolio_version.current_shares
        )
        return int(
            (total_shares - self.portfolio_shares)
            * (
                Decimal(self.portfolio_version.current_confidence_shift_percentage)
                / 100
            )
        )

    @property
    def unmodified_portfolio_shares(self) -> int:
        confidence_change = self.unmodified_portfolio_confidence_change
        return max(confidence_change, -self.portfolio_shares) + self.portfolio_shares

    @property
    def suggested_portfolio_change(self) -> int:
        if (
            self.portfolio_version is None
            or self.portfolio_version.unmodified_portfolio_shares == 0
        ):
            return 0
        portfolio_change = (
            int(
                Decimal(self.unmodified_portfolio_shares)
                / self.portfolio_version.unmodified_portfolio_shares
                * self.portfolio_version.current_shares
            )
            - self.portfolio_shares
        )
        return int(Decimal(portfolio_change) * self.portfolio_modifier / 100)

    @property
    def suggested_portfolio_shares(self) -> int:
        return self.suggested_portfolio_change + self.portfolio_shares

    @property
    def suggested_portfolio_change_percent(self) -> Decimal:
        return (
            Decimal(self.suggested_portfolio_shares - self.portfolio_shares)
            / self.portfolio_shares
        )

    @property
    def suggested_portfolio_change_value(self) -> Decimal:
        return self.suggested_portfolio_change_percent * self.position_value

    @property
    def change(self) -> Decimal | None:
        if self.start_value is None or self.end_value is None:
            return None
        return self.end_value - self.start_value

    def change_percent(self) -> Decimal | None:
        if self.start_value is None or self.change is None:
            return None
        return self.change / self.start_value

    @override
    def __str__(self) -> str:
        return " - ".join(
            [
                self.fund.name,
                self.created_at.strftime("%c"),
            ]
        )


class FundVersionAllocation(models.Model):
    """
    The FundVersionAllocation model represents an allocation in a version of a
    fund
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    version = models.ForeignKey["FundVersion"](
        "FundVersion",
        on_delete=models.CASCADE,
        related_name="allocations",
    )
    ticker = models.ForeignKey["Ticker"](
        "tickers.Ticker",
        on_delete=models.CASCADE,
        related_name="fund_allocations",
    )

    weekly_confidence = models.PositiveIntegerField(default=0)
    monthly_confidence = models.PositiveIntegerField(default=0)
    quarterly_confidence = models.PositiveIntegerField(default=0)

    modifier = models.IntegerField(default=100, editable=False)

    #: Total number of shares allocated to this ticker
    shares = models.PositiveIntegerField(default=0)

    #: Template target allocation units (updated by template target sync only)
    target_shares = models.PositiveIntegerField(default=0)

    start_value = models.DecimalField(
        max_digits=32,
        decimal_places=8,
        blank=True,
        null=True,
    )

    end_value = models.DecimalField(
        max_digits=32,
        decimal_places=8,
        blank=True,
        null=True,
    )

    class VersionAction(models.TextChoices):
        FLOAT = "FLOAT"
        HOLD = "HOLD"
        SELL_REALLOCATE_SHARES = "SELL_REALLOCATE_SHARES"
        SELL_REMOVE_SHARES = "SELL_REMOVE_SHARES"
        BUY = "BUY"

    version_action = models.CharField(
        max_length=32,
        choices=VersionAction.choices,
        default=VersionAction.FLOAT,
    )

    modify_shares = models.PositiveIntegerField(default=0)

    Prefetch = FuncVersionAllocationPrefetch

    class Meta:
        unique_together = (
            "version",
            "ticker",
        )

    @cached_property
    def positions(self) -> "Sequence[HoldingAccountPosition]":
        def iterate_positions():
            if self.version.fund.portfolio is None:
                return
            for holding_account in self.version.fund.portfolio.holding_accounts.all():
                position = holding_account.positions_by_ticker.get(self.ticker.symbol)
                if position is None:
                    continue
                yield position

        return list(iterate_positions())

    @cached_property
    def position_shares(self) -> int:
        def iterate_positions():
            for position in self.positions:
                if position.quantity is None:
                    continue
                yield position.quantity

        return int(sum(iterate_positions()))

    @cached_property
    def position_value(self) -> Decimal:
        def iterate_positions():
            for position in self.positions:
                if position.value is None:
                    continue
                yield position.value

        return Decimal(sum(iterate_positions()))

    @cached_property
    def cost_basis(self) -> Decimal:
        def iterate_cost():
            for position in self.positions:
                if position.cost_basis is None:
                    continue
                yield position.cost_basis

        return Decimal(sum(iterate_cost()))

    @property
    def position_percentage(self) -> Decimal:
        return self.position_value / self.version.position_value

    @property
    def budget_percentage(self) -> Decimal:
        if self.version.shares == 0:
            return Decimal("0")
        return Decimal(self.shares) / self.version.shares

    @property
    def budget(self) -> Decimal:
        return self.version.budget * self.budget_percentage

    @property
    def budget_delta(self) -> Decimal:
        return self.budget - self.position_value

    @property
    def budget_delta_shares(self) -> Decimal:
        if self.ticker.current_price == 0:
            return Decimal("0")
        return (self.budget_delta / self.ticker.current_price).quantize(Decimal("0.01"))

    @cached_property
    def confidence(self) -> ConfidenceList:
        return ConfidenceList(
            [
                Confidence.weekly(self.weekly_confidence, self.position_percentage),
                Confidence.monthly(self.monthly_confidence, self.position_percentage),
                Confidence.quarterly(
                    self.quarterly_confidence, self.position_percentage
                ),
            ],
        )

    @cached_property
    def confidence_shares(self) -> Decimal:
        return self.confidence.confidence_shares

    @property
    def position_confidence_percentage(self) -> Decimal:
        if self.confidence.max_confidence_shares == 0:
            return Decimal("0")
        return self.confidence_shares / self.confidence.max_confidence_shares

    @property
    def confidence_percentage(self) -> Decimal:
        if self.version.confidence_shares == 0:
            return Decimal("0")
        return self.confidence_shares / self.version.confidence_shares

    @property
    def unmodified_suggested_shares(self) -> int:
        """
        The new amount of shares recommended based on the confidence
        percentage, the shift percentage of the version, and the modifier.
        """
        total_shares = int(self.confidence_percentage * self.version.shares)
        confidence_change = (total_shares - self.shares) * (
            Decimal(self.version.confidence_shift_percentage) / 100
        )
        return (
            max(
                int(Decimal(self.modifier) / 100 * confidence_change),
                -self.shares,
            )
            + self.shares
        )

    @property
    def suggested_shares(self) -> int:
        return int(
            self.unmodified_suggested_shares
            / self.version.unmodified_suggested_shares
            * self.version.shares
        )

    @property
    def suggested_change_percent(self) -> Decimal:
        if self.shares == 0:
            return Decimal("0")
        return Decimal(self.suggested_shares - self.shares) / self.shares

    @property
    def suggested_change(self) -> Decimal:
        return self.suggested_change_percent * self.budget

    @cached_property
    def latest_sale(self) -> "HoldingAccountSale | None":
        latest_sale = None
        for position in self.positions:
            position_latest_sale = position.sales.order_by("-sale_date").first()
            if position_latest_sale is None:
                continue

            if (
                latest_sale is None
                or position_latest_sale.sale_date > latest_sale.sale_date
            ):
                latest_sale = position_latest_sale
                continue

        return latest_sale

    @property
    def latest_sale_date(self) -> datetime.date | None:
        if self.latest_sale is None:
            return None
        return self.latest_sale.sale_date


class FundHoldingsSnapshot(models.Model):
    """
    Point-in-time external fund or ETF holdings for template sources.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    owner = models.ForeignKey["Account"](
        "accounts.Account",
        on_delete=models.CASCADE,
        related_name="fund_holdings_snapshots",
    )
    name = models.CharField(max_length=128)
    as_of_date = models.DateField()

    holdings: QuerySet["FundHoldingsSnapshotHolding"]  # pyright: ignore[reportUninitializedInstanceVariable]

    @override
    def __str__(self) -> str:
        return f"{self.name} ({self.as_of_date})"


class FundHoldingsSnapshotHolding(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    snapshot = models.ForeignKey["FundHoldingsSnapshot"](
        "FundHoldingsSnapshot",
        on_delete=models.CASCADE,
        related_name="holdings",
    )
    ticker = models.ForeignKey["Ticker"](
        "tickers.Ticker",
        on_delete=models.CASCADE,
        related_name="holdings_snapshot_rows",
    )
    weight = models.DecimalField(max_digits=12, decimal_places=8)

    class Meta:
        unique_together = ("snapshot", "ticker")

    @override
    def __str__(self) -> str:
        return f"{self.ticker.symbol} {self.weight}"


class FundTemplate(models.Model):
    """
    Derives target allocation weights for a fund from an internal fund or
    external holdings snapshot, with optional filters and DCA glide settings.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    owner = models.ForeignKey["Account"](
        "accounts.Account",
        on_delete=models.CASCADE,
        related_name="fund_templates",
    )
    name = models.CharField(max_length=128)

    derived_fund: models.OneToOneField["Fund"] = models.OneToOneField(
        "Fund",
        on_delete=models.CASCADE,
        related_name="template",
    )

    class SourceType(models.TextChoices):
        INTERNAL_FUND = "internal_fund"
        EXTERNAL_SNAPSHOT = "external_snapshot"

    source_type = models.CharField(max_length=32, choices=SourceType.choices)

    source_fund = models.ForeignKey(
        "Fund",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="templates_as_source",
    )
    holdings_snapshot = models.ForeignKey(
        "FundHoldingsSnapshot",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="templates",
    )

    class WeightBasis(models.TextChoices):
        ALLOCATION = "allocation"
        BROKERAGE = "brokerage"

    weight_basis = models.CharField(
        max_length=32,
        choices=WeightBasis.choices,
        default=WeightBasis.ALLOCATION,
    )

    class RenormalizeMode(models.TextChoices):
        PROPORTIONAL_100 = "proportional_100"
        CASH_SLEEVE = "cash_sleeve"

    renormalize_mode = models.CharField(
        max_length=32,
        choices=RenormalizeMode.choices,
        default=RenormalizeMode.PROPORTIONAL_100,
    )

    #: Percent of the fund share pool invested in template tickers when cash_sleeve.
    target_invested_percent = models.PositiveIntegerField(default=100)

    filter_rules: models.JSONField[dict[str, object]] = models.JSONField(
        default=dict, blank=True
    )

    template_shift_percentage = models.PositiveIntegerField(default=20)

    last_targets_synced_at = models.DateTimeField(blank=True, null=True)

    auto_sync_targets = models.BooleanField(default=False)

    @override
    def __str__(self) -> str:
        return self.name


class ShoppingListCheck(models.Model):
    """
    Saved checklist state for one ticker and side on a portfolio version.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    portfolio_version = models.ForeignKey["PortfolioVersion"](
        "PortfolioVersion",
        on_delete=models.CASCADE,
        related_name="shopping_list_checks",
    )
    ticker = models.ForeignKey["Ticker"](
        "tickers.Ticker",
        on_delete=models.CASCADE,
        related_name="shopping_list_checks",
    )

    class Side(models.TextChoices):
        SELL = "SELL"
        BUY = "BUY"

    side = models.CharField(max_length=4, choices=Side.choices)
    checked = models.BooleanField(default=False)
    checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = (
            "portfolio_version",
            "ticker",
            "side",
        )

    @override
    def __str__(self) -> str:
        return f"{self.ticker.symbol} {self.side}"
