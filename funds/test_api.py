import datetime
from decimal import Decimal
from unittest.mock import patch

import pytz
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from knox.models import AuthToken
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from funds.api import (
    CLOSED_FUND_VERSION_APPLY_DETAIL,
    FundVersionAllocationViewSet,
    FundVersionViewSet,
    FundViewSet,
    PortfolioVersionViewSet,
    PortfolioViewSet,
    PortfolioWeekViewSet,
)
from funds.models import Fund, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio, PortfolioVersion, PortfolioWeek
from funds.portfolio.portfolio import create_new_versions
from holdings.models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountCash,
    HoldingAccountDocument,
    HoldingAccountPosition,
    HoldingAccountSale,
    HoldingAccountSymbolRename,
)
from tickers.models import Ticker


class PortfolioWorkflowTestCase(TestCase):
    def setUp(self):
        self.account = Account.objects.create(
            username="GGreggs",
            first_name="Greg",
            last_name="Greggs",
            email="ggreggs@example.com",
        )
        self.token, _ = AuthToken.objects.create(
            self.account, datetime.timedelta(hours=10)
        )
        self.other = Account.objects.create(
            username="SSteves",
            first_name="Steve",
            last_name="Steves",
            email="ssteves@example.com",
        )
        self.factory = APIRequestFactory()
        self.portfolio = Portfolio.objects.create(owner=self.account, name="Main")
        self.holding_account = HoldingAccount.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Fidelity",
            number="111",
        )
        HoldingAccountCash.objects.create(
            holding_account=self.holding_account,
            name="Core",
            total=Decimal("100.0000"),
        )
        self.fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Growth",
        )
        self.fund_version = FundVersion.objects.create(
            fund=self.fund,
            active=True,
            portfolio_shares=1000,
            shares=1000,
            version_action=FundVersion.VersionAction.ADD,
            modify_shares=25,
        )
        self.fund.active_version = self.fund_version
        self.fund.save(update_fields=["active_version"])
        self.ticker = Ticker.objects.create(symbol="AAPL", current_price=Decimal("10"))
        self.allocation = FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker=self.ticker,
            shares=100,
            weekly_confidence=10,
            monthly_confidence=20,
            quarterly_confidence=30,
        )
        self.previous_version = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=True,
            shares=10000,
            start_cash=Decimal("100"),
            start_value=Decimal("500"),
        )
        self.fund_version.portfolio_version = self.previous_version
        self.fund_version.save(update_fields=["portfolio_version"])
        self.portfolio.active_version = self.previous_version
        self.portfolio.save(update_fields=["active_version"])

    def authenticate(self, request):
        force_authenticate(request, self.account, self.token)


class FundAPITests(PortfolioWorkflowTestCase):
    def test_list_includes_shares_and_remaining_shares(self):
        request = self.factory.get("/api/v1/funds")
        self.authenticate(request)
        response = FundViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        row = response.data["results"][0]
        self.assertEqual(1000, row["shares"])
        self.assertEqual(900, row["remaining_shares"])
        self.assertEqual(1000, row["portfolio_shares"])

    def test_retrieve_includes_shares_and_remaining_shares(self):
        request = self.factory.get(f"/api/v1/funds/{self.fund.pk}")
        self.authenticate(request)
        response = FundViewSet.as_view({"get": "retrieve"})(request, pk=self.fund.pk)
        self.assertEqual(200, response.status_code)
        self.assertEqual(1000, response.data["shares"])
        self.assertEqual(900, response.data["remaining_shares"])

    def test_shares_are_zero_without_active_version(self):
        self.fund.active_version = None
        self.fund.save(update_fields=["active_version"])
        request = self.factory.get(f"/api/v1/funds/{self.fund.pk}")
        self.authenticate(request)
        response = FundViewSet.as_view({"get": "retrieve"})(request, pk=self.fund.pk)
        self.assertEqual(200, response.status_code)
        self.assertEqual(0, response.data["shares"])
        self.assertEqual(0, response.data["remaining_shares"])
        self.assertEqual(0, response.data["portfolio_shares"])

    def test_patch_does_not_persist_shares_or_remaining_shares(self):
        request = self.factory.patch(
            f"/api/v1/funds/{self.fund.pk}",
            {
                "shares": 1,
                "remaining_shares": 1,
                "portfolio_shares": 1,
            },
            format="json",
        )
        self.authenticate(request)
        response = FundViewSet.as_view({"patch": "partial_update"})(
            request, pk=self.fund.pk
        )
        self.assertEqual(200, response.status_code)
        self.fund_version.refresh_from_db()
        self.assertEqual(1000, self.fund_version.shares)
        self.assertEqual(1000, self.fund_version.portfolio_shares)
        self.assertEqual(1000, response.data["shares"])
        self.assertEqual(900, response.data["remaining_shares"])
        self.assertEqual(1000, response.data["portfolio_shares"])


class PortfolioAPITests(PortfolioWorkflowTestCase):
    def test_unauthed(self):
        request = self.factory.get("/api/v1/portfolios")
        response = PortfolioViewSet.as_view({"get": "list"})(request)
        self.assertEqual(401, response.status_code)

    def test_list_is_limited_to_the_owner(self):
        Portfolio.objects.create(owner=self.other, name="Hidden")
        request = self.factory.get("/api/v1/portfolios")
        self.authenticate(request)
        response = PortfolioViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.data["count"])
        row = response.data["results"][0]
        self.assertEqual("Main", row["name"])
        self.assertEqual(str(self.previous_version.pk), row["active_version"])
        self.assertEqual([str(self.holding_account.pk)], row["holding_accounts"])
        self.assertEqual([str(self.fund.pk)], row["funds"])
        self.assertEqual("100.0000", row["available_cash"])

    @patch("funds.api.sync_performance")
    def test_sync_performance_queues_the_portfolio(self, job):
        job.delay.return_value.id = "performance-job"
        request = self.factory.post(
            f"/api/v1/portfolios/{self.portfolio.pk}/sync_performance"
        )
        self.authenticate(request)
        response = PortfolioViewSet.as_view({"post": "sync_performance"})(
            request, pk=self.portfolio.pk
        )
        self.assertEqual(202, response.status_code)
        self.assertEqual(
            {"detail": "queued", "job_id": "performance-job"}, response.data
        )
        job.delay.assert_called_once_with(self.portfolio)

    @patch("funds.api.update_tickers")
    def test_update_tickers_uses_the_portfolio_job(self, update_tickers):
        request = self.factory.post(
            f"/api/v1/portfolios/{self.portfolio.pk}/update_tickers"
        )
        self.authenticate(request)
        response = PortfolioViewSet.as_view({"post": "update_tickers"})(
            request, pk=self.portfolio.pk
        )
        self.assertEqual(202, response.status_code)
        self.assertEqual({"detail": "queued"}, response.data)
        update_tickers.assert_called_once_with(self.portfolio)

    @patch("funds.portfolio.portfolio.write_version_summary.delay")
    def test_create_new_versions_snapshots_the_previous_version(self, delay):
        request = self.factory.post(
            f"/api/v1/portfolios/{self.portfolio.pk}/create_new_versions"
        )
        self.authenticate(request)
        response = PortfolioViewSet.as_view({"post": "create_new_versions"})(
            request, pk=self.portfolio.pk
        )
        self.assertEqual(201, response.status_code)
        self.assertTrue(response.data["active"])
        self.assertEqual(str(self.previous_version.pk), response.data["parent"])
        self.assertEqual(1, len(response.data["fund_versions"]))
        self.assertEqual("Growth", response.data["fund_versions"][0]["fund_name"])
        self.assertEqual("", response.data["version_summary"])

        self.portfolio.refresh_from_db()
        self.previous_version.refresh_from_db()
        self.fund.refresh_from_db()
        self.assertEqual(str(self.portfolio.active_version_id), response.data["id"])
        self.assertFalse(self.previous_version.active)
        self.assertIsNotNone(self.previous_version.ended_at)
        self.assertEqual("", self.previous_version.version_summary)
        delay.assert_called_once()
        self.assertEqual(self.previous_version.pk, delay.call_args.args[0].pk)
        self.assertNotEqual(self.fund.active_version_id, self.fund_version.pk)

    def test_previous_version_and_weeks_are_readable(self):
        PortfolioWeek.objects.create(
            portfolio=self.portfolio,
            date=datetime.date(2026, 11, 30),
            sale_profit=Decimal("1.50000000"),
            sale_interest=Decimal("0.01000000"),
            generation_profit=Decimal("0.50000000"),
            net_cost_basis=Decimal("10.00000000"),
        )
        hidden = Portfolio.objects.create(owner=self.other, name="Hidden")
        PortfolioWeek.objects.create(
            portfolio=hidden,
            date=datetime.date(2026, 11, 30),
            sale_profit=Decimal("9"),
        )

        request = self.factory.get(
            "/api/v1/portfolio_versions",
            {"portfolio": str(self.portfolio.pk), "active": "true"},
        )
        self.authenticate(request)
        response = PortfolioVersionViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.data["count"])
        self.assertEqual(
            str(self.previous_version.pk), response.data["results"][0]["id"]
        )
        self.assertEqual("500.00000000", response.data["results"][0]["start_value"])
        self.assertIn("version_summary", response.data["results"][0])
        self.assertIn("sale_revenue", response.data["results"][0])
        self.assertIn("dividend_revenue", response.data["results"][0])
        self.assertIn("cost_basis_change", response.data["results"][0])
        self.assertIn("value_change_ex_basis", response.data["results"][0])

        request = self.factory.get(
            "/api/v1/portfolio_weeks",
            {"portfolio": str(self.portfolio.pk)},
        )
        self.authenticate(request)
        response = PortfolioWeekViewSet.as_view({"get": "list"})(request)
        self.assertEqual(1, response.data["count"])
        self.assertEqual("2026-11-30", response.data["results"][0]["date"])
        self.assertEqual("2.00000000", response.data["results"][0]["total_profit"])

    def test_portfolio_version_nested_allocations_include_fund_shares(self):
        def nested_allocation_from_retrieve() -> dict:
            request = self.factory.get(
                f"/api/v1/portfolio_versions/{self.previous_version.pk}"
            )
            self.authenticate(request)
            response = PortfolioVersionViewSet.as_view({"get": "retrieve"})(
                request, pk=str(self.previous_version.pk)
            )
            self.assertEqual(200, response.status_code)
            return response.data["fund_versions"][0]["allocations"][0]

        def nested_allocation_from_list() -> dict:
            request = self.factory.get(
                "/api/v1/portfolio_versions",
                {"portfolio": str(self.portfolio.pk)},
            )
            self.authenticate(request)
            response = PortfolioVersionViewSet.as_view({"get": "list"})(request)
            self.assertEqual(200, response.status_code)
            self.assertEqual(1, response.data["count"])
            row = response.data["results"][0]
            return row["fund_versions"][0]["allocations"][0]

        for allocation in (
            nested_allocation_from_retrieve(),
            nested_allocation_from_list(),
        ):
            self.assertEqual("AAPL", allocation["ticker_symbol"])
            self.assertEqual(100, allocation["shares"])
            self.assertEqual(0, allocation["position_shares"])

        HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=self.ticker,
            ticker_symbol="AAPL",
            quantity=Decimal("12.5"),
            cost_basis=Decimal("100"),
        )

        for allocation in (
            nested_allocation_from_retrieve(),
            nested_allocation_from_list(),
        ):
            self.assertEqual("AAPL", allocation["ticker_symbol"])
            self.assertEqual(100, allocation["shares"])
            self.assertEqual(12, allocation["position_shares"])

    def test_invalid_active_filter(self):
        request = self.factory.get(
            "/api/v1/portfolio_versions",
            {"active": "maybe"},
        )
        self.authenticate(request)
        response = PortfolioVersionViewSet.as_view({"get": "list"})(request)
        self.assertEqual(400, response.status_code)
        self.assertIn("active", response.data)

    def test_malformed_statement_filename_does_not_500(self):
        HoldingAccountDocument.objects.create(
            holding_account=self.holding_account,
            document="statement.csv",
            document_type=HoldingAccountDocument.DocumentType.STATEMENT,
        )
        request = self.factory.get(
            "/api/v1/portfolio_versions",
            {"portfolio": str(self.portfolio.pk)},
        )
        self.authenticate(request)
        response = PortfolioVersionViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.data["count"])

    def test_version_list_query_count_stays_bounded(self):
        started = pytz.utc.localize(datetime.datetime(2026, 10, 1, 12, 0, 0))
        ended = pytz.utc.localize(datetime.datetime(2026, 11, 1, 12, 0, 0))
        self.previous_version.started_at = started
        self.previous_version.save(update_fields=["started_at"])
        older = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=False,
            started_at=started,
            ended_at=ended,
            shares=10000,
            start_cash=Decimal("80"),
            start_value=Decimal("400"),
            end_cash=Decimal("100"),
            end_value=Decimal("500"),
        )
        older_fund = FundVersion.objects.create(
            fund=self.fund,
            portfolio_version=older,
            portfolio_shares=900,
            shares=1000,
            start_value=Decimal("400"),
            end_value=Decimal("500"),
        )
        FundVersionAllocation.objects.create(
            version=older_fund,
            ticker=self.ticker,
            shares=80,
        )
        position = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker_symbol="AAPL",
            quantity=Decimal("10"),
            cost_basis=Decimal("100"),
        )
        for day in range(1, 8):
            HoldingAccountAction.objects.create(
                position=position,
                purchased_on=datetime.date(2026, 10, day),
                action=HoldingAccountAction.Action.BUY,
                quantity=Decimal("1"),
                price=Decimal("10"),
            )

        request = self.factory.get(
            "/api/v1/portfolio_versions",
            {"portfolio": str(self.portfolio.pk)},
        )
        self.authenticate(request)
        with CaptureQueriesContext(connection) as captured:
            response = PortfolioVersionViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(2, response.data["count"])
        self.assertLessEqual(len(captured), 35)


class FundVersionAPITests(PortfolioWorkflowTestCase):
    def test_update_confidence_and_apply_share_action(self):
        request = self.factory.patch(
            f"/api/v1/fund_version_allocations/{self.allocation.pk}",
            {
                "weekly_confidence": 80,
                "monthly_confidence": 60,
                "quarterly_confidence": 40,
                "version_action": FundVersionAllocation.VersionAction.BUY,
                "modify_shares": 3,
            },
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"patch": "partial_update"})(
            request, pk=self.allocation.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(80, response.data["weekly_confidence"])
        self.assertEqual(60, response.data["monthly_confidence"])
        self.assertEqual(40, response.data["quarterly_confidence"])
        self.assertEqual("BUY", response.data["version_action"])
        self.assertEqual(3, response.data["modify_shares"])
        self.assertEqual("AAPL", response.data["ticker"])

        request = self.factory.post(
            f"/api/v1/fund_versions/{self.fund_version.pk}/apply_portfolio_share_action"
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"post": "apply_portfolio_share_action"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(200, response.status_code)
        self.fund_version.refresh_from_db()
        self.assertEqual(1025, self.fund_version.portfolio_shares)
        self.assertEqual(1025, response.data["portfolio_shares"])
        self.assertEqual(80, response.data["allocations"][0]["weekly_confidence"])

    def test_cannot_edit_another_users_allocation(self):
        other_portfolio = Portfolio.objects.create(owner=self.other, name="Hidden")
        other_fund = Fund.objects.create(
            owner=self.other,
            portfolio=other_portfolio,
            name="Hidden",
        )
        other_version = FundVersion.objects.create(fund=other_fund, active=True)
        other_allocation = FundVersionAllocation.objects.create(
            version=other_version,
            ticker=self.ticker,
            weekly_confidence=1,
        )
        request = self.factory.patch(
            f"/api/v1/fund_version_allocations/{other_allocation.pk}",
            {"weekly_confidence": 99},
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"patch": "partial_update"})(
            request, pk=other_allocation.pk
        )
        self.assertEqual(404, response.status_code)
        other_allocation.refresh_from_db()
        self.assertEqual(1, other_allocation.weekly_confidence)

    def _add_sibling_funds(self, fund_count=4, positions_per_fund=5):
        for fund_i in range(fund_count):
            fund = Fund.objects.create(
                owner=self.account,
                portfolio=self.portfolio,
                name=f"Sleeve {fund_i}",
            )
            version = FundVersion.objects.create(
                fund=fund,
                active=True,
                portfolio_shares=1000,
                shares=1000,
                portfolio_version=self.previous_version,
            )
            fund.active_version = version
            fund.save(update_fields=["active_version"])
            for pos_i in range(positions_per_fund):
                symbol = f"S{fund_i}{pos_i}"
                ticker = Ticker.objects.create(
                    symbol=symbol, current_price=Decimal("12")
                )
                HoldingAccountPosition.objects.create(
                    holding_account=self.holding_account,
                    ticker=ticker,
                    ticker_symbol=symbol,
                    quantity=Decimal("4"),
                    cost_basis=Decimal("40"),
                )
                FundVersionAllocation.objects.create(
                    version=version,
                    ticker=ticker,
                    shares=50,
                    weekly_confidence=20,
                    monthly_confidence=30,
                    quarterly_confidence=40,
                )
        HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=self.ticker,
            ticker_symbol="AAPL",
            quantity=Decimal("10"),
            cost_basis=Decimal("100"),
        )

    def test_retrieve_and_list_fund_versions_stay_query_bounded(self):
        self._add_sibling_funds()
        request = self.factory.get(f"/api/v1/fund_versions/{self.fund_version.pk}")
        self.authenticate(request)
        with CaptureQueriesContext(connection) as captured:
            response = FundVersionViewSet.as_view({"get": "retrieve"})(
                request, pk=self.fund_version.pk
            )
        self.assertEqual(200, response.status_code)
        self.assertEqual("Growth", response.data["fund_name"])
        self.assertIn("position_percentage", response.data)
        self.assertIn("suggested_portfolio_shares", response.data)
        self.assertIn("confidence_percentage", response.data)
        self.assertIn("allocations", response.data)
        self.assertEqual("AAPL", response.data["allocations"][0]["ticker"])
        self.assertIn("position_value", response.data["allocations"][0])
        self.assertLessEqual(len(captured), 40)

        request = self.factory.get(
            "/api/v1/fund_versions",
            {"portfolio_version": str(self.previous_version.pk)},
        )
        self.authenticate(request)
        with CaptureQueriesContext(connection) as captured:
            response = FundVersionViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(5, response.data["count"])
        self.assertLessEqual(len(captured), 40)

    def test_list_fund_versions_for_the_portfolio_version(self):
        request = self.factory.get(
            "/api/v1/fund_versions",
            {
                "portfolio_version": str(self.previous_version.pk),
                "active": "true",
            },
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.data["count"])
        self.assertEqual("Growth", response.data["results"][0]["fund_name"])
        self.assertEqual("ADD", response.data["results"][0]["version_action"])

    def test_list_allocations_for_a_version_keeps_position_fields(self):
        request = self.factory.get(
            "/api/v1/fund_version_allocations",
            {"version": str(self.fund_version.pk)},
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.data["count"])
        row = response.data["results"][0]
        self.assertEqual(str(self.allocation.pk), row["id"])
        self.assertEqual(10, row["weekly_confidence"])
        self.assertIn("position_value", row)
        self.assertIn("shares", row)
        self.assertIn("last_buy_on", row)
        self.assertIn("last_sell_on", row)
        self.assertIn("previous_position_confidence_percentage", row)
        self.assertNotIn("version_active", row)

    @patch("funds.portfolio.portfolio.write_version_summary.delay")
    def test_previous_confidence_fields_from_parent_portfolio_version(self, delay):
        _ = delay
        HoldingAccountPosition.objects.get_or_create(
            holding_account=self.holding_account,
            ticker_symbol="AAPL",
            defaults={
                "ticker": self.ticker,
                "quantity": Decimal("10"),
                "cost_basis": Decimal("100"),
            },
        )
        old_fund_version = self.fund_version
        quantize = Decimal("0.00000001")
        expected_fund = str(old_fund_version.confidence_percentage.quantize(quantize))
        expected_position = str(
            self.allocation.position_confidence_percentage.quantize(quantize)
        )

        new_portfolio_version = create_new_versions(self.portfolio)
        new_fund_version = new_portfolio_version.fund_versions.get(fund=self.fund)
        msft = Ticker.objects.create(symbol="MSFT", current_price=Decimal("10"))
        FundVersionAllocation.objects.create(
            version=new_fund_version,
            ticker=msft,
            shares=10,
            weekly_confidence=50,
        )

        request = self.factory.get(f"/api/v1/fund_versions/{new_fund_version.pk}")
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"get": "retrieve"})(
            request, pk=new_fund_version.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(
            expected_fund, str(response.data["previous_confidence_percentage"])
        )
        by_ticker = {row["ticker"]: row for row in response.data["allocations"]}
        self.assertEqual(
            expected_position,
            str(by_ticker["AAPL"]["previous_position_confidence_percentage"]),
        )
        self.assertIsNone(by_ticker["MSFT"]["previous_position_confidence_percentage"])

    def test_previous_confidence_null_without_parent_portfolio_version(self):
        request = self.factory.get(f"/api/v1/fund_versions/{self.fund_version.pk}")
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"get": "retrieve"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertIsNone(response.data["previous_confidence_percentage"])
        self.assertIsNone(
            response.data["allocations"][0]["previous_position_confidence_percentage"]
        )

    @patch("funds.portfolio.portfolio.write_version_summary.delay")
    def test_previous_confidence_retrieve_query_count_stays_bounded(self, delay):
        _ = delay
        self._add_sibling_funds()
        request = self.factory.get(f"/api/v1/fund_versions/{self.fund_version.pk}")
        self.authenticate(request)
        with CaptureQueriesContext(connection) as baseline:
            response = FundVersionViewSet.as_view({"get": "retrieve"})(
                request, pk=self.fund_version.pk
            )
        self.assertEqual(200, response.status_code)
        baseline_queries = len(baseline)

        new_portfolio_version = create_new_versions(self.portfolio)
        new_fund_version = new_portfolio_version.fund_versions.get(fund=self.fund)
        request = self.factory.get(f"/api/v1/fund_versions/{new_fund_version.pk}")
        self.authenticate(request)
        with CaptureQueriesContext(connection) as with_parent:
            response = FundVersionViewSet.as_view({"get": "retrieve"})(
                request, pk=new_fund_version.pk
            )
        self.assertEqual(200, response.status_code)
        self.assertIn("previous_confidence_percentage", response.data)
        self.assertLessEqual(len(with_parent) - baseline_queries, 8)

    @patch("funds.portfolio.portfolio.write_version_summary.delay")
    def test_fund_version_patch_includes_previous_confidence(self, delay):
        _ = delay
        HoldingAccountPosition.objects.get_or_create(
            holding_account=self.holding_account,
            ticker_symbol="AAPL",
            defaults={
                "ticker": self.ticker,
                "quantity": Decimal("10"),
                "cost_basis": Decimal("100"),
            },
        )
        new_portfolio_version = create_new_versions(self.portfolio)
        new_fund_version = new_portfolio_version.fund_versions.get(fund=self.fund)
        expected_fund = str(
            self.fund_version.confidence_percentage.quantize(Decimal("0.00000001"))
        )

        request = self.factory.patch(
            f"/api/v1/fund_versions/{new_fund_version.pk}",
            {"modify_shares": 30},
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"patch": "partial_update"})(
            request, pk=new_fund_version.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(
            expected_fund, str(response.data["previous_confidence_percentage"])
        )

    def test_fund_version_returns_recent_trade_dates_on_allocations(self):
        as_of = datetime.date(2026, 6, 30)
        position = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=self.ticker,
            ticker_symbol="AAPL",
            quantity=Decimal("10"),
            cost_basis=Decimal("100"),
        )
        HoldingAccountAction.objects.create(
            position=position,
            purchased_on=datetime.date(2026, 6, 1),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("1"),
        )
        HoldingAccountSale.objects.create(
            position=position,
            quantity=Decimal("1"),
            purchase_date=datetime.date(2026, 1, 1),
            purchase_price=Decimal("1"),
            sale_date=datetime.date(2026, 6, 10),
            sale_price=Decimal("2"),
        )
        request = self.factory.get(
            f"/api/v1/fund_versions/{self.fund_version.pk}",
            {"as_of": as_of.isoformat()},
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"get": "retrieve"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(as_of, response.data["trade_window_as_of"])
        self.assertEqual(30, response.data["trade_window_days"])
        row = response.data["allocations"][0]
        self.assertEqual(datetime.date(2026, 6, 1), row["last_buy_on"])
        self.assertEqual(datetime.date(2026, 6, 10), row["last_sell_on"])

    def test_trade_window_follows_symbol_rename_on_allocation(self):
        as_of = datetime.date(2026, 6, 30)
        new_ticker = Ticker.objects.create(symbol="NEW", current_price=Decimal("1"))
        HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=new_ticker,
            ticker_symbol="NEW",
            quantity=Decimal("1"),
            cost_basis=Decimal("1"),
        )
        old_ticker = Ticker.objects.create(symbol="OLD", current_price=Decimal("1"))
        self.allocation.ticker = old_ticker
        self.allocation.save(update_fields=["ticker"])
        position = HoldingAccountPosition.objects.get(ticker_symbol="NEW")
        HoldingAccountAction.objects.create(
            position=position,
            purchased_on=datetime.date(2026, 6, 5),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("1"),
        )
        HoldingAccountSymbolRename.objects.create(
            holding_account=self.holding_account,
            from_symbol="OLD",
            to_symbol="NEW",
        )
        request = self.factory.get(
            f"/api/v1/fund_versions/{self.fund_version.pk}",
            {"as_of": as_of.isoformat()},
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"get": "retrieve"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(
            datetime.date(2026, 6, 5),
            response.data["allocations"][0]["last_buy_on"],
        )

    def test_confidence_must_stay_between_0_and_100(self):
        request = self.factory.patch(
            f"/api/v1/fund_version_allocations/{self.allocation.pk}",
            {"weekly_confidence": 101},
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"patch": "partial_update"})(
            request, pk=self.allocation.pk
        )
        self.assertEqual(400, response.status_code)
        self.assertIn("weekly_confidence", response.data)

        request = self.factory.patch(
            f"/api/v1/fund_version_allocations/{self.allocation.pk}",
            {"monthly_confidence": -1},
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"patch": "partial_update"})(
            request, pk=self.allocation.pk
        )
        self.assertEqual(400, response.status_code)
        self.assertIn("monthly_confidence", response.data)

        request = self.factory.patch(
            f"/api/v1/fund_version_allocations/{self.allocation.pk}",
            {
                "weekly_confidence": 0,
                "monthly_confidence": 100,
                "quarterly_confidence": 50,
            },
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"patch": "partial_update"})(
            request, pk=self.allocation.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(0, response.data["weekly_confidence"])
        self.assertEqual(100, response.data["monthly_confidence"])
        self.assertEqual(50, response.data["quarterly_confidence"])

    def test_delete_allocation_on_an_active_version_succeeds(self):
        request = self.factory.delete(
            f"/api/v1/fund_version_allocations/{self.allocation.pk}"
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"delete": "destroy"})(
            request, pk=self.allocation.pk
        )
        self.assertEqual(204, response.status_code)
        self.assertFalse(
            FundVersionAllocation.objects.filter(pk=self.allocation.pk).exists()
        )
        self.assertEqual(
            0,
            FundVersionAllocation.objects.filter(version=self.fund_version).count(),
        )

    def test_delete_returns_shares_to_the_unallocated_pool(self):
        other_ticker = Ticker.objects.create(symbol="MSFT", current_price=Decimal("20"))
        remaining = FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker=other_ticker,
            shares=200,
        )
        request = self.factory.get(f"/api/v1/fund_versions/{self.fund_version.pk}")
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"get": "retrieve"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(700, response.data["remaining_shares"])

        request = self.factory.delete(
            f"/api/v1/fund_version_allocations/{self.allocation.pk}"
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"delete": "destroy"})(
            request, pk=self.allocation.pk
        )
        self.assertEqual(204, response.status_code)

        remaining.refresh_from_db()
        self.fund_version.refresh_from_db()
        self.assertEqual(200, remaining.shares)
        self.assertEqual(1000, self.fund_version.shares)
        self.assertEqual(1000, self.fund_version.portfolio_shares)

        request = self.factory.get(f"/api/v1/fund_versions/{self.fund_version.pk}")
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"get": "retrieve"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(800, response.data["remaining_shares"])
        self.assertEqual(1, len(response.data["allocations"]))
        self.assertEqual(str(remaining.pk), response.data["allocations"][0]["id"])

    def test_cannot_delete_an_allocation_on_a_closed_version(self):
        self.fund_version.active = False
        self.fund_version.save(update_fields=["active"])
        request = self.factory.delete(
            f"/api/v1/fund_version_allocations/{self.allocation.pk}"
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"delete": "destroy"})(
            request, pk=self.allocation.pk
        )
        self.assertEqual(400, response.status_code)
        self.assertEqual(
            "Cannot delete an allocation on a closed fund version.",
            response.data["detail"],
        )
        self.assertTrue(
            FundVersionAllocation.objects.filter(pk=self.allocation.pk).exists()
        )

    def test_cannot_delete_another_users_allocation(self):
        other_portfolio = Portfolio.objects.create(owner=self.other, name="Hidden")
        other_fund = Fund.objects.create(
            owner=self.other,
            portfolio=other_portfolio,
            name="Hidden",
        )
        other_version = FundVersion.objects.create(fund=other_fund, active=True)
        other_allocation = FundVersionAllocation.objects.create(
            version=other_version,
            ticker=self.ticker,
            weekly_confidence=1,
        )
        request = self.factory.delete(
            f"/api/v1/fund_version_allocations/{other_allocation.pk}"
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"delete": "destroy"})(
            request, pk=other_allocation.pk
        )
        self.assertEqual(404, response.status_code)
        self.assertTrue(
            FundVersionAllocation.objects.filter(pk=other_allocation.pk).exists()
        )

    def test_cannot_update_a_closed_fund_version(self):
        self.fund_version.active = False
        self.fund_version.save(update_fields=["active"])
        request = self.factory.patch(
            f"/api/v1/fund_versions/{self.fund_version.pk}",
            {"modify_shares": 99},
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"patch": "partial_update"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(400, response.status_code)
        self.assertEqual(
            "Cannot update a closed fund version.",
            response.data["detail"],
        )
        self.fund_version.refresh_from_db()
        self.assertEqual(25, self.fund_version.modify_shares)

    def test_cannot_apply_on_a_closed_fund_version(self):
        self.fund_version.active = False
        self.fund_version.save(update_fields=["active"])
        apply_actions = (
            "apply_portfolio_share_action",
            "apply_version_actions",
            "allocate_from_positions",
            "reset_portfolio_to_value",
        )
        for action_name in apply_actions:
            with self.subTest(action=action_name):
                request = self.factory.post(
                    f"/api/v1/fund_versions/{self.fund_version.pk}/{action_name}"
                )
                self.authenticate(request)
                response = FundVersionViewSet.as_view({"post": action_name})(
                    request, pk=self.fund_version.pk
                )
                self.assertEqual(400, response.status_code)
                self.assertEqual(
                    CLOSED_FUND_VERSION_APPLY_DETAIL,
                    response.data["detail"],
                )
        self.fund_version.refresh_from_db()
        self.assertEqual(1000, self.fund_version.portfolio_shares)

    def test_closed_fund_version_apply_before_planning_lock(self):
        self.previous_version.committed_at = timezone.now()
        self.previous_version.save(update_fields=["committed_at"])
        self.fund_version.active = False
        self.fund_version.save(update_fields=["active"])
        request = self.factory.post(
            f"/api/v1/fund_versions/{self.fund_version.pk}/apply_version_actions"
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"post": "apply_version_actions"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(400, response.status_code)
        self.assertEqual(
            CLOSED_FUND_VERSION_APPLY_DETAIL,
            response.data["detail"],
        )

    def test_cannot_update_an_allocation_on_a_closed_version(self):
        self.fund_version.active = False
        self.fund_version.save(update_fields=["active"])
        request = self.factory.patch(
            f"/api/v1/fund_version_allocations/{self.allocation.pk}",
            {"weekly_confidence": 80},
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"patch": "partial_update"})(
            request, pk=self.allocation.pk
        )
        self.assertEqual(400, response.status_code)
        self.assertEqual(
            "Cannot update an allocation on a closed fund version.",
            response.data["detail"],
        )
        self.allocation.refresh_from_db()
        self.assertEqual(10, self.allocation.weekly_confidence)

        request = self.factory.put(
            f"/api/v1/fund_version_allocations/{self.allocation.pk}",
            {
                "weekly_confidence": 80,
                "monthly_confidence": 60,
                "quarterly_confidence": 40,
                "shares": 100,
                "version_action": FundVersionAllocation.VersionAction.HOLD,
                "modify_shares": 0,
            },
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"put": "update"})(
            request, pk=self.allocation.pk
        )
        self.assertEqual(400, response.status_code)

    def test_confidence_history_filters_by_fund_and_ticker(self):
        started = pytz.utc.localize(datetime.datetime(2026, 10, 1, 12, 0, 0))
        ended = pytz.utc.localize(datetime.datetime(2026, 11, 1, 12, 0, 0))
        older_portfolio_version = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=False,
            started_at=started,
            ended_at=ended,
            shares=10000,
        )
        older_fund_version = FundVersion.objects.create(
            fund=self.fund,
            portfolio_version=older_portfolio_version,
            active=False,
            shares=1000,
        )
        older_allocation = FundVersionAllocation.objects.create(
            version=older_fund_version,
            ticker=self.ticker,
            weekly_confidence=5,
            monthly_confidence=6,
            quarterly_confidence=7,
        )
        self.previous_version.started_at = ended
        self.previous_version.save(update_fields=["started_at"])
        other_ticker = Ticker.objects.create(symbol="MSFT", current_price=Decimal("20"))
        FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker=other_ticker,
            weekly_confidence=1,
        )

        request = self.factory.get(
            "/api/v1/fund_version_allocations",
            {"fund": str(self.fund.pk), "ticker": "AAPL"},
        )
        self.authenticate(request)
        with CaptureQueriesContext(connection) as captured:
            response = FundVersionAllocationViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(2, response.data["count"])
        first = response.data["results"][0]
        second = response.data["results"][1]
        self.assertEqual(str(older_allocation.pk), first["id"])
        self.assertEqual(5, first["weekly_confidence"])
        self.assertFalse(first["version_active"])
        self.assertEqual(str(older_portfolio_version.pk), first["portfolio_version"])
        self.assertEqual(str(self.allocation.pk), second["id"])
        self.assertTrue(second["version_active"])
        self.assertEqual(str(self.previous_version.pk), second["portfolio_version"])
        self.assertNotIn("position_value", first)
        self.assertNotIn("shares", first)
        self.assertLessEqual(len(captured), 8)
        self.assertFalse(
            any("holding_account" in query["sql"].lower() for query in captured)
        )

        request = self.factory.get(
            "/api/v1/fund_version_allocations",
            {"fund": str(self.fund.pk), "ticker": "aapl"},
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(2, response.data["count"])
        self.assertEqual("AAPL", response.data["results"][0]["ticker"])

    def test_confidence_history_hides_another_users_fund(self):
        other_portfolio = Portfolio.objects.create(owner=self.other, name="Hidden")
        other_fund = Fund.objects.create(
            owner=self.other,
            portfolio=other_portfolio,
            name="Hidden",
        )
        other_version = FundVersion.objects.create(fund=other_fund, active=True)
        FundVersionAllocation.objects.create(
            version=other_version,
            ticker=self.ticker,
            weekly_confidence=1,
        )
        request = self.factory.get(
            "/api/v1/fund_version_allocations",
            {"fund": str(other_fund.pk)},
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(0, response.data["count"])
        self.assertEqual([], response.data["results"])
