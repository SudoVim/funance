import datetime
from decimal import Decimal

from django.test import TestCase
from knox.models import AuthToken
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from funds.api import FundVersionViewSet
from funds.models import Fund, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio, PortfolioVersion
from funds.version_actions import apply_version_actions
from holdings.models import HoldingAccount, HoldingAccountPosition
from tickers.models import Ticker


class PreviewVersionActionsTests(TestCase):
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
        self.fund_version = self._fund_with_plan()

    def authenticate(self, request, account=None, token=None):
        force_authenticate(
            request,
            account or self.account,
            token or self.token,
        )

    def _fund_with_plan(self) -> FundVersion:
        portfolio = Portfolio.objects.create(owner=self.account, name="Main")
        holding_account = HoldingAccount.objects.create(
            owner=self.account,
            portfolio=portfolio,
            name="Fidelity",
            number="111",
        )
        portfolio_version = PortfolioVersion.objects.create(
            portfolio=portfolio,
            active=True,
            shares=10000,
            start_cash=Decimal("0"),
            start_value=Decimal("10000"),
        )
        fund = Fund.objects.create(
            owner=self.account, portfolio=portfolio, name="Dividends"
        )
        fund_version = FundVersion.objects.create(
            fund=fund,
            portfolio_version=portfolio_version,
            active=True,
            portfolio_shares=5000,
            shares=1000,
            version_action=FundVersion.VersionAction.HOLD,
        )
        fund.active_version = fund_version
        fund.save(update_fields=["active_version"])

        positions = {
            "BUY": Decimal("100"),
            "BIG": Decimal("300"),
            "SMALL": Decimal("100"),
        }
        for symbol, quantity in positions.items():
            ticker = Ticker.objects.create(symbol=symbol, current_price=Decimal("10"))
            HoldingAccountPosition.objects.create(
                holding_account=holding_account,
                ticker_symbol=symbol,
                ticker=ticker,
                quantity=quantity,
            )

        FundVersionAllocation.objects.create(
            version=fund_version,
            ticker_id="BUY",
            shares=900,
            version_action=FundVersionAllocation.VersionAction.BUY,
            modify_shares=10,
        )
        FundVersionAllocation.objects.create(
            version=fund_version,
            ticker_id="BIG",
            shares=50,
            version_action=FundVersionAllocation.VersionAction.FLOAT,
        )
        FundVersionAllocation.objects.create(
            version=fund_version,
            ticker_id="SMALL",
            shares=50,
            version_action=FundVersionAllocation.VersionAction.FLOAT,
        )
        return fund_version

    def _preview(self, body=None, fund_version=None):
        fund_version = fund_version or self.fund_version
        request = self.factory.post(
            f"/api/v1/fund_versions/{fund_version.pk}/preview_version_actions",
            body or {},
            format="json",
        )
        self.authenticate(request)
        return FundVersionViewSet.as_view({"post": "preview_version_actions"})(
            request, pk=fund_version.pk
        )

    def _applied_budget_payload(self, fund_version: FundVersion) -> dict:
        apply_version_actions(fund_version)
        fund_version = (
            FundVersion.objects.select_related(
                "fund",
                "portfolio_version",
                "portfolio_version__portfolio",
            )
            .prefetch_related(
                "allocations",
                "allocations__ticker",
                "fund__portfolio__holding_accounts__positions",
            )
            .get(pk=fund_version.pk)
        )
        allocations = []
        for allocation in sorted(
            fund_version.allocations.all(), key=lambda row: row.ticker.symbol
        ):
            allocations.append(
                {
                    "id": str(allocation.pk),
                    "ticker": allocation.ticker.symbol,
                    "budget": f"{allocation.budget:.8f}",
                    "budget_delta": f"{allocation.budget_delta:.8f}",
                    "budget_delta_shares": f"{allocation.budget_delta_shares:.2f}",
                }
            )
        return {
            "id": str(fund_version.pk),
            "budget": f"{fund_version.budget:.8f}",
            "budget_delta": f"{fund_version.budget_delta:.8f}",
            "allocations": allocations,
        }

    def _db_snapshot(self, fund_version: FundVersion) -> tuple:
        fund_version.refresh_from_db()
        allocations = tuple(
            (
                row.pk,
                row.shares,
                row.version_action,
                row.modify_shares,
                row.updated_at,
            )
            for row in fund_version.allocations.order_by("ticker_id")
        )
        return (
            fund_version.portfolio_shares,
            fund_version.shares,
            fund_version.version_action,
            fund_version.modify_shares,
            fund_version.updated_at,
            allocations,
            FundVersion.objects.count(),
            FundVersionAllocation.objects.count(),
        )

    def test_preview_matches_apply(self):
        response = self._preview()
        self.assertEqual(200, response.status_code)

        applied = self._applied_budget_payload(self.fund_version)
        self.assertEqual(applied, response.data)
        self.assertEqual("5100.00000000", response.data["budget"])

    def test_preview_leaves_the_database_unchanged(self):
        before = self._db_snapshot(self.fund_version)
        allocation = self.fund_version.allocations.get(ticker_id="BUY")
        response = self._preview(
            {
                "allocations": [
                    {
                        "id": str(allocation.pk),
                        "version_action": FundVersionAllocation.VersionAction.HOLD,
                        "modify_shares": 0,
                    }
                ]
            }
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(before, self._db_snapshot(self.fund_version))

    def test_other_owner_cannot_preview(self):
        other_token, _ = AuthToken.objects.create(
            self.other, datetime.timedelta(hours=10)
        )
        request = self.factory.post(
            f"/api/v1/fund_versions/{self.fund_version.pk}/preview_version_actions",
            {},
            format="json",
        )
        self.authenticate(request, self.other, other_token)
        response = FundVersionViewSet.as_view({"post": "preview_version_actions"})(
            request, pk=self.fund_version.pk
        )
        self.assertEqual(404, response.status_code)

    def test_closed_fund_version_is_rejected(self):
        self.fund_version.active = False
        self.fund_version.save(update_fields=["active"])
        before = self._db_snapshot(self.fund_version)
        response = self._preview()
        self.assertEqual(400, response.status_code)
        self.assertEqual(
            "Cannot preview version actions on a closed fund version.",
            response.data["detail"],
        )
        self.assertEqual(before, self._db_snapshot(self.fund_version))

    def test_proposed_unsaved_row_actions_are_honored(self):
        buy = self.fund_version.allocations.get(ticker_id="BUY")
        buy.version_action = FundVersionAllocation.VersionAction.FLOAT
        buy.modify_shares = 0
        buy.save(update_fields=["version_action", "modify_shares"])

        saved_preview = self._preview()
        self.assertEqual(200, saved_preview.status_code)
        self.assertEqual("5000.00000000", saved_preview.data["budget"])

        proposed = self._preview(
            {
                "allocations": [
                    {
                        "id": str(buy.pk),
                        "version_action": FundVersionAllocation.VersionAction.BUY,
                        "modify_shares": 10,
                    }
                ]
            }
        )
        self.assertEqual(200, proposed.status_code)
        self.assertEqual("5100.00000000", proposed.data["budget"])
        self.assertNotEqual(saved_preview.data, proposed.data)

        buy.refresh_from_db()
        self.assertEqual(FundVersionAllocation.VersionAction.FLOAT, buy.version_action)
        self.assertEqual(0, buy.modify_shares)

        buy.version_action = FundVersionAllocation.VersionAction.BUY
        buy.modify_shares = 10
        buy.save(update_fields=["version_action", "modify_shares"])
        applied = self._applied_budget_payload(self.fund_version)
        self.assertEqual(applied, proposed.data)
