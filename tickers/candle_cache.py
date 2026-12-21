"""
Cache for candle reads.

Daily bars and finished chart payloads are cached per ticker. A generation
counter is bumped when daily bars are refreshed so later reads miss the
old keys. Cache failures fall through to a live read.
"""

import datetime
from typing import Any

from django.core.cache import caches

from tickers.luongo import Period
from tickers.models import Ticker

CACHE_TIMEOUT = 60 * 60
_GENERATION_PREFIX = "funance:candles:gen:"
_DAILY_PREFIX = "funance:candles:daily:"
_CHART_PREFIX = "funance:candles:chart:"


def _cache():
    return caches["candles"]


def _symbol(ticker: Ticker | str) -> str:
    return str(getattr(ticker, "symbol", ticker))


def _generation_key(symbol: str) -> str:
    return f"{_GENERATION_PREFIX}{symbol}"


def candle_cache_generation(symbol: str) -> int:
    """
    Current cache generation for one ticker. Missing keys start at 1.
    """
    key = _generation_key(symbol)
    try:
        value = _cache().get(key)
        if isinstance(value, int) and value > 0:
            return value
        _ = _cache().add(key, 1, timeout=None)
        value = _cache().get(key)
    except Exception:
        return 1
    if isinstance(value, int) and value > 0:
        return value
    return 1


def invalidate_candle_cache(ticker: Ticker | str) -> None:
    """
    Drop cached daily bars and chart payloads for one ticker.
    """
    symbol = _symbol(ticker)
    key = _generation_key(symbol)
    try:
        _ = _cache().incr(key)
    except ValueError:
        try:
            _cache().set(key, 2, timeout=None)
        except Exception:
            return
    except Exception:
        return


def daily_bars_cache_key(symbol: str, generation: int) -> str:
    return f"{_DAILY_PREFIX}{symbol}:{generation}"


def chart_cache_key(
    symbol: str,
    generation: int,
    period: Period,
    limit: int,
    as_of: datetime.date,
) -> str:
    return f"{_CHART_PREFIX}{symbol}:{generation}:{period}:{limit}:{as_of.isoformat()}"


def cache_get(key: str) -> Any:
    try:
        return _cache().get(key)
    except Exception:
        return None


def cache_set(key: str, value: Any) -> None:
    try:
        _cache().set(key, value, timeout=CACHE_TIMEOUT)
    except Exception:
        return
