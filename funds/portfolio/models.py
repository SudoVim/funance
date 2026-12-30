import datetime
import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, cast

from django.db import models
from django.db.models import QuerySet
from django.utils.functional import cached_property
from typing_extensions import override

from django_helpers.prefetch import prefetch
from funds.prefetch import FundPrefetch
from holdings.models import HoldingAccount

if TYPE_CHECKING:
    from accounts.models import Account
    from funds.models import Fund, FundVersion
    from funds.portfolio.performance import Performance


class Portfolio(models.Model):
    """
    The Portfolio model represents multiple funds in a portfolio
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    owner = models.ForeignKey["Account"](
        "accounts.Account", on_delete=models.CASCADE, related_name="portfolio"
    )

    name = models.CharField(max_length=64)

    shares = models.PositiveIntegerField(default=10000)

    confidence_shift_percentage = models.PositiveIntegerField(default=20)

    cash_modifier = models.IntegerField(default=100)

    active_version = models.OneToOneField["PortfolioVersion"](
        "PortfolioVersion",
        on_delete=models.SET_NULL,
        related_name="+",
        blank=True,
        null=True,
    )

    funds: QuerySet["Fund"]  # pyright: ignore[reportUninitializedInstanceVariable]
    holding_accounts: QuerySet[HoldingAccount]  # pyright: ignore[reportUninitializedInstanceVariable]
    versions: QuerySet["PortfolioVersion"]  # pyright: ignore[reportUninitializedInstanceVariable]
    weeks: QuerySet["PortfolioWeek"]  # pyright: ignore[reportUninitializedInstanceVariable]
    months: QuerySet["PortfolioMonth"]  # pyright: ignore[reportUninitializedInstanceVariable]
    quarters: QuerySet["PortfolioQuarter"]  # pyright: ignore[reportUninitializedInstanceVariable]

    class Prefetch:
        AvailableCash = prefetch(
            "holding_accounts", HoldingAccount.Prefetch.AvailableCash
        )
        PositionValue = prefetch("funds", FundPrefetch.PositionValue)
        PositionPercentage = prefetch("funds", FundPrefetch.PositionPercentage)

    @cached_property
    def position_shares(self) -> int:
        return sum(f.portfolio_shares for f in self.funds.all())

    @property
    def cash_shares(self) -> int:
        return self.shares - self.position_shares

    @property
    def unmodified_suggested_cash_shares(self) -> int:
        total_shares = int(self.cash_confidence_percentage * self.shares)
        confidence_change = int(
            (total_shares - self.cash_shares)
            * (Decimal(self.confidence_shift_percentage) / 100)
        )
        return max(confidence_change, -self.cash_shares) + self.cash_shares

    @cached_property
    def unmodified_portfolio_shares(self) -> int:
        def iterate_shares():
            yield self.unmodified_suggested_cash_shares
            for fund in self.funds.all():
                if fund.active_version is None:
                    continue
                yield fund.active_version.unmodified_portfolio_shares

        return sum(iterate_shares())

    @cached_property
    def suggested_cash_shares(self) -> int:
        def iterate_shares():
            for fund in self.funds.all():
                if fund.active_version is None:
                    continue
                yield fund.active_version.suggested_portfolio_shares

        other_portfolio_shares = sum(iterate_shares())
        return self.shares - other_portfolio_shares

    @property
    def suggested_cash_change_shares(self) -> int:
        return self.suggested_cash_shares - self.cash_shares

    @property
    def suggested_cash_change_percentage(self) -> Decimal:
        return Decimal(self.suggested_cash_change_shares) / self.shares

    @property
    def suggested_cash_change_amount(self) -> Decimal:
        return self.suggested_cash_change_percentage * self.total_value

    @property
    def budget(self) -> Decimal:
        if not self.active_version:
            return Decimal("0")
        return self.active_version.start_budget

    @cached_property
    def cash_budget_delta(self) -> Decimal:
        def iterate_budget_delta():
            for fund in self.funds.all():
                if fund.active_version is None:
                    continue
                yield fund.active_version.budget_delta

        return -1 * Decimal(sum(iterate_budget_delta()))

    @property
    def total_value(self) -> Decimal:
        return self.available_cash + self.position_value

    @cached_property
    def available_cash(self) -> Decimal:
        def iterate_cash():
            for holding_account in self.holding_accounts.all():
                yield holding_account.available_cash

        return Decimal(sum(iterate_cash()))

    @property
    def cash_percent(self) -> Decimal:
        if self.total_value == 0:
            return Decimal("0")
        return self.available_cash / self.total_value

    @cached_property
    def position_value(self) -> Decimal:
        def iterate_position_value():
            for fund in self.funds.all():
                yield fund.position_value

        return Decimal(sum(iterate_position_value()))

    @cached_property
    def cost_basis(self) -> Decimal:
        def iterate_cost():
            for fund in self.funds.all():
                yield fund.cost_basis

        return Decimal(sum(iterate_cost()))

    @cached_property
    def all_confidence(self) -> list[Decimal]:
        def iterate_confidence():
            for fund in self.funds.all():
                if fund.active_version is None:
                    continue
                yield fund.active_version.confidence_percentage

        return list(iterate_confidence())

    @cached_property
    def total_confidence(self) -> Decimal:
        return Decimal(
            sum(self.all_confidence),
        )

    @cached_property
    def portfolio_confidence_percentage(self) -> Decimal:
        return self.total_confidence / len(self.all_confidence)

    @property
    def cash_confidence_percentage(self) -> Decimal:
        return Decimal("1") - self.portfolio_confidence_percentage

    @override
    def __str__(self) -> str:
        return self.name


class PortfolioVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    portfolio = models.ForeignKey["Portfolio"](
        "Portfolio",
        on_delete=models.CASCADE,
        related_name="versions",
        editable=False,
    )

    parent = models.ForeignKey["PortfolioVersion"](
        "PortfolioVersion",
        on_delete=models.CASCADE,
        related_name="children",
        blank=True,
        null=True,
        editable=False,
    )

    active = models.BooleanField(default=False, editable=False)

    started_at = models.DateTimeField(blank=True, null=True, editable=False)
    ended_at = models.DateTimeField(blank=True, null=True, editable=False)

    shares = models.PositiveIntegerField(default=10000, blank=True, null=True)

    confidence_shift_percentage = models.PositiveIntegerField(
        default=20, blank=True, null=True
    )

    start_cash = models.DecimalField(
        max_digits=32,
        decimal_places=8,
        blank=True,
        null=True,
        editable=False,
    )

    start_value = models.DecimalField(
        max_digits=32,
        decimal_places=8,
        blank=True,
        null=True,
        editable=False,
    )

    @property
    def current_shares(self) -> int:
        if self.shares is None:
            return self.portfolio.shares
        return self.shares

    @cached_property
    def current_cash(self) -> Decimal:
        """
        The current cash value of this portfolio.
        """
        if self.end_cash is not None:
            return self.end_cash
        return self.portfolio.available_cash

    @cached_property
    def current_value(self) -> Decimal:
        """
        The current position value of this portfolio.
        """
        if self.end_value is not None:
            return self.end_value

        def iterate_value_totals():
            for fund_version in self.fund_versions.all():
                yield fund_version.position_value

        return Decimal(sum(iterate_value_totals()))

    end_cash = models.DecimalField(
        max_digits=32,
        decimal_places=8,
        blank=True,
        null=True,
        editable=False,
    )

    end_value = models.DecimalField(
        max_digits=32,
        decimal_places=8,
        blank=True,
        null=True,
        editable=False,
    )

    version_summary = models.TextField(
        blank=True,
        default="",
        editable=False,
    )

    committed_at = models.DateTimeField(blank=True, null=True)

    fund_versions: QuerySet["FundVersion"]  # pyright: ignore[reportUninitializedInstanceVariable]

    class Meta:
        ordering = ("-created_at",)

    @property
    def start_budget(self) -> Decimal:
        return (self.start_cash or Decimal("0")) + (self.start_value or Decimal("0"))

    @property
    def current_budget(self) -> Decimal:
        return (self.current_cash or Decimal("0")) + (
            self.current_value or Decimal("0")
        )

    @property
    def end_budget(self) -> Decimal | None:
        if self.end_cash is None or self.end_value is None:
            return None
        return self.end_cash + self.end_value

    @property
    def change(self) -> Decimal | None:
        if self.end_value is None or self.start_value is None:
            return None
        return self.end_value - self.start_value

    @property
    def change_percent(self) -> Decimal | None:
        if self.change is None or self.start_value is None:
            return None
        return self.change / self.start_value

    @cached_property
    def sale_revenue(self) -> Decimal:
        from funds.portfolio.version_figures import sale_revenue

        return sale_revenue(self)

    @cached_property
    def dividend_revenue(self) -> Decimal:
        from funds.portfolio.version_figures import dividend_revenue

        return dividend_revenue(self)

    @cached_property
    def start_cost_basis(self) -> Decimal | None:
        from funds.portfolio.version_figures import start_cost_basis

        return start_cost_basis(self)

    @cached_property
    def current_cost_basis(self) -> Decimal:
        from funds.portfolio.version_figures import current_cost_basis

        return current_cost_basis(self)

    @cached_property
    def cost_basis_change(self) -> Decimal | None:
        from funds.portfolio.version_figures import cost_basis_change

        return cost_basis_change(self)

    @cached_property
    def value_change_ex_basis(self) -> Decimal | None:
        from funds.portfolio.version_figures import value_change_ex_basis

        return value_change_ex_basis(self)

    @cached_property
    def all_confidence(self) -> list[Decimal]:
        def iterate_confidence():
            for fund_version in self.fund_versions.all():
                yield fund_version.confidence_percentage

        return list(iterate_confidence())

    @cached_property
    def total_confidence(self) -> Decimal:
        return Decimal(
            sum(self.all_confidence),
        )

    @cached_property
    def portfolio_confidence_percentage(self) -> Decimal:
        return self.total_confidence / len(self.all_confidence)

    @property
    def cash_confidence_percentage(self) -> Decimal:
        return Decimal("1") - self.portfolio_confidence_percentage

    @property
    def cash_shares(self) -> int:
        return self.current_shares - self.position_shares

    @property
    def cash_budget(self) -> Decimal:
        return Decimal(self.cash_shares / self.current_shares) * self.start_budget

    @property
    def position_budget(self) -> Decimal:
        return Decimal(1 - self.cash_shares / self.current_shares) * self.start_budget

    @cached_property
    def suggested_portfolio_shares(self) -> int:
        def iterate_shares():
            for fund_version in self.fund_versions.all():
                yield fund_version.suggested_portfolio_shares

        return sum(iterate_shares())

    @property
    def suggested_portfolio_change_shares(self) -> int:
        return self.suggested_portfolio_shares - self.position_shares

    @property
    def suggested_portfolio_change_percentage(self) -> Decimal:
        return Decimal(self.suggested_portfolio_change_shares) / self.position_shares

    @property
    def suggested_portfolio_change_value(self) -> Decimal:
        return self.suggested_portfolio_change_percentage * self.start_budget

    @property
    def suggested_cash_shares(self) -> int:
        return self.current_shares - self.suggested_portfolio_shares

    @property
    def suggested_cash_change_shares(self) -> int:
        return self.suggested_cash_shares - self.cash_shares

    @property
    def suggested_cash_change_percentage(self) -> Decimal:
        return Decimal(self.suggested_cash_change_shares) / self.cash_shares

    @property
    def suggested_cash_change_amount(self) -> Decimal:
        return self.suggested_cash_change_percentage * self.start_budget

    @cached_property
    def position_shares(self) -> int:
        return sum(v.portfolio_shares for v in self.fund_versions.all())

    @property
    def current_confidence_shift_percentage(self) -> int:
        if self.confidence_shift_percentage is not None:
            return self.confidence_shift_percentage
        return self.portfolio.confidence_shift_percentage

    @property
    def unmodified_suggested_cash_shares(self) -> int:
        shares = cast(int, self.shares)
        total_shares = int(self.cash_confidence_percentage * shares)
        confidence_change = int(
            (total_shares - self.cash_shares)
            * (Decimal(self.current_confidence_shift_percentage) / 100)
        )
        return max(confidence_change, -self.cash_shares) + self.cash_shares

    @cached_property
    def unmodified_portfolio_shares(self) -> int:
        def iterate_shares():
            yield self.unmodified_suggested_cash_shares
            for fund_version in self.fund_versions.all():
                yield fund_version.unmodified_portfolio_shares

        return sum(iterate_shares())

    @cached_property
    def cash_budget_delta(self) -> Decimal:
        def iterate_budget_delta():
            for fund_version in self.fund_versions.all():
                yield fund_version.budget_delta

        return -1 * Decimal(sum(iterate_budget_delta()))


class PortfolioPerformancePeriod(models.Model):
    """
    Shared columns and period helpers for portfolio performance rows.

    Concrete subclasses set ``portfolio`` (with their related name) and
    ``period_end``.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    date = models.DateField()

    sale_profit = models.DecimalField(
        max_digits=32, decimal_places=8, blank=True, null=True
    )
    sale_interest = models.DecimalField(
        max_digits=32, decimal_places=8, blank=True, null=True
    )
    generation_profit = models.DecimalField(
        max_digits=32, decimal_places=8, blank=True, null=True
    )
    net_cost_basis = models.DecimalField(
        max_digits=32, decimal_places=8, blank=True, null=True
    )

    class Meta:
        abstract = True
        ordering = ("-date",)

    @property
    def period_end(self) -> datetime.date:
        raise NotImplementedError

    @cached_property
    def performance(self) -> "Performance":
        from funds.portfolio.performance import Performance, PerformanceQuery

        # Concrete subclasses define ``portfolio`` with their related name.
        portfolio = cast("Portfolio", getattr(self, "portfolio"))
        return Performance(
            PerformanceQuery(
                portfolio,
                self.date,
                self.period_end,
            ),
        )

    @property
    def total_profit(self) -> Decimal | None:
        if self.sale_profit is None or self.generation_profit is None:
            return None
        return self.sale_profit + self.generation_profit


class PortfolioWeek(PortfolioPerformancePeriod):
    portfolio = models.ForeignKey["Portfolio"](
        "Portfolio",
        on_delete=models.CASCADE,
        related_name="weeks",
    )

    @property
    @override
    def period_end(self) -> datetime.date:
        return self.date + datetime.timedelta(days=7)

    class Meta(PortfolioPerformancePeriod.Meta):
        unique_together = (
            "portfolio",
            "date",
        )


class PortfolioMonth(PortfolioPerformancePeriod):
    portfolio = models.ForeignKey["Portfolio"](
        "Portfolio",
        on_delete=models.CASCADE,
        related_name="months",
    )

    @property
    @override
    def period_end(self) -> datetime.date:
        if self.date.month == 12:
            return datetime.date(self.date.year + 1, 1, 1)
        return datetime.date(self.date.year, self.date.month + 1, 1)

    class Meta(PortfolioPerformancePeriod.Meta):
        unique_together = (
            "portfolio",
            "date",
        )


class PortfolioQuarter(PortfolioPerformancePeriod):
    portfolio = models.ForeignKey["Portfolio"](
        "Portfolio",
        on_delete=models.CASCADE,
        related_name="quarters",
    )

    @property
    @override
    def period_end(self) -> datetime.date:
        quarter_start_month = ((self.date.month - 1) // 3) * 3 + 1
        if quarter_start_month == 10:
            return datetime.date(self.date.year + 1, 1, 1)
        return datetime.date(self.date.year, quarter_start_month + 3, 1)

    class Meta(PortfolioPerformancePeriod.Meta):
        unique_together = (
            "portfolio",
            "date",
        )
