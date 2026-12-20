"""
Read-only candle and range payload for one ticker and cadence.

Daily bars come from `load_daily_bars`. Week, month, and quarter bars
come from `aggregate_bars` / `completed_bars`. Break levels and
probabilities come from `range_reading`. This module does not write
confidence.
"""

import datetime
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from rest_framework.exceptions import ValidationError

from tickers.admin_break_note import load_daily_bars
from tickers.break_note import range_reading
from tickers.luongo import Period, aggregate_bars, completed_bars, period_key
from tickers.models import Ticker

PERIODS: tuple[Period, ...] = ("weekly", "monthly", "quarterly")
DEFAULT_PERIOD: Period = "weekly"
DEFAULT_LIMIT = 26
MAX_LIMIT = 120


class DailyBarsUnavailable(Exception):
    """
    Elasticsearch did not return the stored daily bars.
    """


def parse_period(raw: str | None) -> Period:
    if raw is None or raw == "":
        return DEFAULT_PERIOD
    if raw not in PERIODS:
        raise ValidationError({"period": "Must be weekly, monthly, or quarterly."})
    return raw


def parse_limit(raw: str | None) -> int:
    if raw is None or raw == "":
        return DEFAULT_LIMIT
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValidationError({"limit": "Enter a whole number."}) from None
    if value < 1 or value > MAX_LIMIT:
        raise ValidationError({"limit": f"Must be between 1 and {MAX_LIMIT}."})
    return value


def candle_chart(
    ticker: Ticker,
    *,
    period: Period,
    limit: int,
    as_of: datetime.date | None = None,
) -> dict[str, Any]:
    """
    Finished bars, the open bar, and the last finished range for one cadence.
    """
    as_of = as_of or datetime.date.today()
    try:
        daily = load_daily_bars(ticker)
    except Exception as exc:
        raise DailyBarsUnavailable("Daily bars are unavailable.") from exc

    aggregated = aggregate_bars(daily, period) if daily else []
    finished = completed_bars(daily, period, as_of) if daily else []
    incomplete = None
    if aggregated and period_key(aggregated[-1]["date"], period) == period_key(
        as_of, period
    ):
        incomplete = aggregated[-1]

    bars = [_bar_payload(bar, complete=True) for bar in finished[-limit:]]
    if incomplete is not None:
        bars.append(_bar_payload(incomplete, complete=False))

    reading = range_reading(
        daily,
        period,
        as_of,
        _price_for(ticker, daily),
    )
    probabilities_available = reading.upside is not None
    return {
        "symbol": str(ticker.symbol),
        "period": period,
        "limit": limit,
        "bars": bars,
        "break_levels": {
            "high": _decimal(reading.high),
            "low": _decimal(reading.low),
        },
        "break_probabilities": {
            "upside": _decimal(reading.upside),
            "downside": _decimal(reading.downside),
            "inside": _decimal(reading.inside),
            "sample_count": reading.count,
            "available": probabilities_available,
        },
    }


def _bar_payload(bar: Mapping[str, Any], *, complete: bool) -> dict[str, Any]:
    day = bar["date"]
    if isinstance(day, datetime.datetime):
        day = day.date()
    return {
        "date": day.isoformat(),
        "open": _decimal(bar["open"]),
        "high": _decimal(bar["high"]),
        "low": _decimal(bar["low"]),
        "close": _decimal(bar["close"]),
        "complete": complete,
    }


def _decimal(value: Decimal | int | str | float | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value)
    return str(Decimal(str(value)))


def _price_for(ticker: Ticker, bars: list[dict[str, Any]]) -> Decimal | None:
    price = getattr(ticker, "current_price", None)
    if isinstance(price, Decimal) and price != 0:
        return price
    if isinstance(price, (int, str)) and Decimal(str(price)) != 0:
        return Decimal(str(price))
    if not bars:
        return None
    close = bars[-1].get("close")
    if close is None:
        return None
    return Decimal(str(close))
