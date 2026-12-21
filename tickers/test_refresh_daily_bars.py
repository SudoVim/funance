from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from tickers.models import Ticker


class RefreshDailyBarsCommandTests(TestCase):
    def setUp(self):
        self.dxj = Ticker.objects.create(symbol="DXJ")
        self.spy = Ticker.objects.create(symbol="SPY")

    @patch("tickers.management.commands.refresh_daily_bars.update_price")
    @patch("tickers.management.commands.refresh_daily_bars.refresh_daily_bars")
    def test_force_refreshes_every_ticker(self, refresh, update_price):
        out = StringIO()
        call_command("refresh_daily_bars", force=True, stdout=out)

        self.assertEqual(2, refresh.call_count)
        refresh.assert_any_call(self.dxj, force=True)
        refresh.assert_any_call(self.spy, force=True)
        self.assertEqual(2, update_price.call_count)
        self.assertIn("Refreshed 2 ticker(s) (full history).", out.getvalue())

    @patch("tickers.management.commands.refresh_daily_bars.update_price")
    @patch("tickers.management.commands.refresh_daily_bars.refresh_daily_bars")
    def test_symbol_limits_the_refresh(self, refresh, update_price):
        call_command(
            "refresh_daily_bars", force=True, symbol=["dxj"], stdout=StringIO()
        )

        refresh.assert_called_once_with(self.dxj, force=True)
        update_price.assert_called_once_with(self.dxj)

    def test_unknown_symbol_is_an_error(self):
        with self.assertRaises(CommandError):
            call_command("refresh_daily_bars", symbol=["NOPE"], stdout=StringIO())

    @patch("tickers.management.commands.refresh_daily_bars.update_price")
    @patch("tickers.management.commands.refresh_daily_bars.refresh_daily_bars")
    def test_one_failure_does_not_skip_later_tickers(self, refresh, update_price):
        def fail_dxj(ticker, force=False):
            if ticker.symbol == "DXJ":
                raise RuntimeError("yahoo down")

        refresh.side_effect = fail_dxj
        err = StringIO()
        with self.assertRaises(CommandError):
            call_command(
                "refresh_daily_bars",
                force=True,
                stdout=StringIO(),
                stderr=err,
            )

        self.assertEqual(2, refresh.call_count)
        update_price.assert_called_once_with(self.spy)
        self.assertIn("DXJ: yahoo down", err.getvalue())
