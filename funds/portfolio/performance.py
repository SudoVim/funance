import datetime
from collections.abc import Callable
from decimal import Decimal
from typing import Protocol, TypeVar

from django.db.models import QuerySet
from django_rq import job

from funds.portfolio.models import (
    Portfolio,
    PortfolioMonth,
    PortfolioPerformancePeriod,
    PortfolioQuarter,
    PortfolioWeek,
)
from holdings.models import (
    HoldingAccountAction,
    HoldingAccountGeneration,
    HoldingAccountSale,
)
from holdings.positions.action_list import ActionList
from holdings.positions.generation_list import GenerationList
from holdings.positions.sale_list import SaleList

PeriodT = TypeVar("PeriodT", bound=PortfolioPerformancePeriod)
PeriodT_co = TypeVar("PeriodT_co", bound=PortfolioPerformancePeriod, covariant=True)


class PeriodGetOrCreate(Protocol[PeriodT_co]):
    def get_or_create(
        self, defaults: dict[str, object] | None = None, **kwargs: object
    ) -> tuple[PeriodT_co, bool]: ...


class PerformanceQuery:
    portfolio: Portfolio
    start_date: datetime.date
    end_date: datetime.date

    _actions: QuerySet[HoldingAccountAction] | None = None
    _sales: QuerySet[HoldingAccountSale] | None = None
    _generations: QuerySet[HoldingAccountGeneration] | None = None

    def __init__(
        self, portfolio: Portfolio, start_date: datetime.date, end_date: datetime.date
    ) -> None:
        self.portfolio = portfolio
        self.start_date = start_date
        self.end_date = end_date

    @property
    def actions(self) -> QuerySet[HoldingAccountAction]:
        if self._actions is not None:
            return self._actions

        self._actions = HoldingAccountAction.objects.filter(
            position__holding_account__portfolio=self.portfolio,
            purchased_on__gte=self.start_date,
            purchased_on__lt=self.end_date,
        )
        assert self._actions is not None
        return self._actions

    @property
    def sales(self) -> QuerySet[HoldingAccountSale]:
        if self._sales is not None:
            return self._sales

        self._sales = HoldingAccountSale.objects.filter(
            position__holding_account__portfolio=self.portfolio,
            sale_date__gte=self.start_date,
            sale_date__lt=self.end_date,
        )
        assert self._sales is not None
        return self._sales

    @property
    def generations(self) -> QuerySet[HoldingAccountGeneration]:
        if self._generations is not None:
            return self._generations

        self._generations = HoldingAccountGeneration.objects.filter(
            position__holding_account__portfolio=self.portfolio,
            date__gte=self.start_date,
            date__lt=self.end_date,
        )
        assert self._generations is not None
        return self._generations


class Performance:
    query: PerformanceQuery

    _action_list: ActionList | None = None
    _sale_list: SaleList | None = None
    _generation_list: GenerationList | None = None

    def __init__(self, query: PerformanceQuery) -> None:
        self.query = query

    @property
    def actions(self) -> ActionList:
        if self._action_list is not None:
            return self._action_list

        self._action_list = ActionList(
            a.position_action for a in self.query.actions.all()
        )
        return self._action_list

    @property
    def sales(self) -> SaleList:
        if self._sale_list is not None:
            return self._sale_list

        self._sale_list = SaleList(s.position_sale for s in self.query.sales.all())
        return self._sale_list

    @property
    def generations(self) -> GenerationList:
        if self._generation_list is not None:
            return self._generation_list

        self._generation_list = GenerationList(
            s.position_generation for s in self.query.generations.all()
        )
        return self._generation_list

    @property
    def sale_profit(self) -> Decimal:
        return self.sales.total_profit()

    @property
    def sale_interest(self) -> Decimal:
        return self.sales.total_interest()

    @property
    def generation_profit(self) -> Decimal:
        return self.generations.total_profit()

    @property
    def total_profit(self) -> Decimal:
        return self.sale_profit + self.generation_profit


def align_week_start(date: datetime.date) -> datetime.date:
    if date.weekday() != 0:
        return date - datetime.timedelta(days=date.weekday())
    return date


def align_month_start(date: datetime.date) -> datetime.date:
    return date.replace(day=1)


def align_quarter_start(date: datetime.date) -> datetime.date:
    quarter_start_month = ((date.month - 1) // 3) * 3 + 1
    return date.replace(month=quarter_start_month, day=1)


def next_week_start(date: datetime.date) -> datetime.date:
    return date + datetime.timedelta(days=7)


def next_month_start(date: datetime.date) -> datetime.date:
    if date.month == 12:
        return datetime.date(date.year + 1, 1, 1)
    return datetime.date(date.year, date.month + 1, 1)


def next_quarter_start(date: datetime.date) -> datetime.date:
    if date.month == 10:
        return datetime.date(date.year + 1, 1, 1)
    return datetime.date(date.year, date.month + 3, 1)


def _first_action_date(portfolio: Portfolio) -> datetime.date | None:
    first_action = (
        HoldingAccountAction.objects.filter(
            position__holding_account__portfolio=portfolio,
        )
        .order_by("purchased_on")
        .first()
    )
    if first_action is None:
        return None
    return first_action.purchased_on


def sync_performance_periods(
    portfolio: Portfolio,
    periods: PeriodGetOrCreate[PeriodT],
    align_start: Callable[[datetime.date], datetime.date],
    next_start: Callable[[datetime.date], datetime.date],
    sync_one: Callable[[PeriodT], object],
    recent_days: int,
) -> None:
    """
    Ensure period rows from the first action through today, and enqueue sync
    for new rows and recent periods within ``recent_days``.
    """
    first_date = _first_action_date(portfolio)
    if first_date is None:
        return

    date = align_start(first_date)
    today = datetime.date.today()
    while date <= today:
        period, created = periods.get_or_create(date=date)
        if created or (today - date).days < recent_days:
            _ = sync_one(period)

        date = next_start(date)


def write_performance_period(self: PortfolioPerformancePeriod) -> None:
    performance = self.performance
    self.sale_profit = performance.sale_profit
    self.sale_interest = performance.sale_interest
    self.generation_profit = performance.generation_profit
    self.net_cost_basis = performance.actions.net_cost_basis()
    self.save()


@job("default")
def sync_performance(self: Portfolio) -> None:
    sync_performance_weeks(self)
    sync_performance_months(self)
    sync_performance_quarters(self)


@job("default")
def sync_performance_weeks(self: Portfolio) -> None:
    sync_performance_periods(
        self,
        self.weeks,
        align_week_start,
        next_week_start,
        sync_performance_week.delay,
        recent_days=14,
    )


@job("default")
def sync_performance_months(self: Portfolio) -> None:
    sync_performance_periods(
        self,
        self.months,
        align_month_start,
        next_month_start,
        sync_performance_month.delay,
        recent_days=62,
    )


@job("default")
def sync_performance_quarters(self: Portfolio) -> None:
    sync_performance_periods(
        self,
        self.quarters,
        align_quarter_start,
        next_quarter_start,
        sync_performance_quarter.delay,
        recent_days=186,
    )


@job("low")
def sync_performance_week(self: PortfolioWeek) -> None:
    write_performance_period(self)


@job("low")
def sync_performance_month(self: PortfolioMonth) -> None:
    write_performance_period(self)


@job("low")
def sync_performance_quarter(self: PortfolioQuarter) -> None:
    write_performance_period(self)
