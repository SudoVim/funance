import datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from tickers.candles import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    candle_chart,
    parse_limit,
    parse_period,
)
from tickers.models import Ticker


def _bar(
    day: datetime.date, close: str, *, low: str = "9", high: str = "12"
) -> dict[str, object]:
    return {
        "date": day,
        "open": Decimal("10"),
        "high": Decimal(high),
        "low": Decimal(low),
        "close": Decimal(close),
    }


class ParseCandleQueryTests(SimpleTestCase):
    def test_period_defaults_to_weekly(self):
        self.assertEqual("weekly", parse_period(None))
        self.assertEqual("monthly", parse_period("monthly"))

    def test_invalid_period_is_rejected(self):
        with self.assertRaises(ValidationError) as raised:
            parse_period("daily")
        self.assertIn("period", raised.exception.detail)

    def test_limit_defaults_and_caps(self):
        self.assertEqual(DEFAULT_LIMIT, parse_limit(None))
        self.assertEqual(12, parse_limit("12"))
        with self.assertRaises(ValidationError):
            parse_limit("0")
        with self.assertRaises(ValidationError):
            parse_limit(str(MAX_LIMIT + 1))
        with self.assertRaises(ValidationError):
            parse_limit("nope")


class CandleChartTests(SimpleTestCase):
    def test_finished_bars_the_open_bar_and_the_last_range(self):
        bars = [
            _bar(datetime.date(2024, 1, 2), "11"),
            _bar(datetime.date(2024, 1, 8), "11"),
            _bar(datetime.date(2024, 1, 15), "11"),
            _bar(datetime.date(2024, 1, 22), "11"),
            _bar(datetime.date(2024, 1, 29), "11", low="9.5", high="12.5"),
            _bar(datetime.date(2024, 2, 5), "8", low="8", high="8.5"),
        ]
        ticker = Ticker(symbol="GGN", current_price=Decimal("10"))
        with patch("tickers.candles.load_daily_bars", return_value=bars):
            payload = candle_chart(
                ticker,
                period="weekly",
                limit=26,
                as_of=datetime.date(2024, 2, 6),
            )
        self.assertEqual("GGN", payload["symbol"])
        self.assertEqual("weekly", payload["period"])
        self.assertEqual(5, len([bar for bar in payload["bars"] if bar["complete"]]))
        self.assertEqual("2024-01-29", payload["bars"][-2]["date"])
        self.assertTrue(payload["bars"][-2]["complete"])
        self.assertEqual("2024-02-05", payload["bars"][-1]["date"])
        self.assertFalse(payload["bars"][-1]["complete"])
        self.assertEqual("12.5", payload["break_levels"]["high"])
        self.assertEqual("9.5", payload["break_levels"]["low"])
        self.assertIn("sample_count", payload["break_probabilities"])

    def test_limit_keeps_the_newest_finished_bars(self):
        bars = [
            _bar(datetime.date(2024, 1, 2), "11"),
            _bar(datetime.date(2024, 1, 8), "11"),
            _bar(datetime.date(2024, 1, 15), "11"),
            _bar(datetime.date(2024, 1, 22), "11"),
        ]
        ticker = Ticker(symbol="GGN", current_price=Decimal("10"))
        with patch("tickers.candles.load_daily_bars", return_value=bars):
            payload = candle_chart(
                ticker,
                period="weekly",
                limit=2,
                as_of=datetime.date(2024, 1, 23),
            )
        finished = [bar for bar in payload["bars"] if bar["complete"]]
        self.assertEqual(
            ["2024-01-08", "2024-01-15"], [bar["date"] for bar in finished]
        )
        self.assertFalse(payload["bars"][-1]["complete"])

    def test_short_history_leaves_probabilities_unavailable(self):
        bars = [
            _bar(datetime.date(2024, 1, 2), "11"),
            _bar(datetime.date(2024, 1, 8), "11"),
        ]
        ticker = Ticker(symbol="GGN", current_price=Decimal("10"))
        with patch("tickers.candles.load_daily_bars", return_value=bars):
            payload = candle_chart(
                ticker,
                period="weekly",
                limit=26,
                as_of=datetime.date(2024, 1, 16),
            )
        self.assertEqual("12", payload["break_levels"]["high"])
        self.assertIsNone(payload["break_probabilities"]["upside"])
        self.assertEqual(0, payload["break_probabilities"]["sample_count"])
        self.assertFalse(payload["break_probabilities"]["available"])

    def test_missing_daily_bars_return_an_empty_chart(self):
        ticker = Ticker(symbol="GGN", current_price=Decimal("10"))
        with patch("tickers.candles.load_daily_bars", return_value=[]):
            payload = candle_chart(
                ticker,
                period="weekly",
                limit=26,
                as_of=datetime.date(2024, 1, 16),
            )
        self.assertEqual([], payload["bars"])
        self.assertIsNone(payload["break_levels"]["high"])
        self.assertFalse(payload["break_probabilities"]["available"])
