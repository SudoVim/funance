"""
Monday note for one ticker's finished week, month, and quarter.

The note is the proposal for issue #125. It reads the close-through-extreme
rates in `tickers/luongo.py` and does not change confidence. Weekly and
monthly notes show the setup beside the ticker's own base rate. A suggested
look is weekly only, and only when that setup has been seen at least 30
times and the upside or downside share differs from the base rate by at
least 10 percentage points. A quarterly note shows how many times the
setup occurred.
"""

import datetime
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from tickers.luongo import Period, Probabilities, annotate_ohlc, completed_bars

MIN_LOOK_COUNT = 30
MIN_LOOK_GAP = Decimal("0.10")

_PERIOD_NOUN = {
    "weekly": "weeks",
    "monthly": "months",
    "quarterly": "quarters",
}


@dataclass(frozen=True)
class BreakNote:
    """
    One horizon of the Monday note.

    `summary` is what to show. `look` is the suggested sentence, and it is
    empty when there is nothing to flag. Rates are omitted for a quarter
    and for a setup that has not been seen.
    """

    symbol: str
    period: Period
    count: int
    upside: Decimal | None
    downside: Decimal | None
    none: Decimal | None
    base_upside: Decimal | None
    base_downside: Decimal | None
    base_none: Decimal | None
    suggest_look: bool
    summary: str
    look: str


def break_notes(
    symbol: str,
    bars: Sequence[Mapping[str, Any]],
    as_of: datetime.date,
) -> list[BreakNote]:
    """
    Weekly, monthly, and quarterly notes for the last finished bar.
    """
    periods: tuple[Period, ...] = ("weekly", "monthly", "quarterly")
    return [break_note(symbol, bars, period, as_of) for period in periods]


def break_note(
    symbol: str,
    bars: Sequence[Mapping[str, Any]],
    period: Period,
    as_of: datetime.date,
) -> BreakNote:
    """
    The note for one finished horizon. The period that contains `as_of`
    is not the setup.
    """
    finished = completed_bars(bars, period, as_of)
    if len(finished) < 3:
        return note_from_rates(symbol=symbol, period=period, count=0)
    annotated = annotate_ohlc(finished)
    setup = annotated[-1]
    if "type" not in setup:
        return note_from_rates(symbol=symbol, period=period, count=0)
    model = Probabilities(annotated, use_prev_break=period == "weekly")
    probabilities = model.get_probabilities(setup)
    count = int(probabilities.get("count", 0))
    if period == "quarterly" or count == 0:
        return note_from_rates(symbol=symbol, period=period, count=count)
    base = model.base_rates()
    breaks = probabilities["break"]
    base_breaks = base["break"]
    return note_from_rates(
        symbol=symbol,
        period=period,
        count=count,
        upside=breaks["upside"],
        downside=breaks["downside"],
        none=breaks["none"],
        base_upside=base_breaks["upside"],
        base_downside=base_breaks["downside"],
        base_none=base_breaks["none"],
    )


def note_from_rates(
    *,
    symbol: str,
    period: Period,
    count: int,
    upside: Decimal | None = None,
    downside: Decimal | None = None,
    none: Decimal | None = None,
    base_upside: Decimal | None = None,
    base_downside: Decimal | None = None,
    base_none: Decimal | None = None,
) -> BreakNote:
    """
    Apply the Monday gate to rates that have already been counted.
    """
    if period == "quarterly" or count == 0 or upside is None or downside is None:
        return BreakNote(
            symbol=symbol,
            period=period,
            count=count,
            upside=None,
            downside=None,
            none=None,
            base_upside=None,
            base_downside=None,
            base_none=None,
            suggest_look=False,
            summary=_count_summary(period, count),
            look="",
        )
    assert none is not None
    assert base_upside is not None
    assert base_downside is not None
    assert base_none is not None
    gaps = _look_sides(
        period=period,
        symbol=symbol,
        count=count,
        upside=upside,
        downside=downside,
        base_upside=base_upside,
        base_downside=base_downside,
    )
    return BreakNote(
        symbol=symbol,
        period=period,
        count=count,
        upside=upside,
        downside=downside,
        none=none,
        base_upside=base_upside,
        base_downside=base_downside,
        base_none=base_none,
        suggest_look=bool(gaps),
        summary=_rate_summary(
            symbol=symbol,
            period=period,
            count=count,
            upside=upside,
            downside=downside,
            none=none,
            base_upside=base_upside,
            base_downside=base_downside,
            base_none=base_none,
        ),
        look=" ".join(gaps),
    )


def _look_sides(
    *,
    period: Period,
    symbol: str,
    count: int,
    upside: Decimal,
    downside: Decimal,
    base_upside: Decimal,
    base_downside: Decimal,
) -> list[str]:
    if period != "weekly" or count < MIN_LOOK_COUNT:
        return []
    sentences: list[str] = []
    if abs(upside - base_upside) >= MIN_LOOK_GAP:
        sentences.append(
            _side_sentence(
                symbol=symbol,
                count=count,
                level="prior high",
                share=upside,
                base=base_upside,
            )
        )
    if abs(downside - base_downside) >= MIN_LOOK_GAP:
        sentences.append(
            _side_sentence(
                symbol=symbol,
                count=count,
                level="prior low",
                share=downside,
                base=base_downside,
            )
        )
    return sentences


def _side_sentence(
    *, symbol: str, count: int, level: str, share: Decimal, base: Decimal
) -> str:
    return (
        f"After this weekly setup, {symbol} closed through the {level} "
        f"{_percent(share)} of the time, against {_percent(base)} for {symbol} "
        f"overall ({count} weeks)."
    )


def _rate_summary(
    *,
    symbol: str,
    period: Period,
    count: int,
    upside: Decimal,
    downside: Decimal,
    none: Decimal,
    base_upside: Decimal,
    base_downside: Decimal,
    base_none: Decimal,
) -> str:
    noun = _PERIOD_NOUN[period]
    return (
        f"{symbol} {period}: closed through the prior high {_percent(upside)} "
        f"of the time, the prior low {_percent(downside)}, and neither "
        f"{_percent(none)} ({count} {noun}). Overall: high {_percent(base_upside)}, "
        f"low {_percent(base_downside)}, neither {_percent(base_none)}."
    )


def _count_summary(period: Period, count: int) -> str:
    if count == 0:
        return f"This {period} setup has not been seen before."
    times = "time" if count == 1 else "times"
    return f"This {period} setup has been seen {count} {times}."


def _percent(share: Decimal) -> str:
    points = (share * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return f"{points}%"
