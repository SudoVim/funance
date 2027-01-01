import datetime
from decimal import Decimal

from django.test import TestCase
from knox.models import AuthToken
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from funds.api import PortfolioViewSet
from funds.models import Fund, FundVersion, FundVersionAllocation
from funds.portfolio.available_interest import portfolio_interest, ticker_interest
from funds.portfolio.models import Portfolio
from holdings.models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountPosition,
)
from tickers.models import Ticker


class AvailableInterestTests(TestCase):
    def setUp(self) -> None:
        self.account = Account.objects.create(username="interest")
        self.token, _ = AuthToken.objects.create(
            self.account, datetime.timedelta(hours=10)
        )
        self.factory = APIRequestFactory()
        self.portfolio = Portfolio.objects.create(owner=self.account, name="Main")
        self.holding_account = HoldingAccount.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Fidelity",
            number="1",
        )
        self.ticker = Ticker.objects.create(symbol="AAPL", current_price=Decimal("10"))
        self.other_ticker = Ticker.objects.create(
            symbol="MSFT", current_price=Decimal("20")
        )
        self.position = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=self.ticker,
            ticker_symbol="AAPL",
            quantity=Decimal("10"),
            cost_basis=Decimal("80"),
        )
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=datetime.date(2025, 1, 1),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("10"),
            price=Decimal("8"),
            remaining_quantity=Decimal("10"),
            has_remaining_quantity=True,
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
        )
        FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker=self.ticker,
            shares=100,
        )
        FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker=self.other_ticker,
            shares=50,
        )
        self.fund.active_version = self.fund_version  # pyright: ignore[reportAttributeAccessIssue]
        self.fund.save(update_fields=["active_version"])

    def test_portfolio_interest_includes_per_ticker_rates(self) -> None:
        payload = portfolio_interest(self.portfolio)
        fund_row = payload["funds"][0]
        assert isinstance(fund_row, dict)
        tickers = fund_row["tickers"]
        assert isinstance(tickers, list)
        self.assertEqual(2, len(tickers))
        symbols = [row["symbol"] for row in tickers]
        self.assertEqual(["AAPL", "MSFT"], symbols)
        aapl = next(row for row in tickers if row["symbol"] == "AAPL")
        msft = next(row for row in tickers if row["symbol"] == "MSFT")
        self.assertIsNotNone(aapl["available_interest"])
        self.assertIsNone(msft["available_interest"])

    def test_ticker_interest_matches_batched_row(self) -> None:
        payload = portfolio_interest(self.portfolio)
        fund_row = payload["funds"][0]
        assert isinstance(fund_row, dict)
        tickers = fund_row["tickers"]
        assert isinstance(tickers, list)
        for symbol in ("AAPL", "MSFT"):
            batched = next(row for row in tickers if row["symbol"] == symbol)
            single = ticker_interest(self.portfolio, str(self.fund.pk), symbol)
            self.assertIsNotNone(single)
            self.assertEqual(
                batched["available_interest"],
                single["available_interest"],
            )

    def test_fund_without_active_version_returns_empty_tickers(self) -> None:
        idle = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Idle",
        )
        payload = portfolio_interest(self.portfolio)
        funds_by_id = {str(row["id"]): row for row in payload["funds"]}
        idle_row = funds_by_id[str(idle.pk)]
        self.assertEqual([], idle_row["tickers"])

    def test_api_available_interest_returns_ticker_breakdown(self) -> None:
        request = self.factory.get(
            f"/api/v1/portfolios/{self.portfolio.pk}/available_interest/"
        )
        force_authenticate(request, self.account, self.token)
        response = PortfolioViewSet.as_view({"get": "available_interest"})(
            request, pk=str(self.portfolio.pk)
        )
        self.assertEqual(200, response.status_code)
        fund_row = response.data["funds"][0]
        self.assertIn("tickers", fund_row)
        self.assertEqual(2, len(fund_row["tickers"]))
        symbols = [row["symbol"] for row in fund_row["tickers"]]
        self.assertEqual(["AAPL", "MSFT"], symbols)
        by_symbol = {
            row["symbol"]: row["available_interest"] for row in fund_row["tickers"]
        }
        self.assertIsNotNone(by_symbol["AAPL"])
        self.assertIsNone(by_symbol["MSFT"])
