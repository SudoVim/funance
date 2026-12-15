from decimal import Decimal

from django.test import TestCase

from accounts.models import Account
from funds.models import Fund, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio, PortfolioVersion
from funds.version_actions import apply_version_actions
from holdings.models import HoldingAccount, HoldingAccountPosition
from tickers.models import Ticker


class ApplyVersionActionsTests(TestCase):
    def test_sell_remove_ignores_stale_fund_shares(self):
        account = Account.objects.create(
            username="GGreggs",
            first_name="Greg",
            last_name="Greggs",
            email="ggreggs@example.com",
        )
        portfolio = Portfolio.objects.create(owner=account, name="Main")
        holding_account = HoldingAccount.objects.create(
            owner=account,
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
        fund = Fund.objects.create(owner=account, portfolio=portfolio, name="Dividends")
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

        sell = Ticker.objects.create(symbol="SELL", current_price=Decimal("10"))
        big = Ticker.objects.create(symbol="BIG", current_price=Decimal("10"))
        small = Ticker.objects.create(symbol="SMALL", current_price=Decimal("10"))
        HoldingAccountPosition.objects.create(
            holding_account=holding_account,
            ticker_symbol="SELL",
            ticker=sell,
            quantity=Decimal("100"),
        )
        HoldingAccountPosition.objects.create(
            holding_account=holding_account,
            ticker_symbol="BIG",
            ticker=big,
            quantity=Decimal("300"),
        )
        HoldingAccountPosition.objects.create(
            holding_account=holding_account,
            ticker_symbol="SMALL",
            ticker=small,
            quantity=Decimal("100"),
        )
        # Inverted from the positions on purpose. SELL is the whole book of
        # fund shares and the larger position is the small slice.
        FundVersionAllocation.objects.create(
            version=fund_version,
            ticker=sell,
            shares=0,
            version_action=FundVersionAllocation.VersionAction.SELL_REMOVE_SHARES,
            modify_shares=10,
        )
        FundVersionAllocation.objects.create(
            version=fund_version,
            ticker=big,
            shares=100,
            version_action=FundVersionAllocation.VersionAction.FLOAT,
        )
        FundVersionAllocation.objects.create(
            version=fund_version,
            ticker=small,
            shares=900,
            version_action=FundVersionAllocation.VersionAction.FLOAT,
        )

        apply_version_actions(fund_version)

        fund_version.refresh_from_db()
        shares = {
            row.ticker_id: row.shares
            for row in fund_version.allocations.order_by("ticker_id")
        }
        # 10 shares at $10 is $100, and one portfolio share is $1.
        self.assertEqual(4900, fund_version.portfolio_shares)
        # Remaining position is 90 shares, $900 of a $4,900 budget.
        self.assertEqual(184, shares["SELL"])
        # The leftover pool follows position value, 3:1, not the stored 100:900.
        self.assertEqual(612, shares["BIG"])
        self.assertEqual(204, shares["SMALL"])
