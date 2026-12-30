from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from accounts.models import Account
from funds.models import Fund, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio, PortfolioVersion
from funds.portfolio.portfolio import create_new_versions
from funds.previous_confidence import previous_confidence_index_for_fund_versions
from holdings.models import HoldingAccount, HoldingAccountPosition
from tickers.models import Ticker


class PreviousConfidenceIndexTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(username="idx", email="i@example.com")
        self.portfolio = Portfolio.objects.create(owner=self.account, name="P")
        self.holding_account = HoldingAccount.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Broker",
            number="1",
        )
        self.fund = Fund.objects.create(
            owner=self.account, portfolio=self.portfolio, name="F"
        )
        self.ticker = Ticker.objects.create(symbol="AAPL", current_price=Decimal("10"))
        HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=self.ticker,
            ticker_symbol="AAPL",
            quantity=Decimal("10"),
            cost_basis=Decimal("100"),
        )
        self.parent_pv = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=True,
            shares=10000,
        )
        self.parent_fv = FundVersion.objects.create(
            fund=self.fund,
            portfolio_version=self.parent_pv,
            active=True,
            shares=1000,
        )
        self.fund.active_version = self.parent_fv
        self.fund.save(update_fields=["active_version"])
        self.parent_allocation = FundVersionAllocation.objects.create(
            version=self.parent_fv,
            ticker=self.ticker,
            shares=100,
            weekly_confidence=20,
            monthly_confidence=40,
            quarterly_confidence=60,
        )
        self.portfolio.active_version = self.parent_pv
        self.portfolio.save(update_fields=["active_version"])

    @patch("funds.portfolio.portfolio.write_version_summary.delay")
    def test_resolves_parent_via_portfolio_version_parent_chain(self, delay):
        _ = delay
        child_pv = create_new_versions(self.portfolio)
        child_fv = child_pv.fund_versions.get(fund=self.fund)
        index = previous_confidence_index_for_fund_versions([child_fv])

        self.assertEqual(
            self.parent_fv.confidence_percentage,
            index.previous_fund_confidence(child_fv),
        )
        child_allocation = child_fv.allocations.get(ticker=self.ticker)
        self.assertEqual(
            self.parent_allocation.position_confidence_percentage,
            index.previous_position_confidence(child_allocation),
        )

    def test_null_when_no_parent_portfolio_version(self):
        index = previous_confidence_index_for_fund_versions([self.parent_fv])
        self.assertIsNone(index.previous_fund_confidence(self.parent_fv))
