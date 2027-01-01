import datetime
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from knox.models import AuthToken
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from funds.api import FundHoldingsSnapshotViewSet, FundTemplateViewSet
from funds.models import (
    Fund,
    FundHoldingsSnapshot,
    FundHoldingsSnapshotHolding,
    FundTemplate,
    FundVersion,
    FundVersionAllocation,
)
from funds.portfolio.models import Portfolio, PortfolioVersion
from tickers.models import TICKER_LENGTH, Ticker


class FundHoldingsSnapshotAPITests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(
            username="snapshot-api",
            first_name="S",
            last_name="A",
            email="snapshot-api@example.com",
        )
        self.token, _ = AuthToken.objects.create(
            self.account, datetime.timedelta(hours=10)
        )
        self.other = Account.objects.create(
            username="snapshot-other",
            first_name="O",
            last_name="S",
            email="snapshot-other@example.com",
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
        self.derived_fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Derived",
        )
        self.derived_version = FundVersion.objects.create(
            fund=self.derived_fund,
            active=True,
            portfolio_version=self.portfolio_version,
            shares=500,
        )
        self.derived_fund.active_version = self.derived_version
        self.derived_fund.save(update_fields=["active_version"])
        self.derived_allocation = FundVersionAllocation.objects.create(
            version=self.derived_version,
            ticker=Ticker.objects.create(symbol="AAPL", current_price=Decimal("10")),
            shares=500,
        )

    def authenticate(self, request):
        force_authenticate(request, self.account, self.token)

    def test_create_snapshot_with_nested_holdings(self):
        request = self.factory.post(
            "/api/v1/fund_holdings_snapshots/",
            {
                "name": "QQQ import",
                "as_of_date": "2026-01-15",
                "holdings": [
                    {"symbol": "aapl", "weight": "0.6"},
                    {"symbol": "MSFT", "weight": "0.4"},
                ],
            },
            format="json",
        )
        self.authenticate(request)
        response = FundHoldingsSnapshotViewSet.as_view({"post": "create"})(request)
        self.assertEqual(201, response.status_code)
        self.assertEqual(2, len(response.data["holdings_rows"]))
        symbols = {row["symbol"] for row in response.data["holdings_rows"]}
        self.assertEqual({"AAPL", "MSFT"}, symbols)

    def test_import_holdings_json_on_existing_snapshot(self):
        snapshot = FundHoldingsSnapshot.objects.create(
            owner=self.account,
            name="Empty",
            as_of_date=datetime.date(2026, 2, 1),
        )
        request = self.factory.post(
            f"/api/v1/fund_holdings_snapshots/{snapshot.pk}/import_holdings",
            {
                "holdings": [
                    {"symbol": "NVDA", "weight": "1.0"},
                ]
            },
            format="json",
        )
        self.authenticate(request)
        response = FundHoldingsSnapshotViewSet.as_view({"post": "import_holdings"})(
            request, pk=str(snapshot.pk)
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, len(response.data["holdings_rows"]))
        self.assertEqual("NVDA", response.data["holdings_rows"][0]["symbol"])

    def test_import_holdings_csv_upload(self):
        snapshot = FundHoldingsSnapshot.objects.create(
            owner=self.account,
            name="CSV",
            as_of_date=datetime.date(2026, 3, 1),
        )
        csv_body = b"symbol,weight\nAAPL,0.55\nMSFT,0.45\n"
        request = self.factory.post(
            f"/api/v1/fund_holdings_snapshots/{snapshot.pk}/import_holdings",
            {
                "file": SimpleUploadedFile(
                    "holdings.csv",
                    csv_body,
                    content_type="text/csv",
                )
            },
            format="multipart",
        )
        self.authenticate(request)
        response = FundHoldingsSnapshotViewSet.as_view({"post": "import_holdings"})(
            request, pk=str(snapshot.pk)
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(2, len(response.data["holdings_rows"]))

    def test_import_holdings_replaces_existing_rows(self):
        snapshot = FundHoldingsSnapshot.objects.create(
            owner=self.account,
            name="Replace me",
            as_of_date=datetime.date(2026, 5, 1),
        )
        old_ticker = Ticker.objects.create(symbol="OLD", current_price=Decimal("1"))
        FundHoldingsSnapshotHolding.objects.create(
            snapshot=snapshot,
            ticker=old_ticker,
            weight=Decimal("1"),
        )
        request = self.factory.post(
            f"/api/v1/fund_holdings_snapshots/{snapshot.pk}/import_holdings",
            {"holdings": [{"symbol": "NEW1", "weight": "1"}]},
            format="json",
        )
        self.authenticate(request)
        response = FundHoldingsSnapshotViewSet.as_view({"post": "import_holdings"})(
            request, pk=str(snapshot.pk)
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, len(response.data["holdings_rows"]))
        self.assertEqual("NEW1", response.data["holdings_rows"][0]["symbol"])
        self.assertFalse(
            FundHoldingsSnapshotHolding.objects.filter(
                snapshot=snapshot,
                ticker__symbol="OLD",
            ).exists()
        )

    def test_cannot_retrieve_another_users_snapshot(self):
        other_snapshot = FundHoldingsSnapshot.objects.create(
            owner=self.other,
            name="Hidden",
            as_of_date=datetime.date(2026, 1, 1),
        )
        request = self.factory.get(
            f"/api/v1/fund_holdings_snapshots/{other_snapshot.pk}",
        )
        self.authenticate(request)
        response = FundHoldingsSnapshotViewSet.as_view({"get": "retrieve"})(
            request, pk=str(other_snapshot.pk)
        )
        self.assertEqual(404, response.status_code)

    def test_list_excludes_another_users_snapshots(self):
        FundHoldingsSnapshot.objects.create(
            owner=self.account,
            name="Mine",
            as_of_date=datetime.date(2026, 1, 2),
        )
        FundHoldingsSnapshot.objects.create(
            owner=self.other,
            name="Theirs",
            as_of_date=datetime.date(2026, 1, 3),
        )
        request = self.factory.get("/api/v1/fund_holdings_snapshots/")
        self.authenticate(request)
        response = FundHoldingsSnapshotViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        names = {row["name"] for row in response.data["results"]}
        self.assertEqual({"Mine"}, names)

    def test_create_rejects_overlong_symbol_and_leaves_no_snapshot(self):
        too_long = "A" * (TICKER_LENGTH + 1)
        before = FundHoldingsSnapshot.objects.count()
        request = self.factory.post(
            "/api/v1/fund_holdings_snapshots/",
            {
                "name": "Bad symbol",
                "as_of_date": "2026-06-01",
                "holdings": [{"symbol": too_long, "weight": "1"}],
            },
            format="json",
        )
        self.authenticate(request)
        response = FundHoldingsSnapshotViewSet.as_view({"post": "create"})(request)
        self.assertEqual(400, response.status_code)
        self.assertEqual(before, FundHoldingsSnapshot.objects.count())

    def test_import_rejects_overlong_symbol(self):
        snapshot = FundHoldingsSnapshot.objects.create(
            owner=self.account,
            name="Import bad",
            as_of_date=datetime.date(2026, 7, 1),
        )
        too_long = "B" * (TICKER_LENGTH + 1)
        request = self.factory.post(
            f"/api/v1/fund_holdings_snapshots/{snapshot.pk}/import_holdings",
            {"holdings": [{"symbol": too_long, "weight": "1"}]},
            format="json",
        )
        self.authenticate(request)
        response = FundHoldingsSnapshotViewSet.as_view({"post": "import_holdings"})(
            request, pk=str(snapshot.pk)
        )
        self.assertEqual(400, response.status_code)

    def test_cannot_import_another_users_snapshot(self):
        other_snapshot = FundHoldingsSnapshot.objects.create(
            owner=self.other,
            name="Hidden",
            as_of_date=datetime.date(2026, 1, 1),
        )
        request = self.factory.post(
            f"/api/v1/fund_holdings_snapshots/{other_snapshot.pk}/import_holdings",
            {"holdings": [{"symbol": "AAPL", "weight": "1"}]},
            format="json",
        )
        self.authenticate(request)
        response = FundHoldingsSnapshotViewSet.as_view({"post": "import_holdings"})(
            request, pk=str(other_snapshot.pk)
        )
        self.assertEqual(404, response.status_code)

    def test_external_snapshot_template_via_api_with_holdings(self):
        request = self.factory.post(
            "/api/v1/fund_holdings_snapshots/",
            {
                "name": "External",
                "as_of_date": "2026-04-01",
                "holdings": [
                    {"symbol": "AAPL", "weight": "0.6"},
                    {"symbol": "MSFT", "weight": "0.4"},
                ],
            },
            format="json",
        )
        self.authenticate(request)
        snap_response = FundHoldingsSnapshotViewSet.as_view({"post": "create"})(request)
        self.assertEqual(201, snap_response.status_code)
        snapshot_id = snap_response.data["id"]

        template_request = self.factory.post(
            "/api/v1/fund_templates/",
            {
                "name": "From ETF",
                "derived_fund": str(self.derived_fund.pk),
                "source_type": FundTemplate.SourceType.EXTERNAL_SNAPSHOT,
                "holdings_snapshot": snapshot_id,
            },
            format="json",
        )
        self.authenticate(template_request)
        template_response = FundTemplateViewSet.as_view({"post": "create"})(
            template_request
        )
        self.assertEqual(201, template_response.status_code)

        sync_request = self.factory.post(
            f"/api/v1/fund_templates/{template_response.data['id']}/sync_targets",
        )
        self.authenticate(sync_request)
        sync_response = FundTemplateViewSet.as_view({"post": "sync_targets"})(
            sync_request, pk=template_response.data["id"]
        )
        self.assertEqual(200, sync_response.status_code)
        self.derived_allocation.refresh_from_db()
        self.assertGreater(self.derived_allocation.target_shares, 0)
        msft_allocation = FundVersionAllocation.objects.get(
            version=self.derived_version,
            ticker__symbol="MSFT",
        )
        self.assertGreater(msft_allocation.target_shares, 0)
