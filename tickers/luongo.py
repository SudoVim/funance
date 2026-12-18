"""
Close-through-extreme bars, and how often the next bar repeated them.

This is the experiment `.notes/ticker-probability-scratch.py` imported as
`annotate_ohlc` and `Probabilities`. A bar's direction is its close against
its open. Its trend flips only when an opposite bar closes through the
prior extreme. The rates are how often the following bar reversed or
closed through an extreme after the same setup. They are counts on this
series, not a forecast that has been checked on later data.
"""

import datetime
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any, Literal

Period = Literal["weekly", "monthly", "quarterly"]
Side = Literal["upside", "downside"]

_NONE = "none"


def _decimal(value: Decimal | int | str | float) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _as_date(value: datetime.date | datetime.datetime) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    return value


def _copy_bar(entry: Mapping[str, Any]) -> dict[str, Any]:
    bar = dict(entry)
    for field in ("open", "high", "low", "close"):
        bar[field] = _decimal(bar[field])
    if "date" in bar and bar["date"] is not None:
        bar["date"] = _as_date(bar["date"])
    return bar


def period_key(day: datetime.date, period: Period) -> tuple[int, int]:
    """
    Group a session into a week, month, or calendar quarter.

    Weeks use the ISO year, so the last days of December stay with that
    ISO week instead of colliding with week 1 of the calendar year.
    Quarters are Jan-Mar, Apr-Jun, Jul-Sep, and Oct-Dec.
    """
    if period == "weekly":
        iso = day.isocalendar()
        return (iso.year, iso.week)
    if period == "monthly":
        return (day.year, day.month)
    return (day.year, (day.month - 1) // 3)


def aggregate_bars(
    bars: Sequence[Mapping[str, Any]], period: Period
) -> list[dict[str, Any]]:
    """
    Build one OHLC bar per week, month, or quarter from daily bars.

    Open is the first session, close is the last, high and low are the
    extremes. Daily bars are sorted by date first.
    """
    ordered = sorted((_copy_bar(bar) for bar in bars), key=lambda bar: bar["date"])
    buckets: OrderedDict[tuple[int, int], list[dict[str, Any]]] = OrderedDict()
    for bar in ordered:
        key = period_key(bar["date"], period)
        buckets.setdefault(key, []).append(bar)

    aggregated: list[dict[str, Any]] = []
    for entries in buckets.values():
        aggregated.append(
            {
                "date": entries[0]["date"],
                "open": entries[0]["open"],
                "high": max(entry["high"] for entry in entries),
                "low": min(entry["low"] for entry in entries),
                "close": entries[-1]["close"],
            }
        )
    return aggregated


def completed_bars(
    bars: Sequence[Mapping[str, Any]],
    period: Period,
    as_of: datetime.date,
) -> list[dict[str, Any]]:
    """
    Drop the bar that `as_of` is still inside.

    A week, month, or quarter that has not finished changes high, low,
    and close. It is not a setup yet.
    """
    aggregated = aggregate_bars(bars, period)
    if not aggregated:
        return []
    if period_key(aggregated[-1]["date"], period) == period_key(as_of, period):
        return aggregated[:-1]
    return aggregated


def annotate_ohlc(ohlc_entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """
    Label each bar's direction, type, breaks, and trend.

    The input is not modified. The first two bars only receive direction
    and trend. Later bars also receive type, break, prev_break, reversal,
    and reversal_type.

    Direction is `up` when the close is above the open, and `down`
    otherwise, including a close equal to the open. Type is `inside` when
    the bar stays inside the prior high and low, `engulfing` when it
    trades beyond both, and `outside` when it trades beyond exactly one.
    `break` is an upside or downside close through the prior bar's high
    or low. `prev_break` is the same test against the bar before that.
    A wick through the level does not count.

    Trend starts as the bar's own direction for the first two bars. After
    that it stays put until an opposite bar closes through the extreme
    that confirms a reversal. A direction change from the previous bar
    uses `break` (`one_bar`). A direction change only from the bar before
    that uses `prev_break` (`two_bar`).
    """
    entries = [_copy_bar(entry) for entry in ohlc_entries]
    prev: dict[str, Any] | None = None
    prev_prev: dict[str, Any] | None = None
    for entry in entries:
        entry["direction"] = "up" if entry["close"] > entry["open"] else "down"
        if prev is None or prev_prev is None:
            entry["trend"] = entry["direction"]
            prev_prev = prev
            prev = entry
            continue

        inside = entry["high"] <= prev["high"] and entry["low"] >= prev["low"]
        engulfing = entry["high"] > prev["high"] and entry["low"] < prev["low"]
        entry["type"] = "inside" if inside else "engulfing" if engulfing else "outside"
        entry["break"] = (
            "upside"
            if entry["close"] > prev["high"]
            else "downside"
            if entry["close"] < prev["low"]
            else None
        )
        entry["prev_break"] = (
            "upside"
            if entry["close"] > prev_prev["high"]
            else "downside"
            if entry["close"] < prev_prev["low"]
            else None
        )

        check_reversal = None
        check_reversal_type = None
        if entry["direction"] != prev["direction"]:
            check_reversal = entry["break"]
            check_reversal_type = check_reversal and "one_bar"
        elif entry["direction"] != prev_prev["direction"]:
            check_reversal = entry["prev_break"]
            check_reversal_type = check_reversal and "two_bar"

        if check_reversal == "upside" and prev["trend"] == "down":
            entry["trend"] = "up"
            entry["reversal"] = check_reversal
            entry["reversal_type"] = check_reversal_type
        elif check_reversal == "downside" and prev["trend"] == "up":
            entry["trend"] = "down"
            entry["reversal"] = check_reversal
            entry["reversal_type"] = check_reversal_type
        else:
            entry["trend"] = prev["trend"]
            entry["reversal"] = None
            entry["reversal_type"] = None

        prev_prev = prev
        prev = entry
    return entries


def _rates(results: Sequence[str | None]) -> dict[str, Decimal | int]:
    count = len(results)
    if count == 0:
        return {
            "count": 0,
            "upside": Decimal("0"),
            "downside": Decimal("0"),
            "none": Decimal("0"),
        }
    total = Decimal(count)
    return {
        "count": count,
        "upside": Decimal(results.count("upside")) / total,
        "downside": Decimal(results.count("downside")) / total,
        "none": Decimal(results.count(None)) / total,
    }


class Probabilities:
    """
    Next-bar reversal and break rates for one labeled series.

    Weekly setups in the scratch script included `prev_break` in the key.
    Monthly and quarterly setups did not. `get_probabilities` returns the
    share of following bars, and `none` is the share that did not reverse
    or did not close through the level. The three shares sum to 1.
    `count` is the number of following bars in that setup.
    """

    def __init__(
        self, entries: Sequence[Mapping[str, Any]], use_prev_break: bool = True
    ) -> None:
        self.entries = list(entries)
        self.use_prev_break = use_prev_break
        self.outcome_buckets = self.get_outcome_buckets(self.entries)
        self.probabilities = self.generate_probabilities(self.outcome_buckets)

    def get_probabilities(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        if "type" not in entry:
            return {}
        key = self.get_key(entry)
        return self.probabilities.get(key, {})

    def get_key(self, entry: Mapping[str, Any]) -> tuple[Any, ...]:
        if self.use_prev_break:
            return (entry["break"], entry["prev_break"], entry["trend"], entry["type"])
        return (entry["break"], entry["trend"], entry["type"])

    def get_outcome_buckets(
        self, entries: Sequence[Mapping[str, Any]]
    ) -> dict[tuple[Any, ...], dict[str, list[str | None]]]:
        buckets: dict[tuple[Any, ...], dict[str, list[str | None]]] = {}
        current: Mapping[str, Any] | None = None
        for nxt in entries:
            if current is None or "type" not in current:
                current = nxt
                continue
            key = self.get_key(current)
            bucket = buckets.setdefault(
                key,
                {"reversal": [], "break": [], "prev_break": []},
            )
            bucket["reversal"].append(nxt.get("reversal"))
            bucket["break"].append(nxt.get("break"))
            bucket["prev_break"].append(nxt.get("prev_break"))
            current = nxt
        return buckets

    @classmethod
    def generate_probabilities(
        cls, buckets: Mapping[tuple[Any, ...], Mapping[str, Sequence[str | None]]]
    ) -> dict[tuple[Any, ...], dict[str, Any]]:
        generated: dict[tuple[Any, ...], dict[str, Any]] = {}
        for key, outcomes in buckets.items():
            generated[key] = {}
            count = 0
            for name, results in outcomes.items():
                generated[key][name] = _rates(results)
                count = len(results)
            generated[key]["count"] = count
        return generated

    def base_rates(self) -> dict[str, Any]:
        """
        The same rates with every setup pooled together.
        """
        pooled: dict[str, list[str | None]] = {
            "reversal": [],
            "break": [],
            "prev_break": [],
        }
        for outcomes in self.outcome_buckets.values():
            for name, results in outcomes.items():
                pooled[name].extend(results)
        rated: dict[str, Any] = {
            name: _rates(results) for name, results in pooled.items()
        }
        rated["count"] = len(pooled["break"])
        return rated


def walk_forward_breaks(
    bars: Sequence[Mapping[str, Any]], *, use_prev_break: bool
) -> list[dict[str, Any]]:
    """
    Score each next bar from setups that were already finished.

    The training series stops at the setup bar. The following bar is the
    outcome and is not one of the counted examples.
    """
    annotated = annotate_ohlc(bars)
    forecasts: list[dict[str, Any]] = []
    for index in range(len(annotated) - 1):
        setup = annotated[index]
        outcome = annotated[index + 1]
        if "type" not in setup or "type" not in outcome:
            continue
        model = Probabilities(annotated[: index + 1], use_prev_break=use_prev_break)
        probabilities = model.get_probabilities(setup)
        forecasts.append(
            {
                "count": probabilities.get("count", 0),
                "predicted_up": probabilities.get("break", {}).get("upside"),
                "predicted_down": probabilities.get("break", {}).get("downside"),
                "broke_up": outcome.get("break") == "upside",
                "broke_down": outcome.get("break") == "downside",
            }
        )
    return forecasts


def break_brier(
    forecasts: Sequence[Mapping[str, Any]], *, side: Side, min_count: int
) -> dict[str, Decimal | int] | None:
    """
    Mean squared error of the setup rate against what the next bar did.

    Rows whose setup had been seen fewer than `min_count` times are left
    out. The base rate is the frequency of that side on the rows that
    remain, predicted for every one of them. A lower score is closer.
    Returns None when nothing qualifies.
    """
    field = "broke_up" if side == "upside" else "broke_down"
    predicted_field = "predicted_up" if side == "upside" else "predicted_down"
    rows = [
        row
        for row in forecasts
        if int(row["count"]) >= min_count and row[predicted_field] is not None
    ]
    if not rows:
        return None
    outcomes = [Decimal(1 if row[field] else 0) for row in rows]
    base = sum(outcomes, Decimal("0")) / Decimal(len(rows))
    model_error = Decimal("0")
    base_error = Decimal("0")
    for row, outcome in zip(rows, outcomes, strict=True):
        predicted = row[predicted_field]
        assert isinstance(predicted, Decimal)
        model_error += (predicted - outcome) ** 2
        base_error += (base - outcome) ** 2
    count = Decimal(len(rows))
    return {
        "count": len(rows),
        "base_rate": base,
        "model": model_error / count,
        "base": base_error / count,
    }
