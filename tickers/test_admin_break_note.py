import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

from django.contrib.admin.sites import AdminSite
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from accounts.models import Account
from funds.admin import FundVersionAllocationAdmin, FundVersionAllocationInline
from funds.models import Fund, FundVersion, FundVersionAllocation, Portfolio
from funds.portfolio.models import PortfolioVersion
from holdings.models import HoldingAccount, HoldingAccountPosition
from tickers.admin_break_note import (
    bars_from_sources,
    confidence_break_html,
    render_range_reading,
)
from tickers.break_note import RangeReading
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


def _reading(**overrides: object) -> RangeReading:
    values: dict[str, object] = {
        "period": "weekly",
        "high": Decimal("12.50"),
        "low": Decimal("9.50"),
        "price": Decimal("10"),
        "high_delta": Decimal("2.50"),
        "high_delta_percent": Decimal("0.25"),
        "low_delta": Decimal("-0.50"),
        "low_delta_percent": Decimal("-0.05"),
        "upside": Decimal("0.15"),
        "downside": Decimal("0.37"),
        "inside": Decimal("0.48"),
        "count": 62,
    }
    values.update(overrides)
    return RangeReading(**values)  # pyright: ignore[reportArgumentType]


class BarsFromSourcesTests(SimpleTestCase):
    def test_iso_dates_become_days(self):
        bars = bars_from_sources([_day(datetime.date(2024, 1, 2), "11")])
        self.assertEqual(datetime.date(2024, 1, 2), bars[0]["date"])
        self.assertEqual(11.0, bars[0]["close"])


class RenderRangeReadingTests(SimpleTestCase):
    def test_the_cell_shows_the_range_and_the_three_chances(self):
        html = render_range_reading(_reading())
        self.assertIn("↑ 15%", html)
        self.assertIn("12.50 +2.50 (+25.0%)", html)
        self.assertIn("↓ 37%", html)
        self.assertIn("9.50 -0.50 (-5.0%)", html)
        self.assertIn("48% inside", html)

    def test_an_unseen_setup_still_shows_the_range(self):
        html = render_range_reading(
            _reading(upside=None, downside=None, inside=None, count=0)
        )
        self.assertIn("unseen", html)
        self.assertIn("12.50", html)
        self.assertIn("9.50", html)
        self.assertNotIn("15%", html)


class ConfidenceBreakHtmlTests(SimpleTestCase):
    def test_missing_bars_are_a_dash(self):
        ticker = SimpleNamespace(symbol="GGN", current_price=Decimal("10"))
        with patch(
            "tickers.admin_break_note.load_daily_bars",
            return_value=[],
        ):
            self.assertEqual(
                "—",
                confidence_break_html(
                    ticker,  # pyright: ignore[reportArgumentType]
                    "weekly",
                ),
            )

    def test_a_store_error_does_not_raise(self):
        ticker = SimpleNamespace(symbol="GGN", current_price=Decimal("10"))
        with patch(
            "tickers.admin_break_note.load_daily_bars",
            side_effect=RuntimeError("elastic down"),
        ):
            self.assertEqual(
                "—",
                confidence_break_html(
                    ticker,  # pyright: ignore[reportArgumentType]
                    "weekly",
                ),
            )

    def test_stored_bars_render_the_range_beside_the_price(self):
        hits = [
            _day(datetime.date(2024, 1, 2), "11"),
            _day(datetime.date(2024, 1, 8), "11.5"),
            _day(datetime.date(2024, 1, 15), "12"),
            _day(datetime.date(2024, 1, 22), "9"),
            _day(datetime.date(2024, 6, 3), "13"),
        ]
        ticker = SimpleNamespace(symbol="GGN", current_price=Decimal("10"))
        with patch(
            "tickers.admin_break_note.load_daily_bars",
            return_value=_bars(hits),
        ) as load:
            weekly = confidence_break_html(
                ticker,  # pyright: ignore[reportArgumentType]
                "weekly",
                as_of=datetime.date(2024, 6, 4),
            )
            quarterly = confidence_break_html(
                ticker,  # pyright: ignore[reportArgumentType]
                "quarterly",
                as_of=datetime.date(2024, 6, 4),
            )
        self.assertEqual(2, load.call_count)
        self.assertIn("inside", weekly)
        self.assertIn("↑", weekly)
        self.assertIn("↓", weekly)
        self.assertIn("inside", quarterly)

    def test_a_cache_loads_the_bars_once(self):
        hits = [
            _day(datetime.date(2024, 1, 2), "11"),
            _day(datetime.date(2024, 1, 8), "11.5"),
            _day(datetime.date(2024, 1, 15), "12"),
            _day(datetime.date(2024, 1, 22), "9"),
            _day(datetime.date(2024, 6, 3), "13"),
        ]
        ticker = SimpleNamespace(symbol="GGN", current_price=Decimal("10"))
        cache: dict[str, object] = {}
        with patch(
            "tickers.admin_break_note.load_daily_bars",
            return_value=_bars(hits),
        ) as load:
            confidence_break_html(
                ticker,  # pyright: ignore[reportArgumentType]
                "weekly",
                as_of=datetime.date(2024, 6, 4),
                cache=cache,
            )
            confidence_break_html(
                ticker,  # pyright: ignore[reportArgumentType]
                "monthly",
                as_of=datetime.date(2024, 6, 4),
                cache=cache,
            )
        self.assertEqual(1, load.call_count)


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
        self.ticker = Ticker.objects.create(symbol="GGN", current_price=Decimal("10"))
        self.site = AdminSite()
        portfolio = Portfolio.objects.create(name="Main", owner=self.user)
        holding_account = HoldingAccount.objects.create(
            owner=self.user,
            portfolio=portfolio,
            name="Fidelity",
            number="111",
        )
        HoldingAccountPosition.objects.create(
            holding_account=holding_account,
            ticker_symbol="GGN",
            ticker=self.ticker,
            quantity=Decimal("2"),
        )
        portfolio_version = PortfolioVersion.objects.create(
            portfolio=portfolio,
            active=True,
            shares=10000,
            start_cash=Decimal("0"),
            start_value=Decimal("20"),
        )
        fund = Fund.objects.create(name="Income", owner=self.user, portfolio=portfolio)
        self.version = FundVersion.objects.create(
            fund=fund,
            portfolio_version=portfolio_version,
            shares=1000,
        )
        self.allocation = FundVersionAllocation.objects.create(
            version=self.version, ticker=self.ticker, shares=10
        )

    def test_ticker_change_page_omits_the_break_note(self):
        store = _store()
        with (
            patch.object(
                Ticker, "daily", new_callable=PropertyMock, return_value=store
            ),
            patch.object(Ticker, "info", new_callable=PropertyMock, return_value=store),
        ):
            response = self.client.get(
                reverse("admin:tickers_ticker_change", args=[self.ticker.pk])
            )
        self.assertEqual(200, response.status_code)
        self.assertNotContains(response, "Monday break note")
        self.assertNotContains(response, "Week range")

    def test_allocation_admin_renders_the_confidence_reading(self):
        admin = FundVersionAllocationAdmin(FundVersionAllocation, self.site)
        with patch(
            "funds.admin.confidence_break_html",
            return_value="WEEKLY CELL",
        ) as render:
            self.assertEqual("WEEKLY CELL", admin.weekly_break(self.allocation))
        render.assert_called_once()
        self.assertEqual(self.ticker, render.call_args.args[0])
        self.assertEqual("weekly", render.call_args.args[1])

    def test_inline_renders_the_confidence_reading(self):
        inline = FundVersionAllocationInline(FundVersion, self.site)
        inline._break_cache = {}
        with patch(
            "funds.admin.confidence_break_html",
            return_value="MONTHLY CELL",
        ) as render:
            self.assertEqual("MONTHLY CELL", inline.monthly_break(self.allocation))
        render.assert_called_once()
        self.assertEqual("monthly", render.call_args.args[1])
        self.assertIs(inline._break_cache, render.call_args.kwargs["cache"])

    def test_fund_version_page_shows_the_reading_beside_confidence(self):
        hits = [
            _day(datetime.date(2024, 1, 2), "11"),
            _day(datetime.date(2024, 1, 8), "11.5"),
            _day(datetime.date(2024, 1, 15), "12"),
            _day(datetime.date(2024, 1, 22), "9"),
            _day(datetime.date(2024, 6, 3), "13"),
        ]
        with patch(
            "tickers.admin_break_note.load_daily_bars",
            return_value=_bars(hits),
        ):
            response = self.client.get(
                reverse(
                    "admin:funds_fundversion_change",
                    args=[self.version.pk],
                )
            )
        self.assertEqual(200, response.status_code)
        self.assertContains(response, "Weekly confidence")
        self.assertContains(response, "Week range")
        self.assertContains(response, "Month range")
        self.assertContains(response, "inside")
        self.assertNotContains(response, "Monday break note")

    def test_allocation_page_shows_the_reading_beside_confidence(self):
        hits = [
            _day(datetime.date(2024, 1, 2), "11"),
            _day(datetime.date(2024, 1, 8), "11.5"),
            _day(datetime.date(2024, 1, 15), "12"),
            _day(datetime.date(2024, 1, 22), "9"),
            _day(datetime.date(2024, 6, 3), "13"),
        ]
        with patch(
            "tickers.admin_break_note.load_daily_bars",
            return_value=_bars(hits),
        ):
            response = self.client.get(
                reverse(
                    "admin:funds_fundversionallocation_change",
                    args=[self.allocation.pk],
                )
            )
        self.assertEqual(200, response.status_code)
        self.assertContains(response, "Weekly confidence")
        self.assertContains(response, "Week range")
        self.assertContains(response, "inside")
        self.assertNotContains(response, "Monday break note")
