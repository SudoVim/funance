import datetime
from decimal import Decimal
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from knox.models import AuthToken
from rest_framework.exceptions import ErrorDetail
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from tickers.models import Ticker

from .api import (
    HoldingAccountCashViewSet,
    HoldingAccountDocumentViewSet,
    HoldingAccountPositionViewSet,
    HoldingAccountViewSet,
)
from .models import (
    HoldingAccount,
    HoldingAccountCash,
    HoldingAccountDocument,
    HoldingAccountPosition,
)


class BaseHoldingAccountTestCase(TestCase):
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


class HoldingAccountsTestCase(BaseHoldingAccountTestCase):
    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()
        self.maxDiff = None

    def test_account_holdings_unauthed(self):
        request = self.factory.get("/api/v1/holding_accounts")
        response = HoldingAccountViewSet.as_view({"get": "list"})(request)
        self.assertEqual(401, response.status_code)
        self.assertEqual(
            {
                "detail": ErrorDetail(
                    "Authentication credentials were not provided.",
                    code="not_authenticated",
                ),
            },
            response.data,
        )

    def test_account_holdings_empty(self):
        request = self.factory.get("/api/v1/holding_accounts")
        force_authenticate(request, self.account, self.token)
        response = HoldingAccountViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(
            {
                "count": 0,
                "next": None,
                "previous": None,
                "results": [],
            },
            response.data,
        )

    def test_account_holdings_with_holding(self):
        ha = HoldingAccount.objects.create(
            owner=self.account,
            name="My Holding Account",
            currency=HoldingAccount.Currency.USD,
        )
        request = self.factory.get("/api/v1/holding_accounts")
        force_authenticate(request, self.account, self.token)
        response = HoldingAccountViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(
            {
                "count": 1,
                "next": None,
                "previous": None,
                "results": [
                    {
                        "id": str(ha.id),
                        "name": "My Holding Account",
                        "number": "",
                        "currency": "USD",
                        "portfolio": None,
                        "available_cash": "0.0000",
                        "created_at": response.data["results"][0]["created_at"],
                        "updated_at": response.data["results"][0]["updated_at"],
                    },
                ],
            },
            response.data,
        )

    def test_account_holdings_other_user(self):
        ha = HoldingAccount.objects.create(
            owner=self.account,
            name="My Holding Account",
            currency=HoldingAccount.Currency.USD,
        )
        other_account = Account.objects.create(
            username="SSteves",
            first_name="Steve",
            last_name="Steves",
            email="ssteves@example.com",
        )
        other_token, _ = AuthToken.objects.create(
            other_account, datetime.timedelta(hours=10)
        )
        request = self.factory.get("/api/v1/holding_accounts")
        force_authenticate(request, other_account, other_token)
        response = HoldingAccountViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(
            {
                "count": 0,
                "next": None,
                "previous": None,
                "results": [],
            },
            response.data,
        )

    def test_create(self):
        request = self.factory.post(
            "/api/v1/holding_accounts",
            {
                "name": "My New Account",
            },
        )
        force_authenticate(request, self.account, self.token)
        response = HoldingAccountViewSet.as_view({"post": "create"})(request)
        self.assertEqual(201, response.status_code)
        self.assertEqual(
            {
                "id": response.data["id"],
                "name": "My New Account",
                "number": "",
                "currency": "USD",
                "portfolio": None,
                "available_cash": "0.0000",
                "created_at": response.data["created_at"],
                "updated_at": response.data["updated_at"],
            },
            dict(response.data),
        )


class HoldingAccountTestCase(BaseHoldingAccountTestCase):
    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()
        self.maxDiff = None

        self.ha = HoldingAccount.objects.create(
            owner=self.account,
            name="My Holding Account",
            currency=HoldingAccount.Currency.USD,
        )

    def test_get_unauthed(self):
        request = self.factory.get(f"/api/v1/holding_accounts/{self.ha.pk}")
        response = HoldingAccountViewSet.as_view({"get": "retrieve"})(
            request, self.ha.pk
        )
        self.assertEqual(401, response.status_code)
        self.assertEqual(
            {
                "detail": ErrorDetail(
                    "Authentication credentials were not provided.",
                    code="not_authenticated",
                ),
            },
            response.data,
        )

    def test_get(self):
        request = self.factory.get(f"/api/v1/holding_accounts/{self.ha.pk}")
        force_authenticate(request, self.account, self.token)
        response = HoldingAccountViewSet.as_view({"get": "retrieve"})(
            request, pk=self.ha.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(
            {
                "id": str(self.ha.id),
                "name": "My Holding Account",
                "number": "",
                "currency": "USD",
                "portfolio": None,
                "available_cash": "0.0000",
                "created_at": response.data["created_at"],
                "updated_at": response.data["updated_at"],
            },
            response.data,
        )

    def test_update(self):
        request = self.factory.patch(
            f"/api/v1/holding_accounts/{self.ha.pk}",
            {
                "name": "New name",
            },
        )
        force_authenticate(request, self.account, self.token)
        response = HoldingAccountViewSet.as_view({"patch": "partial_update"})(
            request, pk=self.ha.pk
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(
            {
                "id": str(self.ha.id),
                "name": "New name",
                "number": "",
                "currency": "USD",
                "portfolio": None,
                "available_cash": "0.0000",
                "created_at": response.data["created_at"],
                "updated_at": response.data["updated_at"],
            },
            dict(response.data),
        )


class HoldingAccountWorkflowTestCase(BaseHoldingAccountTestCase):
    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()
        self.ha = HoldingAccount.objects.create(
            owner=self.account,
            name="Fidelity",
            number="111",
            currency=HoldingAccount.Currency.USD,
        )
        self.other = Account.objects.create(
            username="SSteves",
            first_name="Steve",
            last_name="Steves",
            email="ssteves@example.com",
        )
        self.other_token, _ = AuthToken.objects.create(
            self.other, datetime.timedelta(hours=10)
        )
        self.other_account = HoldingAccount.objects.create(
            owner=self.other,
            name="Other",
            number="222",
            currency=HoldingAccount.Currency.USD,
        )

    def authenticate(self, request, account=None, token=None):
        force_authenticate(
            request,
            account or self.account,
            token or self.token,
        )


class HoldingAccountDocumentAPITests(HoldingAccountWorkflowTestCase):
    def test_unauthed(self):
        request = self.factory.get("/api/v1/holding_account_documents")
        response = HoldingAccountDocumentViewSet.as_view({"get": "list"})(request)
        self.assertEqual(401, response.status_code)

    def test_upload_activity_csv(self):
        upload = SimpleUploadedFile(
            "stock-transactions-2026.csv",
            b"Run Date,Action,Symbol\n",
            content_type="text/csv",
        )
        request = self.factory.post(
            "/api/v1/holding_account_documents",
            {
                "holding_account": str(self.ha.pk),
                "document": upload,
                "document_type": HoldingAccountDocument.DocumentType.ACTIVITY,
                "order": 2,
            },
            format="multipart",
        )
        self.authenticate(request)
        response = HoldingAccountDocumentViewSet.as_view({"post": "create"})(request)
        self.assertEqual(201, response.status_code)
        self.assertEqual(str(self.ha.pk), response.data["holding_account"])
        self.assertEqual("activity", response.data["document_type"])
        self.assertEqual(2, response.data["order"])
        self.assertIn("stock-transactions-2026.csv", response.data["document"])
        self.assertEqual(1, self.ha.documents.count())

    def test_cannot_upload_to_another_users_account(self):
        upload = SimpleUploadedFile(
            "stock-transactions-2026.csv",
            b"Run Date,Action,Symbol\n",
            content_type="text/csv",
        )
        request = self.factory.post(
            "/api/v1/holding_account_documents",
            {
                "holding_account": str(self.other_account.pk),
                "document": upload,
            },
            format="multipart",
        )
        self.authenticate(request)
        response = HoldingAccountDocumentViewSet.as_view({"post": "create"})(request)
        self.assertEqual(400, response.status_code)
        self.assertIn("holding_account", response.data)
        self.assertEqual(0, HoldingAccountDocument.objects.count())

    def test_list_is_limited_to_the_requested_account(self):
        HoldingAccountDocument.objects.create(
            holding_account=self.ha,
            document="fidelity.csv",
            document_type=HoldingAccountDocument.DocumentType.ACTIVITY,
        )
        HoldingAccountDocument.objects.create(
            holding_account=self.other_account,
            document="other.csv",
        )
        request = self.factory.get(
            "/api/v1/holding_account_documents",
            {"holding_account": str(self.ha.pk)},
        )
        self.authenticate(request)
        response = HoldingAccountDocumentViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.data["count"])
        self.assertIn("fidelity.csv", response.data["results"][0]["document"])

    def test_invalid_account_filter(self):
        request = self.factory.get(
            "/api/v1/holding_account_documents",
            {"holding_account": "not-a-uuid"},
        )
        self.authenticate(request)
        response = HoldingAccountDocumentViewSet.as_view({"get": "list"})(request)
        self.assertEqual(400, response.status_code)
        self.assertIn("holding_account", response.data)


class HoldingAccountCashAPITests(HoldingAccountWorkflowTestCase):
    def test_create_and_update_total(self):
        request = self.factory.post(
            "/api/v1/holding_account_cash",
            {
                "holding_account": str(self.ha.pk),
                "name": "Core",
                "total": "1500.2500",
            },
        )
        self.authenticate(request)
        response = HoldingAccountCashViewSet.as_view({"post": "create"})(request)
        self.assertEqual(201, response.status_code)
        cash_id = response.data["id"]
        self.assertEqual("1500.2500", response.data["total"])

        request = self.factory.patch(
            f"/api/v1/holding_account_cash/{cash_id}",
            {"total": "1600.0000"},
        )
        self.authenticate(request)
        response = HoldingAccountCashViewSet.as_view({"patch": "partial_update"})(
            request, pk=cash_id
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual("1600.0000", response.data["total"])
        self.assertEqual(Decimal("1600.0000"), self.ha.available_cash)

    def test_cannot_edit_another_users_cash(self):
        cash = HoldingAccountCash.objects.create(
            holding_account=self.other_account,
            name="Core",
            total=Decimal("10"),
        )
        request = self.factory.patch(
            f"/api/v1/holding_account_cash/{cash.pk}",
            {"total": "99"},
        )
        self.authenticate(request)
        response = HoldingAccountCashViewSet.as_view({"patch": "partial_update"})(
            request, pk=cash.pk
        )
        self.assertEqual(404, response.status_code)
        cash.refresh_from_db()
        self.assertEqual(Decimal("10.0000"), cash.total)

    def test_list_hides_other_accounts(self):
        HoldingAccountCash.objects.create(
            holding_account=self.ha,
            name="Core",
            total=Decimal("10"),
        )
        HoldingAccountCash.objects.create(
            holding_account=self.other_account,
            name="Other",
            total=Decimal("20"),
        )
        request = self.factory.get(
            "/api/v1/holding_account_cash",
            {"holding_account": str(self.ha.pk)},
        )
        self.authenticate(request)
        response = HoldingAccountCashViewSet.as_view({"get": "list"})(request)
        self.assertEqual(1, response.data["count"])
        self.assertEqual("Core", response.data["results"][0]["name"])


class HoldingAccountPositionAPITests(HoldingAccountWorkflowTestCase):
    def test_open_positions_only(self):
        HoldingAccountPosition.objects.create(
            holding_account=self.ha,
            ticker_symbol="AAPL",
            quantity=Decimal("2"),
        )
        HoldingAccountPosition.objects.create(
            holding_account=self.ha,
            ticker_symbol="MSFT",
            quantity=Decimal("0"),
        )
        HoldingAccountPosition.objects.create(
            holding_account=self.other_account,
            ticker_symbol="AAPL",
            quantity=Decimal("9"),
        )
        request = self.factory.get(
            "/api/v1/holding_account_positions",
            {"holding_account": str(self.ha.pk), "open": "true"},
        )
        self.authenticate(request)
        response = HoldingAccountPositionViewSet.as_view({"get": "list"})(request)
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.data["count"])
        self.assertEqual("AAPL", response.data["results"][0]["ticker_symbol"])
        self.assertEqual("2.00000000", response.data["results"][0]["quantity"])


class HoldingAccountActionAPITests(HoldingAccountWorkflowTestCase):
    @patch("holdings.api.parse_and_sync_positions")
    def test_parse_positions_queues_the_account(self, job):
        job.delay.return_value.id = "parse-job"
        request = self.factory.post(
            f"/api/v1/holding_accounts/{self.ha.pk}/parse_positions"
        )
        self.authenticate(request)
        response = HoldingAccountViewSet.as_view({"post": "parse_positions"})(
            request, pk=self.ha.pk
        )
        self.assertEqual(202, response.status_code)
        self.assertEqual(
            {"detail": "queued", "job_id": "parse-job"},
            response.data,
        )
        job.delay.assert_called_once_with(self.ha)

    def test_parse_positions_rejects_another_users_account(self):
        request = self.factory.post(
            f"/api/v1/holding_accounts/{self.other_account.pk}/parse_positions"
        )
        self.authenticate(request)
        response = HoldingAccountViewSet.as_view({"post": "parse_positions"})(
            request, pk=self.other_account.pk
        )
        self.assertEqual(404, response.status_code)

    @patch("holdings.api.query_daily")
    @patch("holdings.api.query_info")
    def test_update_tickers_queues_held_symbols(self, query_info, query_daily):
        ticker = Ticker.objects.create(symbol="AAPL", current_price=Decimal("10"))
        HoldingAccountPosition.objects.create(
            holding_account=self.ha,
            ticker_symbol="AAPL",
            ticker=ticker,
            quantity=Decimal("1"),
        )
        request = self.factory.post(
            f"/api/v1/holding_accounts/{self.ha.pk}/update_tickers"
        )
        self.authenticate(request)
        response = HoldingAccountViewSet.as_view({"post": "update_tickers"})(
            request, pk=self.ha.pk
        )
        self.assertEqual(202, response.status_code)
        self.assertEqual({"detail": "queued", "tickers": 1}, response.data)
        query_info.delay.assert_called_once_with(ticker)
        query_daily.delay.assert_called_once_with(ticker)
