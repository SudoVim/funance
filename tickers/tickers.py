import datetime
import math
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytz
from django_rq import job
from django_rq.queues import get_scheduler

from funance_data.tickers.daily import TickerDaily, TickerDailyStore
from tickers.candle_cache import invalidate_candle_cache
from tickers.models import Ticker

_MARKET_TZ = ZoneInfo("America/New_York")

# Same-session closes can move by more than a typical dividend adjustment.
# A split rewrites the overlap close by the split ratio, which is far larger.
SPLIT_CLOSE_TOLERANCE = Decimal("0.01")
_DAILY_SEARCH_SIZE = 10000


def _calendar_date(value: datetime.date | datetime.datetime) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    return value


def _trading_date() -> datetime.date:
    return datetime.datetime.now(_MARKET_TZ).date()


def _positive_close(value: float) -> Decimal | None:
    if not math.isfinite(value):
        return None
    close = Decimal(str(value))
    if close <= 0:
        return None
    return close


def closes_diverged(stored_close: float, fetched_close: float) -> bool:
    """
    True when two closes for the same session differ by more than the
    split tolerance. Missing, non-finite, or non-positive closes are not
    a split.
    """
    stored = _positive_close(stored_close)
    fetched = _positive_close(fetched_close)
    if stored is None or fetched is None:
        return False
    return abs(fetched - stored) / stored > SPLIT_CLOSE_TOLERANCE


def _bar_on(store: TickerDailyStore, day: datetime.date) -> TickerDaily | None:
    # Bulk writes are not searchable until the index refreshes.
    _ = store.client.indices.refresh(index=store.get_index_name())
    for bar in store.search(size=_DAILY_SEARCH_SIZE).hits:
        if _calendar_date(bar.date) == day:
            return bar
    return None


def refresh_daily_bars(ticker: Ticker, *, force: bool = False) -> None:
    """
    Refresh stored daily OHLC bars.

    An incremental refresh re-fetches from the latest stored session.
    yfinance returns split- and dividend-adjusted prices, so that overlap
    close is rewritten when a split landed after the bars were stored.
    A completed overlap session whose close moved beyond
    ``SPLIT_CLOSE_TOLERANCE`` triggers a full ``force=True`` rewrite so
    older bar ids are overwritten in the new units.
    """
    store = ticker.daily
    if force:
        store.query(force=True)
        invalidate_candle_cache(ticker)
        return

    latest = store.latest()
    if latest is None:
        store.query()
        invalidate_candle_cache(ticker)
        return

    overlap_day = _calendar_date(latest.date)
    stored_close = latest.close
    store.query()
    invalidate_candle_cache(ticker)

    # Today's stored close can still move with the session. A split that
    # lands after yesterday's bar is visible on that completed overlap.
    if overlap_day >= _trading_date():
        return

    refreshed = _bar_on(store, overlap_day)
    if refreshed is None:
        return
    if closes_diverged(stored_close, refreshed.close):
        store.query(force=True)
        invalidate_candle_cache(ticker)


def sync_ticker_sector_from_info(ticker: Ticker) -> None:
    latest = ticker.latest_info
    if latest is None:
        return
    sector = getattr(latest, "sector", None) or ""
    if sector and ticker.sector != sector:
        ticker.sector = str(sector)[:128]
        ticker.save(update_fields=["sector"])


@job("low")
def query_info(ticker: Ticker) -> None:
    """
    Query ticker info
    """
    latest = ticker.info.latest()
    if latest is not None and latest.date >= datetime.date.today():
        sync_ticker_sector_from_info(ticker)
        return
    _ = ticker.info.query()
    sync_ticker_sector_from_info(ticker)


@job("low")
def query_daily(ticker: Ticker, force: bool = False) -> None:
    """
    Query ticker daily prices
    """
    refresh_daily_bars(ticker, force=force)
    _ = get_scheduler("default").enqueue_at(
        pytz.utc.localize(datetime.datetime.now()) + datetime.timedelta(seconds=5),
        update_price,
        ticker,
    )


@job("default")
def update_price(ticker: Ticker) -> None:
    latest_daily = ticker.latest_daily
    if latest_daily is None:
        ticker.current_price = Decimal("0")
        ticker.save()
        return
    ticker.current_price = Decimal(latest_daily.close)
    ticker.save()
