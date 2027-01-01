import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from knox.models import AuthToken
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from funds.api import (
    PLANNING_LOCKED_DETAIL,
    FundTemplateViewSet,
    FundVersionAllocationViewSet,
    FundVersionViewSet,
)
from funds.models import (
    Fund,
    FundHoldingsSnapshot,
    FundTemplate,
    FundVersion,
    FundVersionAllocation,
)
from funds.portfolio.models import Portfolio, PortfolioVersion
from tickers.models import Ticker


class FundTemplateAPITestCase(TestCase):
    def setUp(self):
        self.account = Account.objects.create(
            username="template-api",
            first_name="T",
            last_name="A",
            email="template-api@example.com",
        )
        self.token, _ = AuthToken.objects.create(
            self.account, datetime.timedelta(hours=10)
        )
        self.other = Account.objects.create(
            username="other-template",
            first_name="O",
            last_name="T",
            email="other-template@example.com",
        )
        self.factory = APIRequestFactory()
        self.portfolio = Portfolio.objects.create(owner=self.account, name="Main")
        self.portfolio_version = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=True,
            shares=10000,
        )
        self.portfolio.active_version = self.portfolio_version
        self.portfolio.save(update_fields=["active_version"])
        self.source_fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Source",
        )
        self.derived_fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Derived",
        )
        self.source_version = FundVersion.objects.create(
            fund=self.source_fund,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=1000,
        )
        self.derived_version = FundVersion.objects.create(
            fund=self.derived_fund,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=1000,
            template_shift_percentage=20,
        )
        self.source_fund.active_version = self.source_version
        self.source_fund.save(update_fields=["active_version"])
        self.derived_fund.active_version = self.derived_version
        self.derived_fund.save(update_fields=["active_version"])
        self.aapl = Ticker.objects.create(symbol="AAPL", current_price=Decimal("10"))
        self.msft = Ticker.objects.create(symbol="MSFT", current_price=Decimal("10"))
        FundVersionAllocation.objects.create(
            version=self.source_version, ticker=self.aapl, shares=600
        )
        FundVersionAllocation.objects.create(
            version=self.source_version, ticker=self.msft, shares=400
        )
        self.derived_allocation = FundVersionAllocation.objects.create(
            version=self.derived_version,
            ticker=self.aapl,
            shares=500,
        )
        self.template = FundTemplate.objects.create(
            owner=self.account,
            name="Tech",
            derived_fund=self.derived_fund,
            source_type=FundTemplate.SourceType.INTERNAL_FUND,
            source_fund=self.source_fund,
            template_shift_percentage=20,
        )

    def authenticate(self, request):
        force_authenticate(request, self.account, self.token)

    def test_patch_allocation_cannot_change_target_shares(self):
        request = self.factory.patch(
            f"/api/v1/fund_version_allocations/{self.derived_allocation.pk}",
            {"target_shares": 999},
            format="json",
        )
        self.authenticate(request)
        response = FundVersionAllocationViewSet.as_view({"patch": "partial_update"})(
            request, pk=self.derived_allocation.pk
        )
        self.assertEqual(200, response.status_code)
        self.derived_allocation.refresh_from_db()
        self.assertEqual(0, self.derived_allocation.target_shares)

    def test_create_template_rejects_other_users_derived_fund(self):
        other_portfolio = Portfolio.objects.create(owner=self.other, name="Hidden")
        other_fund = Fund.objects.create(
            owner=self.other,
            portfolio=other_portfolio,
            name="Hidden",
        )
        request = self.factory.post(
            "/api/v1/fund_templates/",
            {
                "name": "Bad",
                "derived_fund": str(other_fund.pk),
                "source_type": FundTemplate.SourceType.INTERNAL_FUND,
                "source_fund": str(self.source_fund.pk),
            },
            format="json",
        )
        self.authenticate(request)
        response = FundTemplateViewSet.as_view({"post": "create"})(request)
        self.assertEqual(400, response.status_code)
        self.assertIn("derived_fund", response.data)

    def test_create_template_rejects_other_users_source_fund(self):
        spare_derived = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Spare derived",
        )
        other_portfolio = Portfolio.objects.create(owner=self.other, name="Hidden")
        other_fund = Fund.objects.create(
            owner=self.other,
            portfolio=other_portfolio,
            name="Hidden",
        )
        request = self.factory.post(
            "/api/v1/fund_templates/",
            {
                "name": "Bad",
                "derived_fund": str(spare_derived.pk),
                "source_type": FundTemplate.SourceType.INTERNAL_FUND,
                "source_fund": str(other_fund.pk),
            },
            format="json",
        )
        self.authenticate(request)
        response = FundTemplateViewSet.as_view({"post": "create"})(request)
        self.assertEqual(400, response.status_code)
        self.assertIn("source_fund", response.data)

    def test_create_template_rejects_other_users_holdings_snapshot(self):
        spare_derived = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Spare snapshot derived",
        )
        other_snapshot = FundHoldingsSnapshot.objects.create(
            owner=self.other,
            name="QQQ",
            as_of_date=datetime.date(2026, 1, 1),
        )
        request = self.factory.post(
            "/api/v1/fund_templates/",
            {
                "name": "Bad",
                "derived_fund": str(spare_derived.pk),
                "source_type": FundTemplate.SourceType.EXTERNAL_SNAPSHOT,
                "holdings_snapshot": str(other_snapshot.pk),
            },
            format="json",
        )
        self.authenticate(request)
        response = FundTemplateViewSet.as_view({"post": "create"})(request)
        self.assertEqual(400, response.status_code)
        self.assertIn("holdings_snapshot", response.data)

    def test_cannot_retrieve_another_users_template(self):
        request = self.factory.get(f"/api/v1/fund_templates/{self.template.pk}")
        force_authenticate(request, self.other)
        response = FundTemplateViewSet.as_view({"get": "retrieve"})(
            request, pk=self.template.pk
        )
        self.assertEqual(404, response.status_code)

    def test_fund_template_sync_targets_action(self):
        request = self.factory.post(
            f"/api/v1/fund_templates/{self.template.pk}/sync_targets"
        )
        self.authenticate(request)
        response = FundTemplateViewSet.as_view({"post": "sync_targets"})(
            request, pk=self.template.pk
        )
        self.assertEqual(200, response.status_code)
        self.derived_allocation.refresh_from_db()
        self.assertGreater(self.derived_allocation.target_shares, 0)

    def test_sync_template_targets_on_fund_version(self):
        request = self.factory.post(
            f"/api/v1/fund_versions/{self.derived_version.pk}/sync_template_targets"
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"post": "sync_template_targets"})(
            request, pk=self.derived_version.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertTrue(response.data["has_template"])
        self.assertGreater(
            response.data["allocations"][0]["target_shares"],
            0,
        )

    def test_advance_template_dca_on_fund_version(self):
        sync = self.factory.post(
            f"/api/v1/fund_versions/{self.derived_version.pk}/sync_template_targets"
        )
        self.authenticate(sync)
        FundVersionViewSet.as_view({"post": "sync_template_targets"})(
            sync, pk=self.derived_version.pk
        )
        before = self.derived_allocation.shares
        request = self.factory.post(
            f"/api/v1/fund_versions/{self.derived_version.pk}/advance_template_dca"
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"post": "advance_template_dca"})(
            request, pk=self.derived_version.pk
        )
        self.assertEqual(200, response.status_code)
        self.derived_allocation.refresh_from_db()
        if self.derived_allocation.target_shares != before:
            self.assertNotEqual(before, self.derived_allocation.shares)

    def test_retrieve_fund_version_has_template_false_without_link(self):
        fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Plain",
        )
        version = FundVersion.objects.create(
            fund=fund,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=100,
        )
        fund.active_version = version
        fund.save(update_fields=["active_version"])
        request = self.factory.get(f"/api/v1/fund_versions/{version.pk}")
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"get": "retrieve"})(
            request, pk=version.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertFalse(response.data["has_template"])

    def test_sync_template_targets_allowed_when_planning_locked(self):
        self.portfolio_version.committed_at = timezone.now()
        self.portfolio_version.save(update_fields=["committed_at"])
        request = self.factory.post(
            f"/api/v1/fund_versions/{self.derived_version.pk}/sync_template_targets"
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"post": "sync_template_targets"})(
            request, pk=self.derived_version.pk
        )
        self.assertEqual(200, response.status_code)

    def test_advance_template_dca_blocked_when_planning_locked(self):
        self.portfolio_version.committed_at = timezone.now()
        self.portfolio_version.save(update_fields=["committed_at"])
        request = self.factory.post(
            f"/api/v1/fund_versions/{self.derived_version.pk}/advance_template_dca"
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"post": "advance_template_dca"})(
            request, pk=self.derived_version.pk
        )
        self.assertEqual(400, response.status_code)
        self.assertEqual(PLANNING_LOCKED_DETAIL, response.data["detail"])

    def test_advance_template_dca_without_template_still_ok_when_unlocked(self):
        plain_fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="NoTemplate",
        )
        version = FundVersion.objects.create(
            fund=plain_fund,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=100,
            template_shift_percentage=50,
        )
        plain_fund.active_version = version
        plain_fund.save(update_fields=["active_version"])
        allocation = FundVersionAllocation.objects.create(
            version=version,
            ticker=self.aapl,
            shares=40,
            target_shares=0,
        )
        request = self.factory.post(
            f"/api/v1/fund_versions/{version.pk}/advance_template_dca"
        )
        self.authenticate(request)
        response = FundVersionViewSet.as_view({"post": "advance_template_dca"})(
            request, pk=version.pk
        )
        self.assertEqual(200, response.status_code)
        allocation.refresh_from_db()
        self.assertEqual(20, allocation.shares)
        self.assertLess(
            abs(allocation.target_shares - allocation.shares),
            abs(allocation.target_shares - 40),
        )
