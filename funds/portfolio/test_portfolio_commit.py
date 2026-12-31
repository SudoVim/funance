import datetime
from decimal import Decimal
from unittest.mock import patch

import pytz
from django.test import TestCase
from django.utils import timezone
from knox.models import AuthToken
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from funds.api import (
    FundVersionAllocationViewSet,
    FundVersionViewSet,
    PortfolioVersionViewSet,
    PortfolioViewSet,
)
from funds.models import Fund, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio, PortfolioVersion
from tickers.models import Ticker


class PortfolioCommitFixture(TestCase):
    def setUp(self):
        self.account = Account.objects.create(
            username="commit-user",
            first_name="Com",
            last_name="Mit",
            email="commit@example.com",
        )
        self.token, _ = AuthToken.objects.create(
            self.account, datetime.timedelta(hours=10)
        )
        self.other = Account.objects.create(
            username="other-user",
            first_name="O",
            last_name="U",
            email="other@example.com",
        )
        self.factory = APIRequestFactory()
        self.portfolio = Portfolio.objects.create(owner=self.account, name="Main")
        self.fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Growth",
        )
        self.portfolio_version = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=True,
            shares=10000,
            start_cash=Decimal("100"),
            start_value=Decimal("500"),
        )
        self.fund_version = FundVersion.objects.create(
            fund=self.fund,
            active=True,
            portfolio_version=self.portfolio_version,
            portfolio_shares=1000,
            shares=1000,
            version_action=FundVersion.VersionAction.HOLD,
        )
        self.fund.active_version = self.fund_version
        self.fund.save(update_fields=["active_version"])
        self.portfolio.active_version = self.portfolio_version
        self.portfolio.save(update_fields=["active_version"])
        self.ticker = Ticker.objects.create(symbol="AAPL", current_price=Decimal("10"))
        self.allocation = FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker=self.ticker,
            shares=100,
            weekly_confidence=10,
            monthly_confidence=20,
            quarterly_confidence=30,
        )

    def authenticate(self, request):
        force_authenticate(request, self.account, self.token)

    def mark_committed(self):
        self.portfolio_version.committed_at = timezone.now()
        self.portfolio_version.save(update_fields=["committed_at"])

    def commit_api(self, version=None):
        version = version or self.portfolio_version
        request = self.factory.post(f"/api/v1/portfolio_versions/{version.pk}/commit/")
        self.authenticate(request)
        return PortfolioVersionViewSet.as_view({"post": "commit"})(
            request, pk=str(version.pk)
        )


class PortfolioCommitAPITests(PortfolioCommitFixture):
    def test_commit_sets_committed_at_on_active_version(self):
        response = self.commit_api()
        self.assertEqual(200, response.status_code)
        self.assertIsNotNone(response.data["committed_at"])
        self.portfolio_version.refresh_from_db()
        self.assertIsNotNone(self.portfolio_version.committed_at)

    def test_commit_is_idempotent(self):
        fixed = pytz.utc.localize(datetime.datetime(2026, 12, 1, 12, 0, 0))
        self.portfolio_version.committed_at = fixed
        self.portfolio_version.save(update_fields=["committed_at"])
        response = self.commit_api()
        self.assertEqual(200, response.status_code)
        self.portfolio_version.refresh_from_db()
        self.assertEqual(fixed, self.portfolio_version.committed_at)

    def test_cannot_commit_closed_version(self):
        self.portfolio_version.active = False
        self.portfolio_version.save(update_fields=["active"])
        closed = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=True,
            parent=self.portfolio_version,
        )
        self.portfolio.active_version = closed
        self.portfolio.save(update_fields=["active_version"])
        response = self.commit_api(self.portfolio_version)
        self.assertEqual(400, response.status_code)
        self.assertEqual(
            "Only the portfolio's active version can be committed.",
            response.data["detail"],
        )

    def test_another_users_version_is_not_found(self):
        hidden = Portfolio.objects.create(owner=self.other, name="Hidden")
        version = PortfolioVersion.objects.create(portfolio=hidden, active=True)
        request = self.factory.post(f"/api/v1/portfolio_versions/{version.pk}/commit/")
        self.authenticate(request)
        response = PortfolioVersionViewSet.as_view({"post": "commit"})(
            request, pk=str(version.pk)
        )
        self.assertEqual(404, response.status_code)

    def test_uncommitted_active_version_remains_writable(self):
        request = self.factory.patch(
            f"/api/v1/fund_version_allocations/{self.allocation.pk}",
            {"weekly_confidence": 55},
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"patch": "partial_update"})(
            request, pk=self.allocation.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(55, response.data["weekly_confidence"])

    def test_allocation_patch_blocked_when_committed(self):
        self.mark_committed()
        request = self.factory.patch(
            f"/api/v1/fund_version_allocations/{self.allocation.pk}",
            {"weekly_confidence": 55},
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"patch": "partial_update"})(
            request, pk=self.allocation.pk
        )
        self.assertEqual(400, response.status_code)
        self.assertIn("committed", response.data["detail"])

    def test_allocation_delete_blocked_when_committed(self):
        self.mark_committed()
        request = self.factory.delete(
            f"/api/v1/fund_version_allocations/{self.allocation.pk}"
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"delete": "destroy"})(
            request, pk=self.allocation.pk
        )
        self.assertEqual(400, response.status_code)
        self.assertIn("committed", response.data["detail"])
        self.assertTrue(
            FundVersionAllocation.objects.filter(pk=self.allocation.pk).exists()
        )

    def test_fund_version_patch_blocked_when_committed(self):
        self.mark_committed()
        request = self.factory.patch(
            f"/api/v1/fund_versions/{self.fund_version.pk}",
            {"modify_shares": 5},
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"patch": "partial_update"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(400, response.status_code)

    def test_apply_blocked_when_committed(self):
        self.mark_committed()
        request = self.factory.post(
            f"/api/v1/fund_versions/{self.fund_version.pk}/apply_version_actions"
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"post": "apply_version_actions"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(400, response.status_code)

    def test_apply_portfolio_share_action_blocked_when_committed(self):
        self.mark_committed()
        request = self.factory.post(
            f"/api/v1/fund_versions/{self.fund_version.pk}/apply_portfolio_share_action"
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"post": "apply_portfolio_share_action"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(400, response.status_code)
        self.assertIn("committed", response.data["detail"])

    def test_allocate_from_positions_blocked_when_committed(self):
        self.mark_committed()
        request = self.factory.post(
            f"/api/v1/fund_versions/{self.fund_version.pk}/allocate_from_positions"
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"post": "allocate_from_positions"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(400, response.status_code)

    def test_reset_portfolio_to_value_blocked_when_committed(self):
        self.mark_committed()
        request = self.factory.post(
            f"/api/v1/fund_versions/{self.fund_version.pk}/reset_portfolio_to_value"
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"post": "reset_portfolio_to_value"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(400, response.status_code)

    def test_preview_blocked_when_committed(self):
        self.mark_committed()
        request = self.factory.post(
            f"/api/v1/fund_versions/{self.fund_version.pk}/preview_version_actions",
            {"allocations": []},
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"post": "preview_version_actions"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(400, response.status_code)

    @patch("funds.portfolio.portfolio.write_version_summary.delay")
    def test_create_new_versions_after_commit_starts_uncommitted(self, _delay):
        self.commit_api()
        request = self.factory.post(
            f"/api/v1/portfolios/{self.portfolio.pk}/create_new_versions"
        )
        self.authenticate(request)
        response = PortfolioViewSet.as_view({"post": "create_new_versions"})(
            request, pk=self.portfolio.pk
        )
        self.assertEqual(201, response.status_code)
        self.assertIsNone(response.data["committed_at"])
        self.assertTrue(response.data["active"])

    def test_shopping_list_check_blocked_when_committed(self):
        self.mark_committed()
        request = self.factory.put(
            f"/api/v1/portfolios/{self.portfolio.pk}/shopping_list/checks/",
            {
                "portfolio_version": str(self.portfolio_version.pk),
                "ticker": "AAPL",
                "side": "BUY",
                "checked": True,
            },
            format="json",
        )
        self.authenticate(request)
        response = PortfolioViewSet.as_view({"put": "shopping_list_checks"})(
            request, pk=str(self.portfolio.pk)
        )
        self.assertEqual(400, response.status_code)
