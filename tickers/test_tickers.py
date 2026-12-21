import datetime
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

from django.test import SimpleTestCase

from tickers.models import Ticker
from tickers.tickers import closes_diverged, query_daily, refresh_daily_bars


def _dt(day: datetime.date) -> datetime.datetime:
    return datetime.datetime.combine(day, datetime.time())


class FakeBar:
    def __init__(self, day: datetime.date, close: float) -> None:
        self.date = _dt(day)
        self.close = close


class FakeDailyStore:
    """
    In-memory stand-in for TickerDailyStore.query.

    Incremental query rewrites sessions from the latest stored date
    onward, matching ``from_date = latest.date``. Force query replaces
    every stored session with the Yahoo series.
    """

    def __init__(
        self,
        stored: dict[datetime.date, float],
        yahoo: dict[datetime.date, float],
        *,
        omit_overlap: bool = False,
    ) -> None:
        self.symbol = "DXJ"
        self.bars = dict(stored)
        self.yahoo = dict(yahoo)
        self.omit_overlap = omit_overlap
        self.query_calls: list[bool] = []
        self.client = Mock()
        self.client.indices.refresh = Mock()

    def get_index_name(self) -> str:
        return "funance-ticker-daily"

    def latest(self) -> FakeBar | None:
        if not self.bars:
            return None
        day = max(self.bars)
        return FakeBar(day, self.bars[day])

    def query(self, force: bool = False) -> None:
        self.query_calls.append(force)
        if force or not self.bars:
            self.bars = dict(self.yahoo)
            return
        latest = max(self.bars)
        for day, close in self.yahoo.items():
            if day < latest:
                continue
            if self.omit_overlap and day == latest:
                continue
            self.bars[day] = close

    def search(self, size: int = 10000) -> SimpleNamespace:
        hits = [
            FakeBar(day, close)
            for day, close in sorted(self.bars.items(), reverse=True)
        ]
        return SimpleNamespace(hits=hits[:size])


PRE_SPLIT_DAYS = (
    datetime.date(2026, 10, 6),
    datetime.date(2026, 10, 7),
    datetime.date(2026, 10, 8),
)
POST_SPLIT_DAYS = PRE_SPLIT_DAYS + (
    datetime.date(2026, 10, 9),
    datetime.date(2026, 10, 12),
)


def _series(
    days: tuple[datetime.date, ...], close: float
) -> dict[datetime.date, float]:
    return {day: close for day in days}


class CloseDivergenceTests(SimpleTestCase):
    def test_three_for_one_split_diverges(self):
        self.assertTrue(closes_diverged(180.0, 60.0))

    def test_small_dividend_adjustment_does_not_diverge(self):
        self.assertFalse(closes_diverged(180.0, 179.2))

    def test_zero_close_is_not_a_split(self):
        self.assertFalse(closes_diverged(180.0, 0.0))
        self.assertFalse(closes_diverged(0.0, 60.0))

    def test_non_finite_close_is_not_a_split(self):
        self.assertFalse(closes_diverged(180.0, float("nan")))
        self.assertFalse(closes_diverged(float("nan"), 60.0))
        self.assertFalse(closes_diverged(180.0, float("inf")))
        self.assertFalse(closes_diverged(float("-inf"), 60.0))


class QueryDailySplitRefreshTests(SimpleTestCase):
    def setUp(self):
        self.ticker = Ticker(symbol="DXJ")
        self.scheduler = Mock()

    def _run(self, store: FakeDailyStore, *, force: bool = False) -> None:
        with (
            patch.object(
                Ticker, "daily", new_callable=PropertyMock, return_value=store
            ),
            patch("tickers.tickers.get_scheduler", return_value=self.scheduler),
        ):
            query_daily(self.ticker, force=force)

    def test_split_on_overlap_triggers_full_history_refresh(self):
        store = FakeDailyStore(
            stored=_series(PRE_SPLIT_DAYS, 180.0),
            yahoo=_series(POST_SPLIT_DAYS, 60.0),
        )
        self._run(store)

        self.assertEqual([False, True], store.query_calls)
        self.assertEqual(_series(POST_SPLIT_DAYS, 60.0), store.bars)
        self.scheduler.enqueue_at.assert_called_once()

    def test_non_split_refresh_stays_incremental(self):
        stored = _series(PRE_SPLIT_DAYS, 60.0)
        yahoo = dict(stored)
        yahoo[datetime.date(2026, 10, 9)] = 61.0
        store = FakeDailyStore(stored=stored, yahoo=yahoo)
        self._run(store)

        self.assertEqual([False], store.query_calls)
        self.assertEqual(yahoo, store.bars)
        self.assertEqual(60.0, store.bars[datetime.date(2026, 10, 6)])

    def test_dividend_sized_overlap_move_stays_incremental(self):
        stored = _series(PRE_SPLIT_DAYS, 180.0)
        yahoo = _series(POST_SPLIT_DAYS, 179.2)
        store = FakeDailyStore(stored=stored, yahoo=yahoo)
        self._run(store)

        self.assertEqual([False], store.query_calls)
        self.assertEqual(180.0, store.bars[datetime.date(2026, 10, 6)])
        self.assertEqual(179.2, store.bars[datetime.date(2026, 10, 8)])

    def test_no_prior_bars_fetches_history_once(self):
        yahoo = _series(POST_SPLIT_DAYS, 60.0)
        store = FakeDailyStore(stored={}, yahoo=yahoo)
        self._run(store)

        self.assertEqual([False], store.query_calls)
        self.assertEqual(yahoo, store.bars)

    def test_force_skips_overlap_detection(self):
        store = FakeDailyStore(
            stored=_series(PRE_SPLIT_DAYS, 180.0),
            yahoo=_series(POST_SPLIT_DAYS, 60.0),
        )
        self._run(store, force=True)

        self.assertEqual([True], store.query_calls)
        self.assertEqual(_series(POST_SPLIT_DAYS, 60.0), store.bars)

    def test_missing_overlap_bar_stays_incremental(self):
        store = FakeDailyStore(
            stored=_series(PRE_SPLIT_DAYS, 180.0),
            yahoo=_series(POST_SPLIT_DAYS, 60.0),
            omit_overlap=True,
        )
        self._run(store)

        self.assertEqual([False], store.query_calls)
        self.assertEqual(180.0, store.bars[datetime.date(2026, 10, 8)])
        self.assertEqual(60.0, store.bars[datetime.date(2026, 10, 9)])

    def test_reverse_split_triggers_full_history_refresh(self):
        store = FakeDailyStore(
            stored=_series(PRE_SPLIT_DAYS, 20.0),
            yahoo=_series(POST_SPLIT_DAYS, 60.0),
        )
        self._run(store)

        self.assertEqual([False, True], store.query_calls)
        self.assertEqual(_series(POST_SPLIT_DAYS, 60.0), store.bars)

    def test_today_overlap_skips_split_detection(self):
        today = datetime.date(2026, 12, 21)
        store = FakeDailyStore(
            stored={today: 180.0},
            yahoo={today: 60.0},
        )
        with patch("tickers.tickers._trading_date", return_value=today):
            self._run(store)

        self.assertEqual([False], store.query_calls)
        self.assertEqual(60.0, store.bars[today])

    def test_refresh_daily_bars_force_rewrites_history(self):
        store = FakeDailyStore(
            stored=_series(PRE_SPLIT_DAYS, 180.0),
            yahoo=_series(POST_SPLIT_DAYS, 60.0),
        )
        with (
            patch.object(
                Ticker, "daily", new_callable=PropertyMock, return_value=store
            ),
            patch("tickers.tickers.invalidate_candle_cache") as invalidate,
        ):
            refresh_daily_bars(self.ticker, force=True)

        self.assertEqual([True], store.query_calls)
        self.assertEqual(60.0, store.bars[datetime.date(2026, 10, 6)])
        invalidate.assert_called_once_with(self.ticker)
