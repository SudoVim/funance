from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from typing_extensions import override

from tickers.models import Ticker
from tickers.tickers import refresh_daily_bars, update_price


class Command(BaseCommand):
    help = (
        "Refresh stored daily OHLC bars. Pass --force to rewrite each "
        "ticker's full history with current split-adjusted prices."
    )

    @override
    def add_arguments(self, parser: CommandParser) -> None:
        _ = parser.add_argument(
            "--force",
            action="store_true",
            help=(
                "Re-fetch about ten years of daily bars and overwrite stored "
                "OHLC values. Use this once after deploy to repair tickers "
                "that already split, such as DXJ."
            ),
        )
        _ = parser.add_argument(
            "--symbol",
            action="append",
            dest="symbols",
            help="Limit the refresh to this symbol. Repeat for more than one.",
        )

    @override
    def handle(self, *args: Any, **options: Any) -> None:
        force = bool(options["force"])
        raw_symbols = options.get("symbols")
        symbols = [str(symbol) for symbol in raw_symbols] if raw_symbols else []
        tickers = Ticker.objects.order_by("symbol")
        if symbols:
            wanted = [symbol.upper() for symbol in symbols]
            tickers = tickers.filter(symbol__in=wanted)
            found = set(tickers.values_list("symbol", flat=True))
            missing = [symbol for symbol in wanted if symbol not in found]
            if missing:
                raise CommandError("Unknown ticker: " + ", ".join(missing))

        failed: list[str] = []
        refreshed = 0
        for ticker in tickers.iterator():
            try:
                refresh_daily_bars(ticker, force=force)
                update_price(ticker)
            except Exception as exc:
                failed.append(str(ticker.symbol))
                self.stderr.write(f"{ticker.symbol}: {exc}")
                continue
            refreshed += 1
            self.stdout.write(f"{ticker.symbol}: refreshed")

        mode = "full history" if force else "incremental"
        self.stdout.write(f"Refreshed {refreshed} ticker(s) ({mode}).")
        if failed:
            raise CommandError("Daily refresh failed for: " + ", ".join(failed))
