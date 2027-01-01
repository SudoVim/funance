from decimal import Decimal

from django.test import TestCase

from accounts.models import Account
from funds.holdings_snapshot_import import (
    aggregate_holdings_rows,
    normalize_snapshot_symbol,
    parse_holdings_csv,
    replace_snapshot_holdings,
    resolve_ticker_for_import,
)
from funds.models import FundHoldingsSnapshot, FundHoldingsSnapshotHolding
from tickers.models import Ticker


class HoldingsSnapshotImportTests(TestCase):
    def setUp(self):
        self.account = Account.objects.create(
            username="import-domain",
            first_name="I",
            last_name="M",
            email="import-domain@example.com",
        )
        self.snapshot = FundHoldingsSnapshot.objects.create(
            owner=self.account,
            name="QQQ",
            as_of_date="2026-06-01",
        )

    def test_normalize_snapshot_symbol_uppercases(self):
        self.assertEqual("AAPL", normalize_snapshot_symbol(" aapl "))

    def test_aggregate_merges_duplicate_symbols(self):
        rows = aggregate_holdings_rows(
            [
                {"symbol": "aapl", "weight": Decimal("0.3")},
                {"symbol": "AAPL", "weight": Decimal("0.2")},
                {"symbol": "MSFT", "weight": Decimal("0.5")},
            ]
        )
        by_symbol = {row["symbol"]: row["weight"] for row in rows}
        self.assertEqual(Decimal("0.5"), by_symbol["AAPL"])
        self.assertEqual(Decimal("0.5"), by_symbol["MSFT"])

    def test_resolve_ticker_uses_existing_case_insensitive(self):
        existing = Ticker.objects.create(symbol="BRK.B")
        resolved = resolve_ticker_for_import("brk.b")
        self.assertEqual(existing.pk, resolved.pk)

    def test_resolve_ticker_creates_stub(self):
        resolved = resolve_ticker_for_import("NEW")
        self.assertTrue(Ticker.objects.filter(symbol="NEW").exists())
        self.assertEqual("NEW", resolved.symbol)

    def test_parse_holdings_csv(self):
        csv_text = "symbol,weight\nAAPL,0.6\nMSFT,0.4\n"
        rows = parse_holdings_csv(csv_text)
        self.assertEqual(2, len(rows))

    def test_replace_snapshot_holdings(self):
        replace_snapshot_holdings(
            self.snapshot,
            [
                {"symbol": "AAPL", "weight": Decimal("0.7")},
                {"symbol": "MSFT", "weight": Decimal("0.3")},
            ],
        )
        holdings = list(
            FundHoldingsSnapshotHolding.objects.filter(snapshot=self.snapshot)
            .select_related("ticker")
            .order_by("ticker__symbol")
        )
        self.assertEqual(["AAPL", "MSFT"], [row.ticker.symbol for row in holdings])
