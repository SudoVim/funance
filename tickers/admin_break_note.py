"""
Compact admin readings of the finished range beside confidence.

`tickers/break_note.py` computes the range, the distance from the current
price, and how often the next bar closed above, below, or inside it. This
module loads a ticker's stored daily bars and renders one cell. It does
not write confidence.
"""

import datetime
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.utils.html import format_html
from django.utils.safestring import SafeString

from tickers.break_note import RangeReading, range_readings
from tickers.luongo import Period
from tickers.models import Ticker

_UNAVAILABLE = "—"


def bars_from_sources(sources: Iterable[Any]) -> list[dict[str, Any]]:
    """
    Turn stored daily sources into the OHLC bars `range_readings` reads.

    `TickerDailyStore.search` parses every date with dateparser, which is
    slow across a full history. The admin reading uses the stored source.
    """
    bars: list[dict[str, Any]] = []
    for source in sources:
        doc = source.get("doc", {})
        bars.append(
            {
                "date": _source_date(source.get("date")),
                "open": doc.get("Open", 0.0),
                "high": doc.get("High", 0.0),
                "low": doc.get("Low", 0.0),
                "close": doc.get("Close", 0.0),
            }
        )
    return bars


def load_daily_bars(ticker: Ticker) -> list[dict[str, Any]]:
    """
    Daily bars for one ticker, read from the same index the store uses.
    """
    store = ticker.daily
    response = store.client.search(
        index=store.get_index_name(),
        body={
            "query": {
                "bool": {
                    "must": [
                        {
                            "match": {
                                "symbol": {
                                    "query": str(ticker.symbol),
                                    "operator": "and",
                                },
                            },
                        },
                    ],
                },
            },
        },
        size=10000,
    )
    sources = [
        hit.get("_source", {}) for hit in response.get("hits", {}).get("hits", [])
    ]
    return bars_from_sources(sources)


def confidence_break_html(
    ticker: Ticker,
    period: Period,
    *,
    as_of: datetime.date | None = None,
    cache: dict[str, Any] | None = None,
) -> SafeString | str:
    """
    One confidence-side cell for a horizon.

    The cell shows the chance of closing above the finished range, the
    top of that range and its distance from the current price, the same
    pair for the bottom, and the chance of closing inside the range.
    """
    readings = _readings_for(ticker, as_of=as_of, cache=cache)
    if isinstance(readings, str):
        return readings
    for reading in readings:
        if reading.period == period:
            return render_range_reading(reading)
    return _UNAVAILABLE


def render_range_reading(reading: RangeReading) -> SafeString | str:
    """
    The compact reading of one horizon.
    """
    if reading.high is None or reading.low is None:
        return _UNAVAILABLE
    return format_html(
        '<span style="white-space:nowrap">↑ {} · {} {}<br>↓ {} · {} {}<br>{} inside</span>',
        _odds(reading.upside),
        _price(reading.high),
        _move(reading.high_delta, reading.high_delta_percent, reading.high),
        _odds(reading.downside),
        _price(reading.low),
        _move(reading.low_delta, reading.low_delta_percent, reading.low),
        _odds(reading.inside),
    )


def _readings_for(
    ticker: Ticker,
    *,
    as_of: datetime.date | None,
    cache: dict[str, Any] | None,
) -> list[RangeReading] | str:
    as_of = as_of or datetime.date.today()
    key = f"{ticker.symbol}:{as_of.isoformat()}"
    if cache is not None and key in cache:
        return cache[key]
    try:
        bars = load_daily_bars(ticker)
    except Exception:
        readings: list[RangeReading] | str = _UNAVAILABLE
    else:
        if not bars:
            readings = _UNAVAILABLE
        else:
            readings = range_readings(bars, as_of, _price_for(ticker, bars))
    if cache is not None:
        cache[key] = readings
    return readings


def _price_for(ticker: Ticker, bars: list[dict[str, Any]]) -> Decimal | None:
    price = getattr(ticker, "current_price", None)
    if isinstance(price, Decimal) and price != 0:
        return price
    if isinstance(price, (int, str)) and Decimal(str(price)) != 0:
        return Decimal(str(price))
    close = bars[-1].get("close")
    if close is None:
        return None
    return Decimal(str(close))


def _source_date(value: Any) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    return datetime.datetime.fromisoformat(str(value)).date()


def _odds(share: Decimal | None) -> str:
    if share is None:
        return "unseen"
    points = (share * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return f"{points}%"


def _price(value: Decimal) -> str:
    places = Decimal("0.01") if abs(value) >= 1 else Decimal("0.0001")
    return str(value.quantize(places, rounding=ROUND_HALF_UP))


def _move(delta: Decimal | None, percent: Decimal | None, level: Decimal) -> str:
    if delta is None or percent is None:
        return ""
    places = Decimal("0.01") if abs(level) >= 1 else Decimal("0.0001")
    shown = delta.quantize(places, rounding=ROUND_HALF_UP)
    points = (percent * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{_signed(shown)} ({_signed(points)}%)"


def _signed(value: Decimal | str) -> str:
    text = str(value)
    if text.startswith("-"):
        return text
    return f"+{text}"
