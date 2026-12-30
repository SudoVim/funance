import datetime
from decimal import Decimal
from unittest.mock import patch

import pytz
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from knox.models import AuthToken
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from funds.api import PortfolioVersionViewSet
from funds.models import Fund, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio, PortfolioVersion
from funds.portfolio.version_activity import (
    activity_window_end,
    portfolio_version_activity,
)
from funds.portfolio.version_summary import portfolio_version_report
from holdings.models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountGeneration,
    HoldingAccountPosition,
    HoldingAccountSale,
)
from tickers.models import Ticker


class PortfolioVersionActivityTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(
            username="GGreggs",
            first_name="Greg",
            last_name="Greggs",
            email="ggreggs@example.com",
        )
        self.other = Account.objects.create(
            username="SSteves",
            first_name="Steve",
            last_name="Steves",
            email="ssteves@example.com",
        )
        self.token, _ = AuthToken.objects.create(
            self.account, datetime.timedelta(hours=10)
        )
        self.factory = APIRequestFactory()
        self.portfolio = Portfolio.objects.create(owner=self.account, name="Main")
        self.holding_account = HoldingAccount.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Fidelity",
            number="111",
        )
        self.position = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker_symbol="AAPL",
            quantity=Decimal("10"),
            cost_basis=Decimal("100"),
        )
        started = pytz.utc.localize(datetime.datetime(2026, 11, 1, 12, 0, 0))
        ended = pytz.utc.localize(datetime.datetime(2026, 12, 1, 12, 0, 0))
        self.version = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=False,
            started_at=started,
            ended_at=ended,
            shares=10000,
        )
        self.fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Growth",
        )
        self.other_fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Income",
        )
        self.fund_version = FundVersion.objects.create(
            fund=self.fund,
            portfolio_version=self.version,
            portfolio_shares=1000,
            shares=1000,
        )
        self.income_version = FundVersion.objects.create(
            fund=self.other_fund,
            portfolio_version=self.version,
            portfolio_shares=500,
            shares=1000,
        )
        self.ticker = Ticker.objects.create(symbol="AAPL", current_price=Decimal("10"))
        self.msft = Ticker.objects.create(symbol="MSFT", current_price=Decimal("10"))
        FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker=self.ticker,
            shares=100,
        )
        FundVersionAllocation.objects.create(
            version=self.income_version,
            ticker=self.msft,
            shares=50,
        )

        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=datetime.date(2026, 11, 15),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("2"),
            price=Decimal("12.5"),
        )
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=datetime.date(2026, 11, 20),
            action=HoldingAccountAction.Action.SELL,
            quantity=Decimal("1"),
            price=Decimal("13"),
        )
        HoldingAccountGeneration.objects.create(
            position=self.position,
            date=datetime.date(2026, 11, 25),
            event=HoldingAccountGeneration.Event.DIVIDEND,
            amount=Decimal("1.25"),
            cost_basis=Decimal("0"),
        )
        HoldingAccountSale.objects.create(
            position=self.position,
            quantity=Decimal("1"),
            purchase_date=datetime.date(2026, 11, 10),
            purchase_price=Decimal("10"),
            sale_date=datetime.date(2026, 11, 18),
            sale_price=Decimal("13"),
        )
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=datetime.date(2026, 12, 5),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("14"),
        )

    def test_payload_matches_window_and_includes_sales(self):
        payload = portfolio_version_activity(self.version)
        self.assertEqual(str(self.version.pk), payload["portfolio_version_id"])
        self.assertEqual("2026-11-01", payload["window_start"])
        self.assertEqual("2026-12-01", payload["window_end"])
        self.assertEqual(2, len(payload["actions"]))
        self.assertEqual(1, len(payload["sales"]))
        self.assertEqual(
            Decimal("3"),
            Decimal(payload["sales"][0]["realized_gain"]),
        )
        self.assertEqual(1, len(payload["generations"]))
        growth_fund = {"id": str(self.fund.pk), "name": "Growth"}
        self.assertEqual([growth_fund], payload["actions"][0]["funds"])

    def test_fund_and_ticker_filters(self):
        by_fund = portfolio_version_activity(
            self.version,
            fund_id=str(self.fund.pk),
        )
        self.assertEqual(2, len(by_fund["actions"]))
        self.assertEqual(1, len(by_fund["sales"]))
        self.assertEqual(1, len(by_fund["generations"]))

        by_ticker = portfolio_version_activity(self.version, ticker="aapl")
        self.assertEqual(2, len(by_ticker["actions"]))
        self.assertEqual(1, len(by_ticker["sales"]))

        both = portfolio_version_activity(
            self.version,
            fund_id=str(self.fund.pk),
            ticker="AAPL",
        )
        self.assertEqual(2, len(both["actions"]))

        empty = portfolio_version_activity(
            self.version,
            fund_id=str(self.income_version.fund_id),
            ticker="AAPL",
        )
        self.assertEqual([], empty["actions"])

    @override_settings(TIME_ZONE="UTC")
    @patch("funds.portfolio.version_activity.timezone.localdate")
    def test_active_version_window_ends_today(self, localdate):
        localdate.return_value = datetime.date(2026, 11, 30)
        self.version.active = True
        self.version.ended_at = None
        self.version.save(update_fields=["active", "ended_at"])
        payload = portfolio_version_activity(self.version)
        self.assertTrue(payload["active"])
        self.assertIsNone(payload["ended_at"])
        self.assertEqual("2026-11-30", payload["window_end"])
        self.assertEqual(2, len(payload["actions"]))

    def authenticate(self, request):
        force_authenticate(request, user=self.account, token=self.token)

    def test_api_activity_owner_and_fund_filter(self):
        request = self.factory.get(
            f"/api/v1/portfolio_versions/{self.version.pk}/activity/",
            {"fund": str(self.fund.pk)},
        )
        self.authenticate(request)
        response = PortfolioVersionViewSet.as_view({"get": "activity"})(
            request,
            pk=str(self.version.pk),
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(2, len(response.data["actions"]))

        other_portfolio = Portfolio.objects.create(owner=self.other, name="Hidden")
        hidden = PortfolioVersion.objects.create(
            portfolio=other_portfolio,
            active=True,
            shares=1000,
        )
        request = self.factory.get(
            f"/api/v1/portfolio_versions/{hidden.pk}/activity/",
        )
        self.authenticate(request)
        response = PortfolioVersionViewSet.as_view({"get": "activity"})(
            request,
            pk=str(hidden.pk),
        )
        self.assertEqual(404, response.status_code)

        request = self.factory.get(
            f"/api/v1/portfolio_versions/{self.version.pk}/activity/",
            {"fund": str(self.other_fund.pk)},
        )
        self.authenticate(request)
        response = PortfolioVersionViewSet.as_view({"get": "activity"})(
            request,
            pk=str(self.version.pk),
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual([], response.data["actions"])

        request = self.factory.get(
            f"/api/v1/portfolio_versions/{self.version.pk}/activity/",
            {"fund": "00000000-0000-0000-0000-000000000099"},
        )
        self.authenticate(request)
        response = PortfolioVersionViewSet.as_view({"get": "activity"})(
            request,
            pk=str(self.version.pk),
        )
        self.assertEqual(404, response.status_code)

        request = self.factory.get(
            f"/api/v1/portfolio_versions/{self.version.pk}/activity/",
            {"fund": "not-a-uuid"},
        )
        self.authenticate(request)
        response = PortfolioVersionViewSet.as_view({"get": "activity"})(
            request,
            pk=str(self.version.pk),
        )
        self.assertEqual(404, response.status_code)

    def test_closed_version_actions_and_generations_match_report(self):
        report = portfolio_version_report(self.version)
        activity = portfolio_version_activity(self.version)

        def action_core(rows: list[dict]) -> list[dict]:
            return [{key: row[key] for key in row if key != "funds"} for row in rows]

        self.assertEqual(
            action_core(report["position_actions"]),
            action_core(activity["actions"]),
        )
        self.assertEqual(
            action_core(report["position_generations"]),
            action_core(activity["generations"]),
        )

    def test_activity_query_count_is_bounded(self):
        with CaptureQueriesContext(connection) as captured:
            portfolio_version_activity(self.version)
        self.assertLessEqual(len(captured), 4)

    def test_inactive_version_without_ended_at_has_open_window_end(self):
        self.version.active = False
        self.version.ended_at = None
        self.version.save(update_fields=["active", "ended_at"])
        self.assertIsNone(activity_window_end(self.version))
        payload = portfolio_version_activity(self.version)
        self.assertIsNone(payload["window_end"])
        self.assertEqual(3, len(payload["actions"]))
