import datetime
from decimal import Decimal
from unittest.mock import patch

import pytz
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from accounts.models import Account
from funds.models import Fund, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio, PortfolioVersion
from funds.portfolio.portfolio import create_new_versions
from funds.portfolio.version_figures import current_cost_basis, start_cost_basis
from funds.portfolio.version_summary import (
    deterministic_version_summary,
    portfolio_version_report,
    summarize_portfolio_version,
    version_summary_context,
    write_version_summary,
)
from holdings.account import cost_basis_as_of, sync_positions
from holdings.models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountDocument,
    HoldingAccountGeneration,
    HoldingAccountPosition,
    HoldingAccountSale,
)
from holdings.positions.position_set import PositionSet
from tickers.models import Ticker


class VersionSummaryTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(
            username="GGreggs",
            first_name="Greg",
            last_name="Greggs",
            email="ggreggs@example.com",
        )
        self.portfolio = Portfolio.objects.create(owner=self.account, name="Main")
        self.holding_account = HoldingAccount.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Fidelity",
            number="111",
        )
        self.position = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker_symbol="AAPL",
            quantity=Decimal("10"),
            cost_basis=Decimal("100"),
        )
        started = pytz.utc.localize(datetime.datetime(2026, 11, 1, 12, 0, 0))
        ended = pytz.utc.localize(datetime.datetime(2026, 12, 1, 12, 0, 0))
        self.version = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=True,
            started_at=started,
            ended_at=ended,
            shares=10000,
            start_cash=Decimal("100"),
            start_value=Decimal("500"),
            end_cash=Decimal("120"),
            end_value=Decimal("550"),
        )
        self.portfolio.active_version = self.version
        self.portfolio.save(update_fields=["active_version"])
        self.fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Growth",
        )
        self.fund_version = FundVersion.objects.create(
            fund=self.fund,
            portfolio_version=self.version,
            active=True,
            portfolio_shares=1000,
            shares=1000,
            start_value=Decimal("500"),
            end_value=Decimal("550"),
        )
        self.fund.active_version = self.fund_version
        self.fund.save(update_fields=["active_version"])
        parent_started = pytz.utc.localize(datetime.datetime(2026, 10, 1, 12, 0, 0))
        self.parent_version = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=False,
            started_at=parent_started,
            ended_at=started,
            shares=10000,
            start_cash=Decimal("80"),
            start_value=Decimal("400"),
            end_cash=Decimal("100"),
            end_value=Decimal("500"),
        )
        self.version.parent = self.parent_version
        self.version.save(update_fields=["parent"])
        self.parent_fund_version = FundVersion.objects.create(
            fund=self.fund,
            portfolio_version=self.parent_version,
            portfolio_shares=900,
            version_action=FundVersion.VersionAction.HOLD,
            modify_shares=0,
            shares=1000,
            start_value=Decimal("400"),
            end_value=Decimal("500"),
        )
        self.fund_version.version_action = FundVersion.VersionAction.HOLD_AND_ADD
        self.fund_version.modify_shares = 25
        self.fund_version.save(update_fields=["version_action", "modify_shares"])
        self.ticker = Ticker.objects.create(
            symbol="AAPL", current_price=Decimal("12.5")
        )
        Ticker.objects.create(symbol="MSFT", current_price=Decimal("10"))
        Ticker.objects.create(symbol="WM", current_price=Decimal("20"))
        FundVersionAllocation.objects.create(
            version=self.parent_fund_version,
            ticker=self.ticker,
            version_action=FundVersionAllocation.VersionAction.FLOAT,
            shares=80,
        )
        FundVersionAllocation.objects.create(
            version=self.parent_fund_version,
            ticker_id="MSFT",
            version_action=FundVersionAllocation.VersionAction.FLOAT,
            shares=10,
        )
        FundVersionAllocation.objects.create(
            version=self.parent_fund_version,
            ticker_id="WM",
            version_action=FundVersionAllocation.VersionAction.FLOAT,
            shares=4,
        )
        FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker=self.ticker,
            version_action=FundVersionAllocation.VersionAction.HOLD,
            modify_shares=0,
            shares=100,
        )
        FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker_id="MSFT",
            version_action=FundVersionAllocation.VersionAction.FLOAT,
            shares=10,
        )
        FundVersionAllocation.objects.create(
            version=self.fund_version,
            ticker_id="WM",
            version_action=FundVersionAllocation.VersionAction.FLOAT,
            shares=5,
        )

        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=datetime.date(2026, 11, 15),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("2"),
            price=Decimal("12.5"),
        )
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=datetime.date(2026, 11, 20),
            action=HoldingAccountAction.Action.SELL,
            quantity=Decimal("1"),
            price=Decimal("13"),
        )
        HoldingAccountGeneration.objects.create(
            position=self.position,
            date=datetime.date(2026, 11, 25),
            event=HoldingAccountGeneration.Event.DIVIDEND,
            amount=Decimal("1.25"),
            cost_basis=Decimal("0"),
        )
        # Outside the version window — must not appear in context.
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=datetime.date(2026, 10, 1),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("99"),
            price=Decimal("1"),
        )

    def test_context_includes_actions_and_dividends_in_window(self):
        context = version_summary_context(self.version)
        self.assertEqual("Main", context["portfolio"])
        self.assertEqual("50", context["change"])
        self.assertEqual(1, len(context["funds"]))
        self.assertEqual("Growth", context["funds"][0]["fund"])

        actions = context["position_actions"]
        self.assertEqual(2, len(actions))
        self.assertEqual(
            ["buy", "sell"],
            [row["action"] for row in actions],
        )
        self.assertEqual("AAPL", actions[0]["ticker"])
        self.assertEqual(Decimal("2"), Decimal(actions[0]["quantity"]))

        generations = context["position_generations"]
        self.assertEqual(1, len(generations))
        self.assertEqual("dividend", generations[0]["event"])
        self.assertEqual(Decimal("1.25"), Decimal(generations[0]["amount"]))
        self.assertEqual(["Growth"], generations[0]["funds"])
        self.assertEqual(
            Decimal("1.25"),
            Decimal(context["generation_totals"]["dividend"]),
        )

        fund = context["funds"][0]
        self.assertEqual("HOLD_AND_ADD", fund["version_action"])
        self.assertEqual(25, fund["modify_shares"])
        self.assertEqual(900, fund["parent_portfolio_shares"])
        self.assertEqual(100, fund["share_delta"])
        self.assertEqual(Decimal("25"), Decimal(context["buy_notional"]))
        self.assertEqual(Decimal("13"), Decimal(context["sell_notional"]))
        self.assertEqual(["Growth"], actions[0]["funds"])
        self.assertEqual(Decimal("25"), Decimal(actions[0]["notional"]))

        by_ticker = {row["ticker"]: row for row in context["allocation_actions"]}
        self.assertEqual({"AAPL", "WM"}, set(by_ticker))
        self.assertEqual("HOLD", by_ticker["AAPL"]["version_action"])
        self.assertEqual(20, by_ticker["AAPL"]["share_delta"])
        self.assertEqual(1, by_ticker["WM"]["share_delta"])
        self.assertEqual(
            portfolio_version_report(self.version),
            version_summary_context(self.version),
        )

    def test_report_includes_sale_dividend_and_basis_figures(self):
        self.version.active = False
        self.version.save(update_fields=["active"])
        HoldingAccountSale.objects.create(
            position=self.position,
            quantity=Decimal("1"),
            purchase_date=datetime.date(2026, 10, 1),
            purchase_price=Decimal("1"),
            sale_date=datetime.date(2026, 11, 20),
            sale_price=Decimal("13"),
        )
        HoldingAccountGeneration.objects.create(
            position=self.position,
            date=datetime.date(2026, 11, 26),
            event=HoldingAccountGeneration.Event.INTEREST,
            amount=Decimal("0.40"),
            cost_basis=Decimal("0"),
        )
        # Sync rewrites the MSFT buy into post-distribution units: 20 shares
        # at 5. Remaining cost after the 5-share sale is 75.
        msft = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker_symbol="MSFT",
            quantity=Decimal("15"),
            cost_basis=Decimal("75"),
        )
        HoldingAccountAction.objects.create(
            position=msft,
            purchased_on=datetime.date(2026, 11, 5),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("20"),
            price=Decimal("5"),
        )
        HoldingAccountAction.objects.create(
            position=msft,
            purchased_on=datetime.date(2026, 11, 18),
            action=HoldingAccountAction.Action.SELL,
            quantity=Decimal("5"),
            price=Decimal("6"),
        )
        HoldingAccountDocument.objects.create(
            holding_account=self.holding_account,
            document="statement-01312026-positions.csv",
            document_type=HoldingAccountDocument.DocumentType.STATEMENT,
        )
        report = portfolio_version_report(self.version)
        self.assertFalse(report["active"])
        self.assertEqual(Decimal("13"), Decimal(report["sale_revenue"]))
        self.assertEqual(Decimal("1.25"), Decimal(report["dividend_revenue"]))
        self.assertEqual(Decimal("99"), Decimal(report["start_cost_basis"]))
        self.assertEqual(Decimal("198"), Decimal(report["current_cost_basis"]))
        self.assertEqual(Decimal("99"), Decimal(report["cost_basis_change"]))
        self.assertEqual(Decimal("-49"), Decimal(report["value_change_ex_basis"]))
        self.assertEqual(
            Decimal("99"),
            cost_basis_as_of(
                self.holding_account,
                datetime.date(2026, 10, 31),
                symbols=["AAPL", "MSFT", "WM"],
            ),
        )
        self.assertEqual(
            Decimal("198"),
            cost_basis_as_of(
                self.holding_account,
                datetime.date(2026, 12, 1),
                symbols=["AAPL", "MSFT", "WM"],
            ),
        )

    def test_open_version_cost_basis_matches_ticker_symbol(self):
        self.version.ended_at = None
        self.version.save(update_fields=["ended_at"])
        self.assertIsNone(self.position.ticker)
        report = portfolio_version_report(self.version)
        self.assertTrue(report["active"])
        self.assertEqual(Decimal("99"), Decimal(report["start_cost_basis"]))
        self.assertEqual(Decimal("123"), Decimal(report["current_cost_basis"]))
        self.version.active = False
        self.version.ended_at = pytz.utc.localize(
            datetime.datetime(2026, 12, 1, 12, 0, 0)
        )
        self.version.save(update_fields=["active", "ended_at"])
        self.assertEqual(
            start_cost_basis(self.version),
            Decimal("99.00000000"),
        )
        self.assertEqual(
            current_cost_basis(self.version),
            Decimal("123.00000000"),
        )

    def test_statement_opening_buy_counts_before_statement_date(self):
        statement_position = HoldingAccountPosition.objects.create(
            holding_account=self.holding_account,
            ticker_symbol="WM",
            quantity=Decimal("4"),
            cost_basis=Decimal("80"),
        )
        HoldingAccountAction.objects.create(
            position=statement_position,
            purchased_on=datetime.date(2026, 11, 30),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("4"),
            price=Decimal("20"),
        )
        HoldingAccountDocument.objects.create(
            holding_account=self.holding_account,
            document="statement-11302026-positions.csv",
            document_type=HoldingAccountDocument.DocumentType.STATEMENT,
        )
        self.version.active = False
        self.version.save(update_fields=["active"])
        report = portfolio_version_report(self.version)
        self.assertEqual(Decimal("179"), Decimal(report["start_cost_basis"]))
        self.assertEqual(
            Decimal("179"),
            cost_basis_as_of(
                self.holding_account,
                datetime.date(2026, 10, 31),
                symbols=["AAPL", "MSFT", "WM"],
            ),
        )

    def test_renamed_allocation_resolves_old_symbol_without_double_count(self):
        Ticker.objects.create(symbol="OLD", current_price=Decimal("40"))
        Ticker.objects.create(symbol="NEW", current_price=Decimal("40"))
        positions = PositionSet()
        _ = positions.add_buy(
            "OLD",
            datetime.date(2026, 4, 1),
            Decimal("10"),
            Decimal("20"),
        )
        sync_positions(self.holding_account, positions)
        positions.add_split("OLD", "NEW", Decimal("5"))
        sync_positions(self.holding_account, positions)

        self.parent_fund_version.allocations.all().delete()
        FundVersionAllocation.objects.create(
            version=self.parent_fund_version,
            ticker_id="OLD",
            version_action=FundVersionAllocation.VersionAction.FLOAT,
            shares=80,
        )
        self.parent_version.active = False
        self.parent_version.save(update_fields=["active"])

        self.assertEqual(
            Decimal("200.00000000"),
            start_cost_basis(self.parent_version),
        )
        self.assertEqual(
            Decimal("200.00000000"),
            current_cost_basis(self.parent_version),
        )
        self.assertEqual(
            Decimal("200"),
            cost_basis_as_of(
                self.holding_account,
                datetime.date(2026, 9, 30),
                symbols=["OLD"],
            ),
        )

        FundVersionAllocation.objects.create(
            version=self.parent_fund_version,
            ticker_id="NEW",
            version_action=FundVersionAllocation.VersionAction.FLOAT,
            shares=20,
        )
        self.assertEqual(
            Decimal("200.00000000"),
            start_cost_basis(self.parent_version),
        )
        self.assertEqual(
            Decimal("200.00000000"),
            current_cost_basis(self.parent_version),
        )

    def test_version_list_cost_basis_queries_stay_bounded(self):
        self.version.active = False
        self.version.save(update_fields=["active"])
        versions = [self.parent_version, self.version]
        with CaptureQueriesContext(connection) as captured:
            for version in versions:
                _ = start_cost_basis(version)
                _ = current_cost_basis(version)
        self.assertLessEqual(len(captured), 12)

    def test_open_version_includes_actions_after_the_start_date(self):
        self.version.ended_at = None
        self.version.save(update_fields=["ended_at"])
        HoldingAccountAction.objects.create(
            position=self.position,
            purchased_on=datetime.date(2026, 12, 15),
            action=HoldingAccountAction.Action.BUY,
            quantity=Decimal("1"),
            price=Decimal("10"),
        )
        report = portfolio_version_report(self.version)
        dates = [row["date"] for row in report["position_actions"]]
        self.assertIn("2026-12-15", dates)
        self.assertNotIn("2026-10-01", dates)
        self.assertIsNone(report["ended_at"])

    def test_version_without_parent_keeps_non_float_allocations(self):
        self.version.parent = None
        self.version.save(update_fields=["parent"])
        report = portfolio_version_report(self.version)
        tickers = {row["ticker"] for row in report["allocation_actions"]}
        self.assertEqual({"AAPL"}, tickers)
        self.assertIsNone(report["funds"][0]["share_delta"])

    def test_deterministic_summary_mentions_actions_and_dividends(self):
        summary = deterministic_version_summary(self.version)
        self.assertIn("Main", summary)
        self.assertIn("buy", summary)
        self.assertIn("AAPL", summary)
        self.assertIn("sell", summary)
        self.assertIn("dividend", summary)

    def test_summarize_none_version(self):
        self.assertEqual(
            "There was no previous portfolio version to describe.",
            summarize_portfolio_version(None),
        )

    @override_settings(XAI_API_KEY="")
    def test_summarize_falls_back_without_api_key(self):
        summary = summarize_portfolio_version(self.version)
        self.assertIn("Main", summary)
        self.assertIn("dividend", summary)
        self.assertIn("1.25", summary)

    @override_settings(
        XAI_API_KEY="test-key",
        XAI_API_URL="https://api.x.ai/v1/responses",
        XAI_MODEL="grok-4.7",
        XAI_REASONING_EFFORT="low",
    )
    @patch("funds.portfolio.version_summary.requests.post")
    def test_summarize_uses_ai_when_keyed(self, post):
        post.return_value.raise_for_status.return_value = None
        post.return_value.json.return_value = {
            "output": [
                {
                    "type": "message",
                    "content": [
                        {"type": "output_text", "text": "AI wrote this summary."},
                    ],
                },
            ],
        }
        summary = summarize_portfolio_version(self.version)
        self.assertEqual("AI wrote this summary.", summary)
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual("https://api.x.ai/v1/responses", args[0])
        self.assertEqual("Bearer test-key", kwargs["headers"]["Authorization"])
        self.assertEqual("grok-4.7", kwargs["json"]["model"])
        self.assertFalse(kwargs["json"]["store"])
        self.assertEqual({"effort": "low"}, kwargs["json"]["reasoning"])
        content = kwargs["json"]["input"][1]["content"]
        self.assertIn("position_actions", content)
        self.assertIn("allocation_actions", content)
        self.assertIn("share_delta", content)

    @override_settings(
        XAI_API_KEY="test-key",
        XAI_API_URL="https://api.x.ai/v1/responses",
        XAI_MODEL="grok-4.7",
    )
    @patch("funds.portfolio.version_summary.requests.post")
    def test_summarize_falls_back_when_ai_response_has_no_text(self, post):
        post.return_value.raise_for_status.return_value = None
        post.return_value.json.return_value = {"output": []}
        summary = summarize_portfolio_version(self.version)
        self.assertIn("Main", summary)
        self.assertIn("dividend", summary)


class CreateNewVersionsSummaryTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(
            username="GGreggs",
            first_name="Greg",
            last_name="Greggs",
            email="ggreggs@example.com",
        )
        self.portfolio = Portfolio.objects.create(owner=self.account, name="Main")
        HoldingAccount.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Fidelity",
            number="111",
        )
        started = pytz.utc.localize(datetime.datetime(2026, 11, 1, 12, 0, 0))
        self.previous = PortfolioVersion.objects.create(
            portfolio=self.portfolio,
            active=True,
            started_at=started,
            shares=10000,
            start_cash=Decimal("100"),
            start_value=Decimal("500"),
        )
        self.portfolio.active_version = self.previous
        self.portfolio.save(update_fields=["active_version"])
        self.fund = Fund.objects.create(
            owner=self.account,
            portfolio=self.portfolio,
            name="Growth",
        )
        fund_version = FundVersion.objects.create(
            fund=self.fund,
            portfolio_version=self.previous,
            active=True,
            portfolio_shares=1000,
            shares=1000,
            start_value=Decimal("500"),
        )
        self.fund.active_version = fund_version
        self.fund.save(update_fields=["active_version"])

    @override_settings(XAI_API_KEY="")
    @patch("funds.portfolio.portfolio.write_version_summary.delay")
    def test_create_new_versions_enqueues_summary_for_previous(self, delay):
        new_version = create_new_versions(self.portfolio)
        self.previous.refresh_from_db()
        self.assertFalse(self.previous.active)
        self.assertEqual("", self.previous.version_summary)
        self.assertEqual("", new_version.version_summary)
        delay.assert_called_once()
        queued = delay.call_args.args[0]
        self.assertEqual(self.previous.pk, queued.pk)

    @override_settings(XAI_API_KEY="")
    def test_write_version_summary_job_fills_summary(self):
        write_version_summary(self.previous)
        self.previous.refresh_from_db()
        self.assertNotEqual("", self.previous.version_summary)
        self.assertIn("Main", self.previous.version_summary)

    @patch("funds.portfolio.portfolio.write_version_summary.delay")
    def test_create_new_versions_without_previous_leaves_summary_empty(self, delay):
        portfolio = Portfolio.objects.create(owner=self.account, name="Fresh")
        HoldingAccount.objects.create(
            owner=self.account,
            portfolio=portfolio,
            name="Cash",
            number="222",
        )
        new_version = create_new_versions(portfolio)
        self.assertEqual("", new_version.version_summary)
        delay.assert_not_called()
