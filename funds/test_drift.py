import datetime
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from knox.models import AuthToken
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from funds.api import PortfolioViewSet
from funds.drift import _breach, portfolio_drift
from funds.fund_templates import sync_fund_template_targets
from funds.models import Fund, FundTemplate, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio, PortfolioVersion
from holdings.models import HoldingAccount, HoldingAccountPosition
from tickers.models import Ticker

_DRIFT_QUERY_CEILING = 22


class DriftFixture(TestCase):
    def setUp(self):
        self.account = Account.objects.create(
            username="drift-user",
            first_name="D",
            last_name="U",
            email="drift@example.com",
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
        self.portfolio = Portfolio.objects.create(
            owner=self.account,
            name="Main",
            shares=10000,
        )
        self.holding_account = HoldingAccount.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Fidelity",
            number="111",
        )
        self.portfolio_version = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=True,
            shares=10000,
            start_cash=Decimal("0"),
            start_value=Decimal("10000"),
        )
        self.portfolio.active_version = self.portfolio_version
        self.portfolio.save(update_fields=["active_version"])

    def authenticate(self, request, account=None, token=None):
        force_authenticate(
            request,
            account or self.account,
            token or self.token,
        )

    def add_fund(
        self,
        name: str,
        *,
        portfolio_shares: int = 5000,
        shares: int = 1000,
    ) -> tuple[Fund, FundVersion]:
        fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name=name,
        )
        version = FundVersion.objects.create(
            fund=fund,
            active=True,
            portfolio_shares=portfolio_shares,
            shares=shares,
            portfolio_version=self.portfolio_version,
        )
        fund.active_version = version
        fund.save(update_fields=["active_version"])
        return fund, version

    def add_allocation(
        self,
        version: FundVersion,
        symbol: str,
        shares: int,
        price: Decimal,
        *,
        target_shares: int | None = None,
    ) -> FundVersionAllocation:
        ticker, _ = Ticker.objects.get_or_create(
            symbol=symbol,
            defaults={"current_price": price},
        )
        if ticker.current_price != price:
            ticker.current_price = price
            ticker.save(update_fields=["current_price"])
        return FundVersionAllocation.objects.create(
            version=version,
            ticker=ticker,
            shares=shares,
            target_shares=target_shares if target_shares is not None else 0,
        )

    def add_position(self, symbol: str, quantity: Decimal) -> None:
        ticker = Ticker.objects.get(symbol=symbol)
        HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=ticker,
            ticker_symbol=symbol,
            quantity=quantity,
            cost_basis=Decimal("1"),
        )

    def drift_get(self, **params: str) -> object:
        request = self.factory.get(
            f"/api/v1/portfolios/{self.portfolio.pk}/drift/",
            params,
        )
        self.authenticate(request)
        return PortfolioViewSet.as_view({"get": "drift"})(request, pk=self.portfolio.pk)


class DriftMultiFundRollupTests(DriftFixture):
    def test_rolls_up_same_ticker_planning_and_holding_weights(self):
        fund_a, version_a = self.add_fund("Core", portfolio_shares=5000)
        fund_b, version_b = self.add_fund("Satellite", portfolio_shares=5000)
        self.add_allocation(version_a, "AAPL", 500, Decimal("100"))
        self.add_allocation(version_b, "AAPL", 250, Decimal("100"))
        self.add_allocation(version_a, "MSFT", 500, Decimal("50"))
        self.add_position("AAPL", Decimal("30"))
        self.add_position("MSFT", Decimal("10"))

        payload = portfolio_drift(
            self.portfolio,
            as_of=datetime.date(2026, 1, 5),
        )
        by_ticker = {row["ticker"]: row for row in payload["tickers"]}
        aapl = by_ticker["AAPL"]
        msft = by_ticker["MSFT"]

        # Fund A gives AAPL 2500 and MSFT 2500; fund B adds AAPL 1250.
        self.assertEqual("0.60000000", aapl["planning_weight"])
        self.assertEqual("0.40000000", msft["planning_weight"])
        # Holdings: AAPL 3000, MSFT 500 → 3000/3500 and 500/3500.
        self.assertEqual("0.85714286", aapl["holding_weight"])
        self.assertEqual("0.14285714", msft["holding_weight"])
        self.assertIsNone(aapl["template_weight"])
        self.assertEqual("0.25714286", aapl["holdings_vs_planning"])

    def test_query_count_stays_bounded(self):
        fund, version = self.add_fund("Growth")
        for index in range(12):
            symbol = f"T{index}"
            self.add_allocation(version, symbol, 40, Decimal("10"))
            self.add_position(symbol, Decimal("1"))

        def call_drift() -> int:
            request = self.factory.get(f"/api/v1/portfolios/{self.portfolio.pk}/drift/")
            self.authenticate(request)
            with CaptureQueriesContext(connection) as captured:
                response = PortfolioViewSet.as_view({"get": "drift"})(
                    request, pk=self.portfolio.pk
                )
            self.assertEqual(200, response.status_code)
            return len(captured)

        first = call_drift()
        for index in range(12, 24):
            symbol = f"T{index}"
            self.add_allocation(version, symbol, 40, Decimal("10"))
            self.add_position(symbol, Decimal("1"))
        second = call_drift()
        self.assertEqual(first, second)
        self.assertLessEqual(first, _DRIFT_QUERY_CEILING)


class DriftTemplateWeightTests(DriftFixture):
    def setUp(self):
        super().setUp()
        self.source_fund, self.source_version = self.add_fund(
            "Source", portfolio_shares=2000
        )
        self.derived_fund, self.derived_version = self.add_fund(
            "Derived", portfolio_shares=8000
        )
        self.add_allocation(self.source_version, "AAPL", 1000, Decimal("100"))
        inactive_version = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=False,
            shares=10000,
            start_cash=Decimal("0"),
            start_value=Decimal("10000"),
        )
        self.source_version.portfolio_version = inactive_version
        self.source_version.save(update_fields=["portfolio_version"])

    def test_template_weight_null_without_template_link(self):
        self.add_allocation(self.derived_version, "AAPL", 400, Decimal("100"))
        payload = portfolio_drift(
            self.portfolio,
            as_of=datetime.date(2026, 1, 5),
        )
        row = payload["tickers"][0]
        self.assertEqual("AAPL", row["ticker"])
        self.assertIsNone(row["template_weight"])
        self.assertIsNone(row["planning_vs_template"])

    def test_template_weight_when_template_linked(self):
        self.add_allocation(self.derived_version, "AAPL", 400, Decimal("100"))
        FundTemplate.objects.create(
            owner=self.account,
            name="Derived mirror",
            derived_fund=self.derived_fund,
            source_type=FundTemplate.SourceType.INTERNAL_FUND,
            source_fund=self.source_fund,
        )
        sync_fund_template_targets(self.derived_fund.template)
        self.derived_version.refresh_from_db()
        allocation = self.derived_version.allocations.get(ticker__symbol="AAPL")
        self.assertGreater(allocation.target_shares, 0)

        response = self.drift_get(basis="planning_vs_template", absolute_band_pct="1")
        self.assertEqual(200, response.status_code)
        row = response.data["tickers"][0]
        self.assertIsNotNone(row["template_weight"])
        self.assertIsNotNone(row["planning_vs_template"])
        self.assertIsNotNone(row["planning_vs_template_breach"])
        template = Decimal(row["template_weight"])
        planning = Decimal(row["planning_weight"])
        self.assertEqual(row["planning_vs_template"], f"{planning - template:.8f}")


class DriftApiValidationTests(DriftFixture):
    def test_invalid_basis_returns_400(self):
        response = self.drift_get(basis="invalid")
        self.assertEqual(400, response.status_code)

    def test_invalid_absolute_band_pct_returns_400(self):
        response = self.drift_get(absolute_band_pct="-1")
        self.assertEqual(400, response.status_code)
        response = self.drift_get(absolute_band_pct="not-a-number")
        self.assertEqual(400, response.status_code)

    def test_invalid_as_of_returns_400(self):
        response = self.drift_get(as_of="not-a-date")
        self.assertEqual(400, response.status_code)

    def test_unauthenticated_returns_401(self):
        request = self.factory.get(f"/api/v1/portfolios/{self.portfolio.pk}/drift/")
        response = PortfolioViewSet.as_view({"get": "drift"})(
            request, pk=self.portfolio.pk
        )
        self.assertEqual(401, response.status_code)

    def test_empty_active_version_returns_empty_tickers(self):
        self.portfolio.active_version = None
        self.portfolio.save(update_fields=["active_version"])
        response = self.drift_get()
        self.assertEqual(200, response.status_code)
        self.assertIsNone(response.data["portfolio_version_id"])
        self.assertEqual([], response.data["tickers"])

    def test_breach_uses_strict_greater_than_band(self):
        band = Decimal("0.05")
        self.assertFalse(_breach(band, band))
        self.assertFalse(_breach(-band, band))
        self.assertTrue(_breach(band + Decimal("0.00000001"), band))
        fund_a, version_a = self.add_fund("Core", portfolio_shares=5000)
        fund_b, version_b = self.add_fund("Satellite", portfolio_shares=5000)
        self.add_allocation(version_a, "AAPL", 500, Decimal("100"))
        self.add_allocation(version_b, "AAPL", 250, Decimal("100"))
        self.add_allocation(version_a, "MSFT", 500, Decimal("50"))
        self.add_position("AAPL", Decimal("30"))
        self.add_position("MSFT", Decimal("10"))
        anchor = datetime.date(2026, 1, 5)
        payload = portfolio_drift(
            self.portfolio,
            absolute_band_pct=Decimal("25.714286"),
            as_of=anchor,
        )
        aapl = next(row for row in payload["tickers"] if row["ticker"] == "AAPL")
        self.assertEqual("0.25714286", aapl["holdings_vs_planning"])
        self.assertFalse(aapl["holdings_vs_planning_breach"])
        payload_tight = portfolio_drift(
            self.portfolio,
            absolute_band_pct=Decimal("25.714285"),
            as_of=anchor,
        )
        aapl_tight = next(
            row for row in payload_tight["tickers"] if row["ticker"] == "AAPL"
        )
        self.assertTrue(aapl_tight["holdings_vs_planning_breach"])

    def test_other_owners_portfolio_returns_404(self):
        hidden = Portfolio.objects.create(owner=self.other, name="Hidden")
        request = self.factory.get(f"/api/v1/portfolios/{hidden.pk}/drift/")
        self.authenticate(request)
        response = PortfolioViewSet.as_view({"get": "drift"})(request, pk=hidden.pk)
        self.assertEqual(404, response.status_code)
