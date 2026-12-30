import datetime
from decimal import Decimal

import pytz
from django.db.models import prefetch_related_objects
from django.utils import timezone

from django_helpers.prefetch import prefetch
from funds.funds import activate, create_new_version
from funds.models import FundVersion
from funds.portfolio.models import Portfolio, PortfolioVersion
from funds.portfolio.version_summary import write_version_summary
from tickers.models import Ticker
from tickers.tickers import query_daily, query_info


def planning_writes_allowed(portfolio: Portfolio) -> bool:
    active = portfolio.active_version
    if active is None:
        return True
    return active.committed_at is None


def commit_version(self: PortfolioVersion) -> PortfolioVersion:
    portfolio = self.portfolio
    active = portfolio.active_version
    if active is None or active.pk != self.pk:
        raise ValueError("Only the portfolio's active version can be committed.")
    if self.committed_at is None:
        self.committed_at = timezone.now()
        self.save(update_fields=["committed_at", "updated_at"])
    return self


def update_tickers(self: Portfolio) -> None:
    tickers = Ticker.objects.filter(
        holding_account_positions__holding_account__portfolio=self,
    )
    for ticker in tickers.iterator():
        query_info.delay(ticker)
        query_daily.delay(ticker)


def reset_shares_to_value(self: Portfolio) -> None:
    prefetch_related_objects(
        [self],
        *(Portfolio.Prefetch.AvailableCash | Portfolio.Prefetch.PositionValue),
    )
    for fund in self.funds.all():
        if fund.active_version is None:
            continue
        fund.active_version.portfolio_shares = int(
            fund.active_version.position_percentage * self.shares
        )
        fund.active_version.save()


def apply_suggestions(self: PortfolioVersion) -> None:
    prefetch_related_objects(
        [self],
        *(
            prefetch("portfolio", Portfolio.Prefetch.AvailableCash)
            | prefetch("fund_versions", FundVersion.Prefetch.PositionValue)
        ),
    )

    def iterate_versions():
        for fund_version in self.fund_versions.all():
            fund_version.portfolio_shares = fund_version.suggested_portfolio_shares
            yield fund_version

    _ = FundVersion.objects.bulk_update(
        iterate_versions(),
        fields=["portfolio_shares"],
    )


def create_new_versions(portfolio: Portfolio) -> PortfolioVersion:
    prefetch_related_objects(
        [portfolio],
        *(Portfolio.Prefetch.AvailableCash | Portfolio.Prefetch.PositionValue),
    )

    now = pytz.utc.localize(datetime.datetime.now())
    previous_version = portfolio.active_version
    new_portfolio_version = portfolio.versions.create(
        parent=previous_version,
        active=True,
        started_at=now,
        shares=portfolio.shares,
        confidence_shift_percentage=portfolio.confidence_shift_percentage,
    )
    for fund in portfolio.funds.all():
        if not fund.active_version:
            continue
        new_version = create_new_version(fund.active_version, new_portfolio_version)
        activate(new_version)

    update_version_start_value(new_portfolio_version, save=False)
    update_version_start_cash(new_portfolio_version, save=False)
    new_portfolio_version.save(update_fields=["start_value", "start_cash"])

    if previous_version:
        previous_version.active = False
        previous_version.ended_at = now
        update_version_end_value(previous_version, save=False)
        update_version_end_cash(previous_version, save=False)
        previous_version.save(
            update_fields=[
                "active",
                "ended_at",
                "end_value",
                "end_cash",
            ]
        )
        write_version_summary.delay(previous_version)

    portfolio.active_version = new_portfolio_version
    portfolio.save(update_fields=["active_version"])
    return new_portfolio_version


def update_version_start_value(version: PortfolioVersion, save: bool = True) -> None:
    version.start_value = Decimal(
        sum(v.start_value for v in version.fund_versions.all() if v.start_value)
    )
    if save:
        version.save(update_fields=["start_value"])


def update_version_start_cash(version: PortfolioVersion, save: bool = True) -> None:
    version.start_cash = Decimal(
        sum(ha.available_cash for ha in version.portfolio.holding_accounts.all())
    )
    if save:
        version.save(update_fields=["start_cash"])


def update_version_end_value(version: PortfolioVersion, save: bool = True) -> None:
    """
    Update the :attr:`PortfolioVersion.end_value` of the given *version*.
    """
    version.end_value = Decimal(
        sum(
            Decimal(v.end_value or 0)
            for v in version.fund_versions.all()
            if v.end_value
        )
    )
    if save:
        version.save(update_fields=["end_value"])


def update_version_end_cash(version: PortfolioVersion, save: bool = True) -> None:
    version.end_cash = Decimal(
        sum(ha.available_cash for ha in version.portfolio.holding_accounts.all())
    )
    if save:
        version.save(update_fields=["end_cash"])
