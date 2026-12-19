import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

from django.contrib.admin.sites import AdminSite
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from accounts.models import Account
from funds.admin import FundVersionAdmin, FundVersionAllocationAdmin
from funds.models import Fund, FundVersion, FundVersionAllocation, Portfolio
from tickers.admin import TickerAdmin
from tickers.admin_break_note import (
    bars_from_sources,
    monday_break_note_html,
    monday_break_notes_html,
    render_break_notes,
)
from tickers.break_note import note_from_rates
from tickers.models import Ticker


def _day(
    day: datetime.date, close: str, *, low: str = "9", high: str = "12"
) -> dict[str, object]:
    return {
        "date": f"{day.isoformat()}T00:00:00-05:00",
        "doc": {
            "Open": 10.0,
            "High": float(high),
            "Low": float(low),
            "Close": float(close),
        },
    }


def _bars(hits: list[dict[str, object]]) -> list[dict[str, object]]:
    return bars_from_sources(hits)


class BarsFromSourcesTests(SimpleTestCase):
    def test_iso_dates_become_days(self):
        bars = bars_from_sources([_day(datetime.date(2024, 1, 2), "11")])
        self.assertEqual(datetime.date(2024, 1, 2), bars[0]["date"])
        self.assertEqual(11.0, bars[0]["close"])


class RenderBreakNotesTests(SimpleTestCase):
    def test_the_table_shows_the_summary_and_the_look(self):
        weekly = note_from_rates(
            symbol="GGN",
            period="weekly",
            count=45,
            upside=Decimal("0.400"),
            downside=Decimal("0.289"),
            none=Decimal("0.311"),
            base_upside=Decimal("0.285"),
            base_downside=Decimal("0.204"),
            base_none=Decimal("0.511"),
        )
        html = render_break_notes([weekly], datetime.date(2026, 12, 19))
        self.assertIn("Finished bars as of 2026-12-19", html)
        self.assertIn("This does not change confidence.", html)
        self.assertIn(weekly.summary, html)
        self.assertIn("prior high", html)
        self.assertIn(weekly.look.split(" After ")[0], html)
        self.assertIn("Weekly", html)


class MondayBreakNoteHtmlTests(SimpleTestCase):
    def test_missing_bars_are_named(self):
        ticker = SimpleNamespace(symbol="GGN")
        with patch(
            "tickers.admin_break_note.load_daily_bars",
            return_value=[],
        ):
            self.assertEqual(
                "No daily bars are stored for this ticker.",
                monday_break_note_html(ticker),  # pyright: ignore[reportArgumentType]
            )

    def test_a_store_error_does_not_raise(self):
        ticker = SimpleNamespace(symbol="GGN")
        with patch(
            "tickers.admin_break_note.load_daily_bars",
            side_effect=RuntimeError("elastic down"),
        ):
            self.assertEqual(
                "Daily bars are unavailable.",
                monday_break_note_html(ticker),  # pyright: ignore[reportArgumentType]
            )

    def test_stored_bars_render_three_horizons(self):
        hits = [
            _day(datetime.date(2024, 1, 2), "11"),
            _day(datetime.date(2024, 1, 8), "11.5"),
            _day(datetime.date(2024, 1, 15), "12"),
            _day(datetime.date(2024, 1, 22), "9"),
            _day(datetime.date(2024, 6, 3), "13"),
        ]
        ticker = SimpleNamespace(symbol="GGN")
        with patch(
            "tickers.admin_break_note.load_daily_bars",
            return_value=_bars(hits),
        ):
            html = monday_break_note_html(
                ticker,  # pyright: ignore[reportArgumentType]
                as_of=datetime.date(2024, 6, 4),
            )
        self.assertIn("Weekly", html)
        self.assertIn("Monthly", html)
        self.assertIn("Quarterly", html)
        self.assertIn("GGN weekly", html)

    def test_several_tickers_are_headed_by_symbol(self):
        empty = SimpleNamespace(symbol="NEM")
        with patch(
            "tickers.admin_break_note.load_daily_bars",
            return_value=[],
        ):
            html = monday_break_notes_html(
                [empty],  # pyright: ignore[reportArgumentType]
                as_of=datetime.date(2024, 6, 4),
            )
        self.assertIn("<h3>NEM</h3>", html)
        self.assertIn("No daily bars are stored for this ticker.", html)


def _store(*, hits=(), latest=None):
    store = Mock()
    store.search.return_value = SimpleNamespace(hits=list(hits))
    store.latest.return_value = latest
    return store


class AdminBreakNotePageTests(TestCase):
    def setUp(self):
        self.user = Account.objects.create_superuser(
            "admin", "admin@example.com", "password"
        )
        self.client.force_login(self.user)
        self.ticker = Ticker.objects.create(symbol="GGN")
        self.site = AdminSite()

    def test_ticker_change_page_shows_the_monday_note(self):
        hits = [
            _day(datetime.date(2024, 1, 2), "11"),
            _day(datetime.date(2024, 1, 8), "11.5"),
            _day(datetime.date(2024, 1, 15), "12"),
            _day(datetime.date(2024, 1, 22), "9"),
            _day(datetime.date(2024, 6, 3), "13"),
        ]
        store = _store()
        with (
            patch.object(
                Ticker, "daily", new_callable=PropertyMock, return_value=store
            ),
            patch.object(Ticker, "info", new_callable=PropertyMock, return_value=store),
            patch(
                "tickers.admin_break_note.load_daily_bars",
                return_value=_bars(hits),
            ),
        ):
            response = self.client.get(
                reverse("admin:tickers_ticker_change", args=[self.ticker.pk])
            )
        self.assertEqual(200, response.status_code)
        self.assertContains(response, "Monday break note")
        self.assertContains(response, "Finished bars as of")
        self.assertContains(response, "Weekly")
        self.assertContains(response, "Monthly")
        self.assertContains(response, "Quarterly")

    def test_ticker_admin_renders_the_note(self):
        admin = TickerAdmin(Ticker, self.site)
        with patch(
            "tickers.admin.monday_break_note_html",
            return_value="WEEKLY NOTE",
        ):
            self.assertEqual("WEEKLY NOTE", admin.monday_break_note(self.ticker))

    def test_allocation_admin_renders_the_note(self):
        portfolio = Portfolio.objects.create(name="Main", owner=self.user)
        fund = Fund.objects.create(name="Income", owner=self.user, portfolio=portfolio)
        version = FundVersion.objects.create(fund=fund)
        allocation = FundVersionAllocation.objects.create(
            version=version, ticker=self.ticker
        )
        admin = FundVersionAllocationAdmin(FundVersionAllocation, self.site)
        with patch(
            "funds.admin.monday_break_note_html",
            return_value="ALLOCATION NOTE",
        ) as render:
            self.assertEqual("ALLOCATION NOTE", admin.monday_break_note(allocation))
        render.assert_called_once_with(self.ticker)

    def test_fund_version_admin_lists_allocation_notes(self):
        portfolio = Portfolio.objects.create(name="Main", owner=self.user)
        fund = Fund.objects.create(name="Income", owner=self.user, portfolio=portfolio)
        version = FundVersion.objects.create(fund=fund)
        FundVersionAllocation.objects.create(
            version=version, ticker=self.ticker, shares=10
        )
        admin = FundVersionAdmin(FundVersion, self.site)
        with patch(
            "funds.admin.monday_break_notes_html",
            return_value="VERSION NOTES",
        ) as render:
            self.assertEqual("VERSION NOTES", admin.monday_break_notes(version))
        tickers = list(render.call_args.args[0])
        self.assertEqual([self.ticker], tickers)
