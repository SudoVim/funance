import datetime
import uuid
from decimal import Decimal

import pytz
from django.test import TestCase
from django.utils import timezone
from knox.models import AuthToken
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from funds.api import PortfolioViewSet
from funds.models import Fund, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio, PortfolioVersion
from funds.portfolio.recent_activity import portfolio_recent_activity
from holdings.models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountGeneration,
    HoldingAccountPosition,
    HoldingAccountSale,
    HoldingAccountSymbolRename,
)
from holdings.trade_window import TRADE_WINDOW_DAYS, window_bounds
from tickers.models import Ticker


class PortfolioRecentActivityTests(TestCase):
    def setUp(self) -> None:
        self.account = Account.objects.create(username="recent")
        self.other = Account.objects.create(username="other")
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
        self.position = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=self.ticker,
            ticker_symbol="AAPL",
            quantity=Decimal("10"),
            cost_basis=Decimal("100"),
        )
        self.fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Growth",
        )
        self.as_of = datetime.date(2026, 6, 30)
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
        self.fund.active_version = self.fund_version  # pyright: ignore[reportAttributeAccessIssue]
        self.fund.save(update_fields=["active_version"])

    def test_window_includes_day_thirty_excludes_day_thirty_one(self) -> None:
        start, _ = window_bounds(self.as_of, TRADE_WINDOW_DAYS)
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=start,
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("1"),
        )
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=start - datetime.timedelta(days=1),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("1"),
        )
        payload = portfolio_recent_activity(self.portfolio, as_of=self.as_of)
        self.assertEqual(start.isoformat(), payload["window_start"])
        self.assertEqual(self.as_of.isoformat(), payload["window_end"])
        self.assertEqual(TRADE_WINDOW_DAYS, payload["trade_window_days"])
        self.assertEqual(1, len(payload["actions"]))

    def test_trade_before_active_portfolio_version_started_included(self) -> None:
        started = pytz.utc.localize(datetime.datetime(2026, 6, 25, 12, 0, 0))
        PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=True,
            started_at=started,
            shares=10000,
        )
        trade_day = datetime.date(2026, 6, 20)
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=trade_day,
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("2"),
            price=Decimal("5"),
        )
        payload = portfolio_recent_activity(self.portfolio, as_of=self.as_of)
        self.assertEqual(1, len(payload["actions"]))
        self.assertEqual(trade_day.isoformat(), payload["actions"][0]["date"])

    def test_custom_as_of_anchors_window(self) -> None:
        monday = datetime.date(2026, 6, 29)
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=monday,
            action=HoldingAccountAction.Action.SELL,
            quantity=Decimal("1"),
            price=Decimal("10"),
        )
        later = datetime.date(2026, 7, 5)
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=later,
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("11"),
        )
        payload = portfolio_recent_activity(self.portfolio, as_of=monday)
        self.assertEqual(monday.isoformat(), payload["window_end"])
        self.assertEqual(1, len(payload["actions"]))
        self.assertEqual("sell", payload["actions"][0]["action"])

    def test_rename_chain_includes_trade_on_live_symbol(self) -> None:
        new_ticker = Ticker.objects.create(symbol="NEW", current_price=Decimal("1"))
        new_position = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=new_ticker,
            ticker_symbol="NEW",
            quantity=Decimal("5"),
            cost_basis=Decimal("5"),
        )
        HoldingAccountSymbolRename.objects.create(
            holding_account=self.holding_account,
            from_symbol="OLD",
            to_symbol="NEW",
        )
        old_ticker = Ticker.objects.create(symbol="OLD", current_price=Decimal("1"))
        FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker=old_ticker,
            shares=50,
        )
        trade_day = datetime.date(2026, 6, 15)
        HoldingAccountAction.objects.create(
            position=new_position,
            purchased_on=trade_day,
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("2"),
        )
        by_old = portfolio_recent_activity(
            self.portfolio, as_of=self.as_of, ticker="OLD"
        )
        self.assertEqual(1, len(by_old["actions"]))
        self.assertEqual("NEW", by_old["actions"][0]["ticker"])

    def test_no_active_portfolio_version_returns_200(self) -> None:
        self.portfolio.active_version = None  # pyright: ignore[reportAttributeAccessIssue]
        self.portfolio.save(update_fields=["active_version"])
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=self.as_of,
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("1"),
        )
        request = self.factory.get(
            f"/api/v1/portfolios/{self.portfolio.pk}/recent_activity/",
            {"as_of": self.as_of.isoformat()},
        )
        force_authenticate(request, user=self.account, token=self.token)
        response = PortfolioViewSet.as_view({"get": "recent_activity"})(
            request,
            pk=str(self.portfolio.pk),
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, len(response.data["actions"]))

    def test_api_owner_and_missing_fund(self) -> None:
        url = f"/api/v1/portfolios/{self.portfolio.pk}/recent_activity/"
        request = self.factory.get(url, {"fund": str(self.fund.pk)})
        force_authenticate(request, user=self.account, token=self.token)
        response = PortfolioViewSet.as_view({"get": "recent_activity"})(
            request,
            pk=str(self.portfolio.pk),
        )
        self.assertEqual(200, response.status_code)

        hidden = Portfolio.objects.create(owner=self.other, name="Hidden")
        request = self.factory.get(f"/api/v1/portfolios/{hidden.pk}/recent_activity/")
        force_authenticate(request, user=self.account, token=self.token)
        response = PortfolioViewSet.as_view({"get": "recent_activity"})(
            request,
            pk=str(hidden.pk),
        )
        self.assertEqual(404, response.status_code)

        request = self.factory.get(url, {"fund": str(uuid.uuid4())})
        force_authenticate(request, user=self.account, token=self.token)
        response = PortfolioViewSet.as_view({"get": "recent_activity"})(
            request,
            pk=str(self.portfolio.pk),
        )
        self.assertEqual(404, response.status_code)

    def test_fund_filter_uses_newest_version_without_active(self) -> None:
        msft = Ticker.objects.create(symbol="MSFT", current_price=Decimal("10"))
        msft_position = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=msft,
            ticker_symbol="MSFT",
            quantity=Decimal("5"),
            cost_basis=Decimal("50"),
        )
        self.fund.active_version = None  # pyright: ignore[reportAttributeAccessIssue]
        self.fund.save(update_fields=["active_version"])
        self.fund_version.active = False
        self.fund_version.save(update_fields=["active"])

        older_version = FundVersion.objects.create(
            fund=self.fund,
            active=False,
            portfolio_shares=500,
            shares=500,
        )
        FundVersionAllocation.objects.create(
            version=older_version,
            ticker=msft,
            shares=50,
        )
        older_created = timezone.now() - datetime.timedelta(days=2)
        FundVersion.objects.filter(pk=older_version.pk).update(created_at=older_created)
        FundVersion.objects.filter(pk=self.fund_version.pk).update(
            created_at=timezone.now()
        )

        trade_day = datetime.date(2026, 6, 20)
        HoldingAccountAction.objects.create(
            position=msft_position,
            purchased_on=trade_day,
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("10"),
        )
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=trade_day,
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("11"),
        )

        payload = portfolio_recent_activity(
            self.portfolio,
            as_of=self.as_of,
            fund_id=str(self.fund.pk),
        )
        self.assertEqual(1, len(payload["actions"]))
        self.assertEqual("AAPL", payload["actions"][0]["ticker"])

    def test_fund_and_ticker_together_sales_and_generations(self) -> None:
        msft = Ticker.objects.create(symbol="MSFT", current_price=Decimal("10"))
        msft_position = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=msft,
            ticker_symbol="MSFT",
            quantity=Decimal("5"),
            cost_basis=Decimal("50"),
        )
        FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker=msft,
            shares=25,
        )
        trade_day = datetime.date(2026, 6, 18)
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=trade_day,
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("10"),
        )
        HoldingAccountAction.objects.create(
            position=msft_position,
            purchased_on=trade_day,
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("10"),
        )
        HoldingAccountSale.objects.create(
            position=self.position,
            quantity=Decimal("1"),
            purchase_date=datetime.date(2026, 6, 1),
            purchase_price=Decimal("9"),
            sale_date=trade_day,
            sale_price=Decimal("12"),
        )
        HoldingAccountGeneration.objects.create(
            position=self.position,
            date=trade_day,
            event=HoldingAccountGeneration.Event.DIVIDEND,
            amount=Decimal("0.50"),
            cost_basis=Decimal("0"),
        )

        both = portfolio_recent_activity(
            self.portfolio,
            as_of=self.as_of,
            fund_id=str(self.fund.pk),
            ticker="aapl",
        )
        self.assertEqual(1, len(both["actions"]))
        self.assertEqual(1, len(both["sales"]))
        self.assertEqual(1, len(both["generations"]))
        self.assertEqual("AAPL", both["actions"][0]["ticker"])

        msft_only = portfolio_recent_activity(
            self.portfolio,
            as_of=self.as_of,
            fund_id=str(self.fund.pk),
            ticker="MSFT",
        )
        self.assertEqual(1, len(msft_only["actions"]))
        self.assertEqual(0, len(msft_only["sales"]))
        self.assertEqual(0, len(msft_only["generations"]))

    def test_invalid_as_of_returns_400(self) -> None:
        url = f"/api/v1/portfolios/{self.portfolio.pk}/recent_activity/"
        request = self.factory.get(url, {"as_of": "not-a-date"})
        force_authenticate(request, user=self.account, token=self.token)
        response = PortfolioViewSet.as_view({"get": "recent_activity"})(
            request,
            pk=str(self.portfolio.pk),
        )
        self.assertEqual(400, response.status_code)
        self.assertIn("as_of", response.data)

    def test_rename_with_fund_filter_maps_pre_rename_allocation(self) -> None:
        new_ticker = Ticker.objects.create(symbol="NEW", current_price=Decimal("1"))
        new_position = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=new_ticker,
            ticker_symbol="NEW",
            quantity=Decimal("5"),
            cost_basis=Decimal("5"),
        )
        HoldingAccountSymbolRename.objects.create(
            holding_account=self.holding_account,
            from_symbol="OLD",
            to_symbol="NEW",
        )
        old_ticker = Ticker.objects.create(symbol="OLD", current_price=Decimal("1"))
        FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker=old_ticker,
            shares=50,
        )
        trade_day = datetime.date(2026, 6, 15)
        HoldingAccountAction.objects.create(
            position=new_position,
            purchased_on=trade_day,
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("2"),
        )

        payload = portfolio_recent_activity(
            self.portfolio,
            as_of=self.as_of,
            fund_id=str(self.fund.pk),
        )
        new_rows = [row for row in payload["actions"] if row["ticker"] == "NEW"]
        self.assertEqual(1, len(new_rows))
        fund_ids = {fund["id"] for fund in new_rows[0]["funds"]}
        self.assertIn(str(self.fund.pk), fund_ids)
