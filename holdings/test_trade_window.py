import datetime
from decimal import Decimal

from django.test import TestCase

from accounts.models import Account
from funds.models import Fund, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio
from holdings.account import sync_positions
from holdings.models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountPosition,
    HoldingAccountSale,
    HoldingAccountSymbolRename,
)
from holdings.positions.position_set import PositionSet
from holdings.trade_window import (
    TRADE_WINDOW_DAYS,
    PortfolioTradeWindowIndex,
    sale_order_session_date,
    window_bounds,
)
from tickers.models import Ticker


class TradeWindowTests(TestCase):
    def setUp(self) -> None:
        self.owner = Account.objects.create(username="trade")
        self.portfolio = Portfolio.objects.create(owner=self.owner, name="Main")
        self.holding_account = HoldingAccount.objects.create(
            owner=self.owner,
            portfolio=self.portfolio,
            name="Fidelity",
            number="1",
        )
        self.ticker = Ticker.objects.create(symbol="AAPL", current_price=Decimal("10"))
        self.as_of = datetime.date(2026, 6, 30)

    def _position(self, symbol: str = "AAPL") -> HoldingAccountPosition:
        return HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=self.ticker if symbol == "AAPL" else None,
            ticker_symbol=symbol,
            quantity=Decimal("10"),
            cost_basis=Decimal("100"),
        )

    def test_sale_order_session_date_matches_monday_ordering(self) -> None:
        self.assertEqual(
            datetime.date(2026, 6, 29),
            sale_order_session_date(datetime.date(2026, 6, 29)),
        )
        self.assertEqual(
            datetime.date(2026, 6, 30),
            sale_order_session_date(datetime.date(2026, 6, 28)),
        )
        self.assertEqual(
            datetime.date(2026, 7, 6),
            sale_order_session_date(datetime.date(2026, 7, 1)),
        )

    def test_window_includes_day_thirty_excludes_day_thirty_one(self) -> None:
        start, end = window_bounds(self.as_of, TRADE_WINDOW_DAYS)
        self.assertEqual(datetime.date(2026, 5, 31), start)
        self.assertEqual(self.as_of, end)

        position = self._position()
        HoldingAccountAction.objects.create(
            position=position,
            purchased_on=datetime.date(2026, 5, 31),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("1"),
        )
        HoldingAccountAction.objects.create(
            position=position,
            purchased_on=datetime.date(2026, 5, 30),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("1"),
        )

        index = PortfolioTradeWindowIndex(self.portfolio.pk, self.as_of)
        recent = index.recent_trades_for_symbol("AAPL")
        self.assertEqual(datetime.date(2026, 5, 31), recent.last_buy_on)

    def test_sell_uses_sale_row_and_dedupes_action_on_same_day(self) -> None:
        position = self._position()
        sell_day = datetime.date(2026, 6, 20)
        HoldingAccountAction.objects.create(
            position=position,
            purchased_on=sell_day,
            action=HoldingAccountAction.Action.SELL,
            quantity=Decimal("1"),
            price=Decimal("10"),
            has_remaining_quantity=False,
        )
        HoldingAccountSale.objects.create(
            position=position,
            quantity=Decimal("1"),
            purchase_date=datetime.date(2026, 1, 1),
            purchase_price=Decimal("5"),
            sale_date=sell_day,
            sale_price=Decimal("10"),
        )

        index = PortfolioTradeWindowIndex(self.portfolio.pk, self.as_of)
        recent = index.recent_trades_for_symbol("AAPL")
        self.assertEqual(sell_day, recent.last_sell_on)
        self.assertIsNone(recent.last_buy_on)

    def test_rename_maps_old_allocation_symbol_to_live_position(self) -> None:
        new_ticker = Ticker.objects.create(symbol="NEW", current_price=Decimal("1"))
        new_position = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=new_ticker,
            ticker_symbol="NEW",
            quantity=Decimal("5"),
            cost_basis=Decimal("50"),
        )
        HoldingAccountSymbolRename.objects.create(
            holding_account=self.holding_account,
            from_symbol="OLD",
            to_symbol="NEW",
        )
        buy_day = datetime.date(2026, 6, 10)
        HoldingAccountAction.objects.create(
            position=new_position,
            purchased_on=buy_day,
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("1"),
        )

        index = PortfolioTradeWindowIndex(self.portfolio.pk, self.as_of)
        recent = index.recent_trades_for_symbol("OLD")
        self.assertEqual(buy_day, recent.last_buy_on)

    def test_ignores_other_portfolio_accounts(self) -> None:
        other_portfolio = Portfolio.objects.create(owner=self.owner, name="Other")
        other_account = HoldingAccount.objects.create(
            owner=self.owner,
            portfolio=other_portfolio,
            name="Other",
            number="2",
        )
        other_position = HoldingAccountPosition.objects.create(
            holding_account=other_account,
            ticker=self.ticker,
            ticker_symbol="AAPL",
            quantity=Decimal("1"),
            cost_basis=Decimal("1"),
        )
        HoldingAccountAction.objects.create(
            position=other_position,
            purchased_on=datetime.date(2026, 6, 1),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("1"),
        )

        index = PortfolioTradeWindowIndex(self.portfolio.pk, self.as_of)
        recent = index.recent_trades_for_symbol("AAPL")
        self.assertIsNone(recent.last_buy_on)

    def test_synced_parse_counts_after_reverse_split_rename(self) -> None:
        positions = PositionSet()
        _ = positions.add_buy(
            "OLD",
            datetime.date(2026, 6, 15),
            Decimal("10"),
            Decimal("20"),
        )
        sync_positions(self.holding_account, positions)

        positions.add_split("OLD", "NEW", Decimal("5"))
        sync_positions(self.holding_account, positions)

        fund = Fund.objects.create(
            owner=self.owner,
            portfolio=self.portfolio,
            name="Growth",
        )
        version = FundVersion.objects.create(fund=fund, active=True)
        old_ticker = Ticker.objects.create(symbol="OLD", current_price=Decimal("1"))
        FundVersionAllocation.objects.create(
            version=version, ticker=old_ticker, shares=1
        )

        index = PortfolioTradeWindowIndex(self.portfolio.pk, self.as_of)
        recent = index.recent_trades_for_symbol("OLD")
        self.assertEqual(datetime.date(2026, 6, 15), recent.last_buy_on)
