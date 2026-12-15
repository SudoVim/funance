from decimal import Decimal

from django.test import TestCase

from accounts.models import Account
from funds.models import Fund, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio, PortfolioVersion
from funds.version_actions import apply_version_actions
from holdings.models import HoldingAccount, HoldingAccountPosition
from tickers.models import Ticker


class ApplyVersionActionsTests(TestCase):
    def _fund_with_positions(
        self,
        *,
        portfolio_shares: int,
        positions: dict[str, Decimal],
        price: Decimal = Decimal("10"),
    ) -> FundVersion:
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
            portfolio_shares=portfolio_shares,
            shares=1000,
            version_action=FundVersion.VersionAction.HOLD,
        )
        fund.active_version = fund_version
        fund.save(update_fields=["active_version"])

        for symbol, quantity in positions.items():
            ticker = Ticker.objects.create(symbol=symbol, current_price=price)
            HoldingAccountPosition.objects.create(
                holding_account=holding_account,
                ticker_symbol=symbol,
                ticker=ticker,
                quantity=quantity,
            )
        return fund_version

    def _allocation_shares(self, fund_version: FundVersion) -> dict[str, int]:
        return {
            row.ticker_id: row.shares
            for row in fund_version.allocations.order_by("ticker_id")
        }

    def test_sell_remove_ignores_stale_fund_shares(self):
        fund_version = self._fund_with_positions(
            portfolio_shares=5000,
            positions={
                "SELL": Decimal("100"),
                "BIG": Decimal("300"),
                "SMALL": Decimal("100"),
            },
        )
        # Inverted from the positions on purpose. SELL is the whole book of
        # fund shares and the larger position is the small slice.
        FundVersionAllocation.objects.create(
            version=fund_version,
            ticker_id="SELL",
            shares=0,
            version_action=FundVersionAllocation.VersionAction.SELL_REMOVE_SHARES,
            modify_shares=10,
        )
        FundVersionAllocation.objects.create(
            version=fund_version,
            ticker_id="BIG",
            shares=100,
            version_action=FundVersionAllocation.VersionAction.FLOAT,
        )
        FundVersionAllocation.objects.create(
            version=fund_version,
            ticker_id="SMALL",
            shares=900,
            version_action=FundVersionAllocation.VersionAction.FLOAT,
        )

        apply_version_actions(fund_version)

        fund_version.refresh_from_db()
        shares = self._allocation_shares(fund_version)
        # 10 shares at $10 is $100, and one portfolio share is $1.
        self.assertEqual(4900, fund_version.portfolio_shares)
        # Remaining position is 90 shares, $900 of a $4,900 budget.
        self.assertEqual(184, shares["SELL"])
        # The leftover pool follows position value, 3:1, not the stored 100:900.
        self.assertEqual(612, shares["BIG"])
        self.assertEqual(204, shares["SMALL"])
        self.assertEqual(1000, sum(shares.values()))

    def test_buy_ignores_stale_fund_shares(self):
        fund_version = self._fund_with_positions(
            portfolio_shares=5000,
            positions={
                "BUY": Decimal("100"),
                "BIG": Decimal("300"),
                "SMALL": Decimal("100"),
            },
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

        apply_version_actions(fund_version)

        fund_version.refresh_from_db()
        shares = self._allocation_shares(fund_version)
        # Budget matches positions, so aligned gap is 0. 10 shares at $10.
        self.assertEqual(5100, fund_version.portfolio_shares)
        # Bought position is 110 shares, $1,100 of a $5,100 budget.
        self.assertEqual(216, shares["BUY"])
        self.assertEqual(588, shares["BIG"])
        self.assertEqual(196, shares["SMALL"])
        self.assertEqual(1000, sum(shares.values()))

    def test_sell_remove_folds_budget_position_gap(self):
        # Fund budget $4,000 against $5,000 of positions. Selling folds that
        # overweight into the portfolio-share change, not just the trade.
        fund_version = self._fund_with_positions(
            portfolio_shares=4000,
            positions={
                "SELL": Decimal("100"),
                "KEEP": Decimal("400"),
            },
        )
        FundVersionAllocation.objects.create(
            version=fund_version,
            ticker_id="SELL",
            shares=200,
            version_action=FundVersionAllocation.VersionAction.SELL_REMOVE_SHARES,
            modify_shares=10,
        )
        FundVersionAllocation.objects.create(
            version=fund_version,
            ticker_id="KEEP",
            shares=800,
            version_action=FundVersionAllocation.VersionAction.FLOAT,
        )

        apply_version_actions(fund_version)

        fund_version.refresh_from_db()
        shares = self._allocation_shares(fund_version)
        # Aligned gap for SELL is -20 brokerage shares; sale adds another -10.
        # $300 / $1 per portfolio share → 3700, not 3900 from the trade alone.
        self.assertEqual(3700, fund_version.portfolio_shares)
        self.assertEqual(243, shares["SELL"])
        self.assertEqual(757, shares["KEEP"])
        self.assertEqual(1000, sum(shares.values()))

    def test_float_pool_absorbs_rounding_residue(self):
        fund_version = self._fund_with_positions(
            portfolio_shares=5000,
            positions={
                "A": Decimal("100"),
                "B": Decimal("100"),
                "C": Decimal("100"),
            },
        )
        for symbol in ("A", "B", "C"):
            FundVersionAllocation.objects.create(
                version=fund_version,
                ticker_id=symbol,
                shares=0,
                version_action=FundVersionAllocation.VersionAction.FLOAT,
            )

        apply_version_actions(fund_version)

        shares = self._allocation_shares(fund_version)
        self.assertEqual(1000, sum(shares.values()))
        self.assertEqual({333, 334}, set(shares.values()))
