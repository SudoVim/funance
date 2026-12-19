"""
Admin HTML for the Monday break note.

The note itself is computed in `tickers/break_note.py`. This module loads
a ticker's stored daily bars and renders the three horizons for a change
page. It does not write confidence.
"""

import datetime
from collections.abc import Iterable, Sequence
from typing import Any

from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString, mark_safe

from tickers.break_note import BreakNote, break_notes
from tickers.models import Ticker

_UNAVAILABLE = "Daily bars are unavailable."
_NO_BARS = "No daily bars are stored for this ticker."


def bars_from_sources(sources: Iterable[Any]) -> list[dict[str, Any]]:
    """
    Turn stored daily sources into the OHLC bars `break_notes` reads.

    `TickerDailyStore.search` parses every date with dateparser, which is
    slow across a full history. The admin note reads the stored source.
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


def monday_break_note_html(
    ticker: Ticker, *, as_of: datetime.date | None = None
) -> SafeString | str:
    """
    The Monday note for one ticker, or a short message when bars cannot
    be read.
    """
    as_of = as_of or datetime.date.today()
    try:
        bars = load_daily_bars(ticker)
    except Exception:
        return _UNAVAILABLE
    if not bars:
        return _NO_BARS
    return render_break_notes(break_notes(str(ticker.symbol), bars, as_of), as_of)


def monday_break_notes_html(
    tickers: Sequence[Ticker], *, as_of: datetime.date | None = None
) -> SafeString | str:
    """
    Monday notes for several tickers, one block per symbol.
    """
    if not tickers:
        return "No allocations."
    as_of = as_of or datetime.date.today()
    blocks: list[SafeString | str] = []
    for ticker in tickers:
        blocks.append(
            format_html(
                "<h3>{}</h3>{}",
                ticker.symbol,
                monday_break_note_html(ticker, as_of=as_of),
            )
        )
    return format_html_join("", "{}", ([block] for block in blocks))


def render_break_notes(notes: Sequence[BreakNote], as_of: datetime.date) -> SafeString:
    """
    A table of the weekly, monthly, and quarterly notes.
    """
    rows = format_html_join(
        "",
        "<tr><th>{}</th><td>{}</td><td>{}</td></tr>",
        (
            (
                note.period.capitalize(),
                note.summary,
                _look_html(note.look),
            )
            for note in notes
        ),
    )
    return format_html(
        "<p>Finished bars as of {}. This does not change confidence.</p>"
        + "<table><thead><tr><th>Horizon</th><th>Note</th><th>Look</th></tr>"
        + "</thead><tbody>{}</tbody></table>",
        as_of.isoformat(),
        rows,
    )


def _source_date(value: Any) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    return datetime.datetime.fromisoformat(str(value)).date()


def _look_html(look: str) -> SafeString | str:
    if not look:
        return "—"
    sentences = look.split(" After ")
    parts = [sentences[0], *[f"After {sentence}" for sentence in sentences[1:]]]
    return format_html_join(mark_safe("<br>"), "{}", ((part,) for part in parts))
