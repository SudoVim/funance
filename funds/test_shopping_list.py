import datetime
from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from knox.models import AuthToken
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from funds.api import PortfolioViewSet
from funds.models import Fund, FundVersion, FundVersionAllocation, ShoppingListCheck
from funds.portfolio.models import Portfolio, PortfolioVersion
from funds.portfolio.portfolio import create_new_versions
from funds.shopping_list import parse_threshold, save_shopping_list_check, shopping_list
from holdings.models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountPosition,
)
from holdings.trade_window import sale_order_session_date
from tickers.models import Ticker

# Measured shopping-list GET query budgets (portfolio prefetch + trade window).
_SHOPPING_LIST_QUERY_CEILING_ONE_INDEX = 13
_SHOPPING_LIST_QUERY_CEILING_TWO_INDEXES = 16


class ShoppingListFixture(TestCase):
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
        portfolio_shares: int = 10000,
        shares: int = 1000,
        active: bool = True,
    ) -> tuple[Fund, FundVersion]:
        fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name=name,
        )
        version = FundVersion.objects.create(
            fund=fund,
            active=active,
            portfolio_shares=portfolio_shares,
            shares=shares,
            portfolio_version=self.portfolio_version,
        )
        if active:
            fund.active_version = version
            fund.save(update_fields=["active_version"])
        return fund, version

    def add_allocation(
        self,
        version: FundVersion,
        symbol: str,
        shares: int,
        price: Decimal | None,
    ) -> FundVersionAllocation:
        ticker, _ = Ticker.objects.get_or_create(
            symbol=symbol,
            defaults={"current_price": price if price is not None else Decimal("0")},
        )
        if price is not None and ticker.current_price != price:
            ticker.current_price = price
            ticker.save(update_fields=["current_price"])
        return FundVersionAllocation.objects.create(
            version=version,
            ticker=ticker,
            shares=shares,
        )

    def add_position(
        self,
        symbol: str,
        quantity: Decimal,
        *,
        account: HoldingAccount | None = None,
        link_ticker: bool = True,
        ticker_symbol: str | None = None,
    ) -> HoldingAccountPosition:
        ticker = Ticker.objects.filter(symbol=symbol).first() if link_ticker else None
        return HoldingAccountPosition.objects.create(
            holding_account=account or self.holding_account,
            ticker=ticker,
            ticker_symbol=ticker_symbol or symbol,
            quantity=quantity,
            cost_basis=Decimal("1"),
        )

    def get_list(self, query=None, portfolio=None):
        portfolio = portfolio or self.portfolio
        request = self.factory.get(
            f"/api/v1/portfolios/{portfolio.pk}/shopping_list/",
            query or {},
        )
        self.authenticate(request)
        return PortfolioViewSet.as_view({"get": "shopping_list"})(
            request, pk=portfolio.pk
        )

    def put_check(self, body, portfolio=None, authenticate=True):
        portfolio = portfolio or self.portfolio
        request = self.factory.put(
            f"/api/v1/portfolios/{portfolio.pk}/shopping_list/checks/",
            body,
            format="json",
        )
        if authenticate:
            self.authenticate(request)
        return PortfolioViewSet.as_view({"put": "shopping_list_checks"})(
            request, pk=portfolio.pk
        )

    def check_body(self, **overrides):
        body = {
            "portfolio_version": str(self.portfolio_version.pk),
            "ticker": "AAPL",
            "side": "SELL",
            "checked": True,
        }
        body.update(overrides)
        return body


class ShoppingListCalculationTests(ShoppingListFixture):
    def test_parse_threshold_defaults_and_rejects_invalid_values(self):
        self.assertEqual(Decimal("200"), parse_threshold(None))
        self.assertEqual(Decimal("200"), parse_threshold(""))
        self.assertEqual(Decimal("50.5"), parse_threshold("50.5"))
        self.assertEqual(Decimal("0"), parse_threshold("0"))
        with self.assertRaises(ValueError):
            parse_threshold("abc")
        with self.assertRaises(ValueError):
            parse_threshold("-1")
        with self.assertRaises(ValueError):
            parse_threshold("nan")

    def test_empty_without_an_active_portfolio_version(self):
        self.portfolio.active_version = None
        self.portfolio.save(update_fields=["active_version"])
        payload = shopping_list(self.portfolio)
        self.assertEqual(str(self.portfolio.pk), payload["portfolio_id"])
        self.assertIsNone(payload["portfolio_version_id"])
        self.assertEqual("200.00", payload["threshold"])
        self.assertEqual([], payload["items"])
        self.assertEqual([], payload["skipped_no_price"])
        self.assertEqual("0.00", payload["totals"]["sell_amount"])
        self.assertEqual("0.00", payload["totals"]["buy_amount"])
        self.assertEqual("0.00", payload["totals"]["net_cash_delta"])

    def test_empty_without_active_fund_versions(self):
        self.add_fund("Growth", active=False)
        payload = shopping_list(self.portfolio)
        self.assertEqual(
            str(self.portfolio_version.pk), payload["portfolio_version_id"]
        )
        self.assertEqual([], payload["items"])
        self.assertEqual([], payload["skipped_no_price"])

    def test_excludes_fund_versions_outside_the_active_portfolio_version(self):
        _, current = self.add_fund("Growth")
        self.add_allocation(current, "AAPL", 70, Decimal("200"))
        self.add_position("AAPL", Decimal("15.5"))

        unlinked, unlinked_version = self.add_fund("Unlinked")
        unlinked_version.portfolio_version = None
        unlinked_version.save(update_fields=["portfolio_version"])
        self.add_allocation(unlinked_version, "AAPL", 0, Decimal("200"))
        self.add_allocation(unlinked_version, "MSFT", 180, Decimal("100"))

        older = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=False,
            shares=10000,
            start_cash=Decimal("0"),
            start_value=Decimal("10000"),
        )
        stale, stale_version = self.add_fund("Stale")
        stale_version.portfolio_version = older
        stale_version.save(update_fields=["portfolio_version"])
        self.add_allocation(stale_version, "AAPL", 0, Decimal("200"))
        self.add_allocation(stale_version, "IBM", 90, Decimal("50"))

        payload = shopping_list(self.portfolio)
        self.assertEqual(["AAPL"], [item["ticker"] for item in payload["items"]])
        item = payload["items"][0]
        self.assertEqual("SELL", item["side"])
        self.assertFalse(item["close_out"])
        self.assertEqual("700.00", item["target_budget"])
        self.assertEqual(["Growth"], [row["fund_name"] for row in item["funds"]])
        self.assertEqual([], payload["skipped_no_price"])
        self.assertNotIn(str(unlinked.pk), [row["fund_id"] for row in item["funds"]])
        self.assertNotIn(str(stale.pk), [row["fund_id"] for row in item["funds"]])

    def test_trade_window_fields_use_side_specific_as_of(self):
        reference = datetime.date(2026, 6, 25)
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 70, Decimal("200"))
        self.add_allocation(version, "MSFT", 180, Decimal("100"))
        self.add_position("AAPL", Decimal("15.5"))
        position = self.add_position("MSFT", Decimal("0"))
        buy_day = reference - datetime.timedelta(days=5)
        HoldingAccountAction.objects.create(
            position=position,
            purchased_on=buy_day,
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("100"),
            remaining_quantity=Decimal("1"),
        )

        payload = shopping_list(self.portfolio, reference_as_of=reference)
        sell = next(item for item in payload["items"] if item["side"] == "SELL")
        buy = next(item for item in payload["items"] if item["side"] == "BUY")
        self.assertEqual(30, payload["trade_window_days"])
        self.assertEqual(
            sale_order_session_date(reference).isoformat(),
            sell["trade_window_as_of"],
        )
        self.assertEqual(reference.isoformat(), buy["trade_window_as_of"])
        self.assertIsNone(sell["last_buy_on"])
        self.assertEqual(buy_day.isoformat(), buy["last_buy_on"])

    def test_sells_come_before_buys_and_sort_by_amount_then_ticker(self):
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 70, Decimal("200"))
        self.add_allocation(version, "MSFT", 180, Decimal("100"))
        self.add_allocation(version, "ZZZZ", 10, Decimal("50"))
        self.add_allocation(version, "MMMM", 10, Decimal("50"))
        self.add_position("AAPL", Decimal("15.5"))
        self.add_position("ZZZZ", Decimal("20"))
        self.add_position("MMMM", Decimal("20"))

        payload = shopping_list(self.portfolio)
        sides = [item["side"] for item in payload["items"]]
        self.assertEqual(["SELL", "SELL", "SELL", "BUY"], sides)
        self.assertEqual(
            ["AAPL", "MMMM", "ZZZZ", "MSFT"],
            [item["ticker"] for item in payload["items"]],
        )
        aapl = payload["items"][0]
        self.assertEqual(12, aapl["shares"])
        self.assertEqual("2400.00", aapl["estimated_amount"])
        self.assertEqual("200.00", aapl["current_price"])
        self.assertEqual("15.50000000", aapl["held_quantity"])
        self.assertEqual("700.00", aapl["target_budget"])
        self.assertEqual("3100.00", aapl["current_value"])
        self.assertEqual("-2400.00", aapl["budget_delta"])
        self.assertFalse(aapl["close_out"])
        self.assertFalse(aapl["checked"])
        self.assertEqual("4200.00", payload["totals"]["sell_amount"])
        self.assertEqual("1800.00", payload["totals"]["buy_amount"])
        self.assertEqual("2400.00", payload["totals"]["net_cash_delta"])

        mmmm = payload["items"][1]
        zzzz = payload["items"][2]
        self.assertEqual(mmmm["estimated_amount"], zzzz["estimated_amount"])
        self.assertLess(mmmm["ticker"], zzzz["ticker"])

    def test_threshold_filters_small_gaps_and_custom_threshold_includes_them(self):
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 10, Decimal("50"))
        self.add_position("AAPL", Decimal("0"))

        default_payload = shopping_list(self.portfolio)
        self.assertEqual([], default_payload["items"])

        included = shopping_list(self.portfolio, Decimal("50"))
        self.assertEqual(1, len(included["items"]))
        self.assertEqual("BUY", included["items"][0]["side"])
        self.assertEqual("AAPL", included["items"][0]["ticker"])
        self.assertEqual("50.00", included["threshold"])

    def test_close_out_bypasses_threshold_and_ignores_unallocated_holdings(self):
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 0, Decimal("10"))
        self.add_position("AAPL", Decimal("3"))
        leftover = Ticker.objects.create(symbol="MSFT", current_price=Decimal("400"))
        HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker=leftover,
            ticker_symbol="MSFT",
            quantity=Decimal("20"),
            cost_basis=Decimal("8000"),
        )

        payload = shopping_list(self.portfolio)
        self.assertEqual(1, len(payload["items"]))
        item = payload["items"][0]
        self.assertEqual("AAPL", item["ticker"])
        self.assertEqual("SELL", item["side"])
        self.assertTrue(item["close_out"])
        self.assertEqual(3, item["shares"])
        self.assertEqual("30.00", item["estimated_amount"])
        self.assertEqual(["AAPL"], [row["ticker"] for row in payload["items"]])
        self.assertEqual([], payload["skipped_no_price"])

    def test_close_out_skips_fractional_dust_below_one_share(self):
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 0, Decimal("10"))
        self.add_position("AAPL", Decimal("0.4"))
        payload = shopping_list(self.portfolio)
        self.assertEqual([], payload["items"])

    def test_sell_clamps_to_whole_held_shares(self):
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 1, Decimal("200"))
        self.add_allocation(version, "MSFT", 1, Decimal("100"))
        self.add_position("AAPL", Decimal("1.8"))
        self.add_position("MSFT", Decimal("0.4"))

        payload = shopping_list(self.portfolio, Decimal("0"))
        by_ticker = {item["ticker"]: item for item in payload["items"]}
        self.assertEqual("SELL", by_ticker["AAPL"]["side"])
        self.assertEqual(1, by_ticker["AAPL"]["shares"])
        self.assertLessEqual(
            by_ticker["AAPL"]["shares"],
            int(Decimal(by_ticker["AAPL"]["held_quantity"])),
        )
        self.assertNotIn("MSFT", by_ticker)

    def test_multi_fund_ticker_budgets_are_summed(self):
        core, core_version = self.add_fund("Core", portfolio_shares=5000, shares=1000)
        growth, growth_version = self.add_fund(
            "Growth", portfolio_shares=5000, shares=1000
        )
        self.add_allocation(core_version, "AAPL", 80, Decimal("200"))
        self.add_allocation(growth_version, "AAPL", 60, Decimal("200"))
        self.add_position("AAPL", Decimal("15.5"))

        payload = shopping_list(self.portfolio)
        self.assertEqual(1, len(payload["items"]))
        item = payload["items"][0]
        self.assertEqual("700.00", item["target_budget"])
        self.assertEqual(
            [
                {"fund_id": str(core.pk), "fund_name": "Core", "budget": "400.00"},
                {
                    "fund_id": str(growth.pk),
                    "fund_name": "Growth",
                    "budget": "300.00",
                },
            ],
            item["funds"],
        )
        self.assertEqual("SELL", item["side"])
        self.assertEqual(12, item["shares"])

    def test_held_quantity_sums_accounts_and_keeps_fractional_shares(self):
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 70, Decimal("200"))
        other_account = HoldingAccount.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="IRA",
            number="222",
        )
        self.add_position("AAPL", Decimal("5"))
        self.add_position("AAPL", Decimal("10.5"), account=other_account)

        payload = shopping_list(self.portfolio)
        self.assertEqual("15.50000000", payload["items"][0]["held_quantity"])

    def test_null_ticker_fk_still_counts_by_ticker_symbol(self):
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 70, Decimal("200"))
        self.add_position("AAPL", Decimal("15.5"), link_ticker=False)
        payload = shopping_list(self.portfolio)
        self.assertEqual("15.50000000", payload["items"][0]["held_quantity"])
        self.assertEqual(12, payload["items"][0]["shares"])

    def test_held_quantity_matches_linked_ticker_when_brokerage_symbol_differs(self):
        _, version = self.add_fund("Dividends")
        self.add_allocation(version, "PBR-A", 230, Decimal("14.73"))
        self.add_position("PBR-A", Decimal("605"), ticker_symbol="PBRA")
        payload = shopping_list(self.portfolio, threshold=Decimal("0"))
        item = payload["items"][0]
        self.assertEqual("PBR-A", item["ticker"])
        self.assertEqual("605.00000000", item["held_quantity"])
        self.assertEqual("8911.65", item["current_value"])

    def test_held_quantity_matches_btc_usd_when_position_symbol_is_btc(self):
        _, version = self.add_fund("Crypto")
        self.add_allocation(version, "BTC-USD", 1000, Decimal("40000"))
        self.add_position(
            "BTC-USD",
            Decimal("2.10811385"),
            ticker_symbol="BTC",
        )
        payload = shopping_list(self.portfolio, threshold=Decimal("0"))
        item = payload["items"][0]
        self.assertEqual("BTC-USD", item["ticker"])
        self.assertEqual("2.10811385", item["held_quantity"])

    def test_missing_or_zero_price_is_skipped(self):
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 70, Decimal("0"))
        self.add_allocation(version, "MSFT", 70, Decimal("0"))
        Ticker.objects.filter(symbol="MSFT").update(current_price=Decimal("-1"))
        self.add_position("AAPL", Decimal("2"))
        self.add_position("MSFT", Decimal("2"))

        payload = shopping_list(self.portfolio)
        self.assertEqual([], payload["items"])
        self.assertEqual(
            [
                {"ticker": "AAPL", "reason": "missing_price"},
                {"ticker": "MSFT", "reason": "missing_price"},
            ],
            payload["skipped_no_price"],
        )


class ShoppingListAPITests(ShoppingListFixture):
    def test_unauthenticated_request_is_rejected(self):
        request = self.factory.get(
            f"/api/v1/portfolios/{self.portfolio.pk}/shopping_list/"
        )
        response = PortfolioViewSet.as_view({"get": "shopping_list"})(
            request, pk=self.portfolio.pk
        )
        self.assertEqual(401, response.status_code)

    def test_another_users_portfolio_is_404(self):
        hidden = Portfolio.objects.create(owner=self.other, name="Hidden")
        request = self.factory.get(f"/api/v1/portfolios/{hidden.pk}/shopping_list/")
        self.authenticate(request)
        response = PortfolioViewSet.as_view({"get": "shopping_list"})(
            request, pk=hidden.pk
        )
        self.assertEqual(404, response.status_code)

    def test_invalid_threshold_is_400(self):
        response = self.get_list({"threshold": "nope"})
        self.assertEqual(400, response.status_code)
        self.assertIn("threshold", response.data)

        response = self.get_list({"threshold": "-5"})
        self.assertEqual(400, response.status_code)
        self.assertIn("threshold", response.data)

    def test_invalid_as_of_is_400(self):
        response = self.get_list({"as_of": "not-a-date"})
        self.assertEqual(400, response.status_code)
        self.assertEqual("Use YYYY-MM-DD.", response.data["as_of"][0])

    def test_as_of_query_param_sets_trade_window_anchor(self):
        reference = datetime.date(2026, 6, 25)
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 70, Decimal("200"))
        self.add_allocation(version, "MSFT", 180, Decimal("100"))
        self.add_position("AAPL", Decimal("15.5"))

        response = self.get_list(
            {"threshold": "200", "as_of": reference.isoformat()},
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(30, response.data["trade_window_days"])
        sell = next(item for item in response.data["items"] if item["side"] == "SELL")
        buy = next(item for item in response.data["items"] if item["side"] == "BUY")
        self.assertEqual(
            sale_order_session_date(reference).isoformat(),
            sell["trade_window_as_of"],
        )
        self.assertEqual(reference.isoformat(), buy["trade_window_as_of"])
        self.assertIn("last_buy_on", sell)
        self.assertIn("last_sell_on", sell)

    def test_default_threshold_and_custom_query_param(self):
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 10, Decimal("50"))

        response = self.get_list()
        self.assertEqual(200, response.status_code)
        self.assertEqual("200.00", response.data["threshold"])
        self.assertEqual([], response.data["items"])

        response = self.get_list({"threshold": "50"})
        self.assertEqual(200, response.status_code)
        self.assertEqual("50.00", response.data["threshold"])
        self.assertEqual(1, len(response.data["items"]))
        self.assertEqual("BUY", response.data["items"][0]["side"])
        self.assertFalse(response.data["items"][0]["checked"])

    def test_response_shape_matches_the_read_only_contract(self):
        fund, version = self.add_fund("Core")
        self.add_allocation(version, "AAPL", 70, Decimal("200"))
        self.add_allocation(version, "MSFT", 180, Decimal("100"))
        self.add_position("AAPL", Decimal("15.5"))

        response = self.get_list({"threshold": "200"})
        self.assertEqual(200, response.status_code)
        self.assertEqual(str(self.portfolio.pk), response.data["portfolio_id"])
        self.assertEqual(
            str(self.portfolio_version.pk), response.data["portfolio_version_id"]
        )
        self.assertEqual(30, response.data["trade_window_days"])
        self.assertEqual(
            ["SELL", "BUY"], [item["side"] for item in response.data["items"]]
        )
        sell = response.data["items"][0]
        self.assertIn("trade_window_as_of", sell)
        self.assertIn("last_buy_on", sell)
        self.assertIn("last_sell_on", sell)
        self.assertEqual("AAPL", sell["ticker"])
        self.assertEqual(12, sell["shares"])
        self.assertEqual("2400.00", sell["estimated_amount"])
        self.assertEqual("15.50000000", sell["held_quantity"])
        self.assertEqual("700.00", sell["target_budget"])
        self.assertFalse(sell["checked"])
        self.assertEqual(str(fund.pk), sell["funds"][0]["fund_id"])
        self.assertEqual("Core", sell["funds"][0]["fund_name"])
        self.assertEqual("2400.00", response.data["totals"]["sell_amount"])
        self.assertEqual("1800.00", response.data["totals"]["buy_amount"])
        self.assertEqual("600.00", response.data["totals"]["net_cash_delta"])

    def _shopping_list_query_count(
        self, version: FundVersion, as_of: datetime.date
    ) -> int:
        request = self.factory.get(
            f"/api/v1/portfolios/{self.portfolio.pk}/shopping_list/",
            {"as_of": as_of.isoformat()},
        )
        self.authenticate(request)
        with CaptureQueriesContext(connection) as captured:
            response = PortfolioViewSet.as_view({"get": "shopping_list"})(
                request, pk=self.portfolio.pk
            )
        self.assertEqual(200, response.status_code)
        self.assertGreaterEqual(len(response.data["items"]), 1)
        return len(captured)

    def _seed_many_buy_tickers(
        self, version: FundVersion, start: int, stop: int
    ) -> None:
        for index in range(start, stop):
            symbol = f"T{index}"
            self.add_allocation(version, symbol, 50, Decimal("25"))
            self.add_position(symbol, Decimal("1.5"))

    def test_query_count_stays_bounded_with_one_trade_window_index(self):
        # Sale-session Monday: buy and sell rows share one PortfolioTradeWindowIndex.
        monday_anchor = datetime.date(2026, 1, 5)
        _, version = self.add_fund("Growth")
        self._seed_many_buy_tickers(version, 0, 8)
        first_count = self._shopping_list_query_count(version, monday_anchor)
        self._seed_many_buy_tickers(version, 8, 16)
        second_count = self._shopping_list_query_count(version, monday_anchor)
        self.assertEqual(first_count, second_count)
        self.assertLessEqual(first_count, _SHOPPING_LIST_QUERY_CEILING_ONE_INDEX)

    def test_query_count_stays_bounded_with_two_trade_window_indexes(self):
        # Non-Monday as_of: sell rows anchor on the sale session, buys on as_of.
        buy_anchor = datetime.date(2026, 1, 1)
        sell_anchor = sale_order_session_date(buy_anchor)
        self.assertNotEqual(buy_anchor, sell_anchor)
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 70, Decimal("200"))
        self.add_position("AAPL", Decimal("15.5"))
        self._seed_many_buy_tickers(version, 0, 7)
        sides = {item["side"] for item in shopping_list(self.portfolio)["items"]}
        self.assertIn("SELL", sides)
        self.assertIn("BUY", sides)

        first_count = self._shopping_list_query_count(version, buy_anchor)
        self._seed_many_buy_tickers(version, 7, 15)
        second_count = self._shopping_list_query_count(version, buy_anchor)
        self.assertEqual(first_count, second_count)
        self.assertLessEqual(first_count, _SHOPPING_LIST_QUERY_CEILING_TWO_INDEXES)


class ShoppingListCheckTests(ShoppingListFixture):
    def seed_sell_and_buy(self):
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 70, Decimal("200"))
        self.add_allocation(version, "MSFT", 180, Decimal("100"))
        self.add_position("AAPL", Decimal("15.5"))
        return version

    def test_save_check_sets_and_clears_checked_at(self):
        ticker = Ticker.objects.create(symbol="AAPL", current_price=Decimal("200"))
        saved = save_shopping_list_check(self.portfolio_version, ticker, "SELL", True)
        self.assertTrue(saved["checked"])
        self.assertIsNotNone(saved["checked_at"])
        row = ShoppingListCheck.objects.get()
        self.assertTrue(row.checked)
        self.assertIsNotNone(row.checked_at)

        cleared = save_shopping_list_check(
            self.portfolio_version, ticker, "SELL", False
        )
        self.assertFalse(cleared["checked"])
        self.assertIsNone(cleared["checked_at"])
        row.refresh_from_db()
        self.assertFalse(row.checked)
        self.assertIsNone(row.checked_at)
        self.assertEqual(1, ShoppingListCheck.objects.count())

    def test_get_joins_saved_checks_onto_matching_side(self):
        self.seed_sell_and_buy()
        ticker = Ticker.objects.get(symbol="AAPL")
        save_shopping_list_check(self.portfolio_version, ticker, "SELL", True)

        payload = shopping_list(self.portfolio)
        by_ticker = {item["ticker"]: item for item in payload["items"]}
        self.assertTrue(by_ticker["AAPL"]["checked"])
        self.assertFalse(by_ticker["MSFT"]["checked"])

    def test_check_survives_price_and_threshold_changes_on_the_same_side(self):
        self.seed_sell_and_buy()
        ticker = Ticker.objects.get(symbol="AAPL")
        save_shopping_list_check(self.portfolio_version, ticker, "SELL", True)

        ticker.current_price = Decimal("100")
        ticker.save(update_fields=["current_price"])
        payload = shopping_list(self.portfolio, Decimal("50"))
        aapl = next(item for item in payload["items"] if item["ticker"] == "AAPL")
        self.assertEqual("SELL", aapl["side"])
        self.assertTrue(aapl["checked"])
        self.assertEqual("100.00", aapl["current_price"])
        self.assertNotEqual(12, aapl["shares"])

    def test_check_does_not_apply_to_the_opposite_side(self):
        self.seed_sell_and_buy()
        ticker = Ticker.objects.get(symbol="AAPL")
        save_shopping_list_check(self.portfolio_version, ticker, "SELL", True)

        HoldingAccountPosition.objects.filter(ticker_symbol="AAPL").update(
            quantity=Decimal("0")
        )
        payload = shopping_list(self.portfolio)
        aapl = next(item for item in payload["items"] if item["ticker"] == "AAPL")
        self.assertEqual("BUY", aapl["side"])
        self.assertFalse(aapl["checked"])

    @patch("funds.portfolio.portfolio.write_version_summary.delay")
    def test_new_active_version_starts_unchecked(self, delay):
        self.seed_sell_and_buy()
        ticker = Ticker.objects.get(symbol="AAPL")
        save_shopping_list_check(self.portfolio_version, ticker, "SELL", True)

        create_new_versions(self.portfolio)
        self.portfolio.refresh_from_db()
        payload = shopping_list(self.portfolio)
        aapl = next(item for item in payload["items"] if item["ticker"] == "AAPL")
        self.assertEqual("SELL", aapl["side"])
        self.assertFalse(aapl["checked"])
        self.assertEqual(
            1,
            ShoppingListCheck.objects.filter(
                portfolio_version=self.portfolio_version,
                checked=True,
            ).count(),
        )


class ShoppingListCheckAPITests(ShoppingListFixture):
    def seed_sell_and_buy(self):
        _, version = self.add_fund("Growth")
        self.add_allocation(version, "AAPL", 70, Decimal("200"))
        self.add_allocation(version, "MSFT", 180, Decimal("100"))
        self.add_position("AAPL", Decimal("15.5"))
        return version

    def test_unauthenticated_put_is_rejected(self):
        self.seed_sell_and_buy()
        response = self.put_check(self.check_body(), authenticate=False)
        self.assertEqual(401, response.status_code)

    def test_another_users_portfolio_is_404(self):
        hidden = Portfolio.objects.create(owner=self.other, name="Hidden")
        response = self.put_check(self.check_body(), portfolio=hidden)
        self.assertEqual(404, response.status_code)

    def test_check_and_uncheck_round_trip(self):
        self.seed_sell_and_buy()
        response = self.put_check(self.check_body())
        self.assertEqual(200, response.status_code)
        self.assertEqual(
            str(self.portfolio_version.pk), response.data["portfolio_version"]
        )
        self.assertEqual("AAPL", response.data["ticker"])
        self.assertEqual("SELL", response.data["side"])
        self.assertTrue(response.data["checked"])
        self.assertIsNotNone(response.data["checked_at"])

        listed = self.get_list()
        aapl = next(item for item in listed.data["items"] if item["ticker"] == "AAPL")
        self.assertTrue(aapl["checked"])
        msft = next(item for item in listed.data["items"] if item["ticker"] == "MSFT")
        self.assertFalse(msft["checked"])

        response = self.put_check(self.check_body(checked=False))
        self.assertEqual(200, response.status_code)
        self.assertFalse(response.data["checked"])
        self.assertIsNone(response.data["checked_at"])

        listed = self.get_list()
        aapl = next(item for item in listed.data["items"] if item["ticker"] == "AAPL")
        self.assertFalse(aapl["checked"])

    def test_lowercase_ticker_is_accepted(self):
        self.seed_sell_and_buy()
        response = self.put_check(self.check_body(ticker="aapl"))
        self.assertEqual(200, response.status_code)
        self.assertEqual("AAPL", response.data["ticker"])

    def test_non_active_portfolio_version_is_400(self):
        self.seed_sell_and_buy()
        previous = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=False,
            shares=10000,
            start_cash=Decimal("0"),
            start_value=Decimal("10000"),
        )
        response = self.put_check(self.check_body(portfolio_version=str(previous.pk)))
        self.assertEqual(400, response.status_code)
        self.assertIn("portfolio_version", response.data)

        response = self.put_check(self.check_body(portfolio_version="not-a-uuid"))
        self.assertEqual(400, response.status_code)
        self.assertIn("portfolio_version", response.data)

        body = self.check_body()
        del body["portfolio_version"]
        response = self.put_check(body)
        self.assertEqual(400, response.status_code)
        self.assertIn("portfolio_version", response.data)

    def test_invalid_side_is_400(self):
        self.seed_sell_and_buy()
        response = self.put_check(self.check_body(side="HOLD"))
        self.assertEqual(400, response.status_code)
        self.assertIn("side", response.data)

        body = self.check_body()
        del body["side"]
        response = self.put_check(body)
        self.assertEqual(400, response.status_code)
        self.assertIn("side", response.data)

    def test_unknown_or_missing_ticker_is_400(self):
        self.seed_sell_and_buy()
        response = self.put_check(self.check_body(ticker="NOPE"))
        self.assertEqual(400, response.status_code)
        self.assertIn("ticker", response.data)

        body = self.check_body()
        del body["ticker"]
        response = self.put_check(body)
        self.assertEqual(400, response.status_code)
        self.assertIn("ticker", response.data)

    def test_missing_or_non_boolean_checked_is_400(self):
        self.seed_sell_and_buy()
        body = self.check_body()
        del body["checked"]
        response = self.put_check(body)
        self.assertEqual(400, response.status_code)
        self.assertIn("checked", response.data)

        response = self.put_check(self.check_body(checked="true"))
        self.assertEqual(400, response.status_code)
        self.assertIn("checked", response.data)

        response = self.put_check(self.check_body(checked=1))
        self.assertEqual(400, response.status_code)
        self.assertIn("checked", response.data)

    @patch("funds.portfolio.portfolio.write_version_summary.delay")
    def test_put_rejects_the_previous_version_after_create_new_versions(self, delay):
        self.seed_sell_and_buy()
        response = self.put_check(self.check_body())
        self.assertEqual(200, response.status_code)

        create_new_versions(self.portfolio)
        self.portfolio.refresh_from_db()
        listed = self.get_list()
        aapl = next(item for item in listed.data["items"] if item["ticker"] == "AAPL")
        self.assertFalse(aapl["checked"])

        response = self.put_check(self.check_body())
        self.assertEqual(400, response.status_code)
        self.assertIn("portfolio_version", response.data)

        response = self.put_check(
            self.check_body(portfolio_version=str(self.portfolio.active_version.pk))
        )
        self.assertEqual(200, response.status_code)
        listed = self.get_list()
        aapl = next(item for item in listed.data["items"] if item["ticker"] == "AAPL")
        self.assertTrue(aapl["checked"])
