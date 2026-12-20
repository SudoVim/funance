import datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import resolve
from knox.models import AuthToken
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Account
from tickers.api import TickerViewSet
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


class TickerCandlesAPITests(TestCase):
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
        self.factory = APIRequestFactory()
        self.ticker = Ticker.objects.create(symbol="AAPL", current_price=Decimal("10"))

    def authenticate(self, request):
        force_authenticate(request, self.account, self.token)

    def test_unauthed(self):
        request = self.factory.get("/api/v1/tickers/AAPL/candles/")
        response = TickerViewSet.as_view({"get": "candles"})(request, symbol="AAPL")
        self.assertEqual(401, response.status_code)

    def test_unknown_symbol_is_404(self):
        request = self.factory.get("/api/v1/tickers/NOPE/candles/")
        self.authenticate(request)
        response = TickerViewSet.as_view({"get": "candles"})(request, symbol="NOPE")
        self.assertEqual(404, response.status_code)

    def test_invalid_period_and_limit_are_400(self):
        request = self.factory.get(
            "/api/v1/tickers/AAPL/candles/",
            {"period": "daily"},
        )
        self.authenticate(request)
        response = TickerViewSet.as_view({"get": "candles"})(request, symbol="AAPL")
        self.assertEqual(400, response.status_code)
        self.assertIn("period", response.data)

        request = self.factory.get(
            "/api/v1/tickers/AAPL/candles/",
            {"limit": "0"},
        )
        self.authenticate(request)
        response = TickerViewSet.as_view({"get": "candles"})(request, symbol="AAPL")
        self.assertEqual(400, response.status_code)
        self.assertIn("limit", response.data)

    def test_store_error_is_503(self):
        request = self.factory.get("/api/v1/tickers/AAPL/candles/")
        self.authenticate(request)
        with patch(
            "tickers.candles.load_daily_bars",
            side_effect=RuntimeError("elastic down"),
        ):
            response = TickerViewSet.as_view({"get": "candles"})(request, symbol="AAPL")
        self.assertEqual(503, response.status_code)
        self.assertEqual("Daily bars are unavailable.", response.data["detail"])

    def test_dotted_symbol_matches_the_candles_route(self):
        match = resolve("/api/v1/tickers/BRK.B/candles/")
        self.assertEqual("BRK.B", match.kwargs["symbol"])
        Ticker.objects.create(symbol="BRK.B", current_price=Decimal("10"))
        request = self.factory.get("/api/v1/tickers/BRK.B/candles/")
        self.authenticate(request)
        with patch("tickers.candles.load_daily_bars", return_value=[]):
            response = TickerViewSet.as_view({"get": "candles"})(
                request, symbol="BRK.B"
            )
        self.assertEqual(200, response.status_code)
        self.assertEqual("BRK.B", response.data["symbol"])

    def test_lowercase_symbol_finds_the_stored_ticker(self):
        request = self.factory.get("/api/v1/tickers/aapl/candles/")
        self.authenticate(request)
        with patch("tickers.candles.load_daily_bars", return_value=[]):
            response = TickerViewSet.as_view({"get": "candles"})(request, symbol="aapl")
        self.assertEqual(200, response.status_code)
        self.assertEqual("AAPL", response.data["symbol"])

    def test_candles_return_bars_and_break_readings(self):
        bars = [
            _bar(datetime.date(2024, 1, 2), "11"),
            _bar(datetime.date(2024, 1, 8), "11.5"),
            _bar(datetime.date(2024, 1, 15), "12"),
            _bar(datetime.date(2024, 1, 22), "9"),
            _bar(datetime.date(2024, 6, 3), "13"),
        ]
        request = self.factory.get(
            "/api/v1/tickers/AAPL/candles/",
            {"period": "weekly", "limit": "26"},
        )
        self.authenticate(request)
        with patch("tickers.candles.load_daily_bars", return_value=bars):
            response = TickerViewSet.as_view({"get": "candles"})(request, symbol="AAPL")
        self.assertEqual(200, response.status_code)
        self.assertEqual("AAPL", response.data["symbol"])
        self.assertEqual("weekly", response.data["period"])
        self.assertTrue(response.data["bars"])
        self.assertIn("complete", response.data["bars"][0])
        self.assertIn("high", response.data["break_levels"])
        self.assertIn("sample_count", response.data["break_probabilities"])

    def test_missing_daily_bars_are_an_empty_chart(self):
        request = self.factory.get("/api/v1/tickers/AAPL/candles/")
        self.authenticate(request)
        with patch("tickers.candles.load_daily_bars", return_value=[]):
            response = TickerViewSet.as_view({"get": "candles"})(request, symbol="AAPL")
        self.assertEqual(200, response.status_code)
        self.assertEqual([], response.data["bars"])
        self.assertFalse(response.data["break_probabilities"]["available"])
