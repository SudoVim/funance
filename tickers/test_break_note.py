import datetime
from decimal import Decimal

from django.test import SimpleTestCase

from tickers.break_note import break_note, break_notes, note_from_rates, range_reading
from tickers.luongo import Period


def _rates(
    *,
    period: Period = "weekly",
    count: int = 45,
    upside: str = "0.400",
    downside: str = "0.289",
    none: str = "0.311",
    base_upside: str = "0.285",
    base_downside: str = "0.204",
    base_none: str = "0.511",
):
    return note_from_rates(
        symbol="GGN",
        period=period,
        count=count,
        upside=Decimal(upside),
        downside=Decimal(downside),
        none=Decimal(none),
        base_upside=Decimal(base_upside),
        base_downside=Decimal(base_downside),
        base_none=Decimal(base_none),
    )


class NotePolicyTests(SimpleTestCase):
    def test_weekly_look_names_only_the_side_that_clears_the_gap(self):
        note = _rates()
        self.assertTrue(note.suggest_look)
        self.assertEqual(
            "After this weekly setup, GGN closed through the prior high "
            "40% of the time, against 29% for GGN overall (45 weeks).",
            note.look,
        )
        self.assertNotIn("low", note.look)
        self.assertNotIn("confidence", note.look)
        self.assertNotIn("confidence", note.summary)
        self.assertIn("neither 31%", note.summary)
        self.assertIn("45 weeks", note.summary)

    def test_a_ten_point_gap_is_enough_and_just_under_is_not(self):
        clears = _rates(upside="0.385", base_upside="0.285", downside="0.204")
        misses = _rates(upside="0.384", base_upside="0.285", downside="0.204")
        self.assertTrue(clears.suggest_look)
        self.assertFalse(misses.suggest_look)
        self.assertEqual("", misses.look)

    def test_twenty_nine_examples_do_not_suggest_a_look(self):
        note = _rates(count=29)
        self.assertFalse(note.suggest_look)
        self.assertEqual("", note.look)
        self.assertIn("29 weeks", note.summary)

    def test_both_sides_are_named_when_both_clear_the_gap(self):
        note = _rates(downside="0.400", base_downside="0.204")
        self.assertIn("prior high", note.look)
        self.assertIn("prior low", note.look)

    def test_monthly_shows_the_rates_and_does_not_suggest(self):
        note = _rates(period="monthly")
        self.assertFalse(note.suggest_look)
        self.assertEqual("", note.look)
        self.assertEqual(Decimal("0.400"), note.upside)
        self.assertIn("GGN monthly", note.summary)

    def test_quarterly_stops_at_the_count(self):
        note = _rates(period="quarterly", count=1, upside="1", downside="0", none="0")
        self.assertFalse(note.suggest_look)
        self.assertEqual("", note.look)
        self.assertIsNone(note.upside)
        self.assertIsNone(note.base_upside)
        self.assertEqual("This quarterly setup has been seen 1 time.", note.summary)

    def test_an_unseen_setup_has_no_rates(self):
        note = note_from_rates(symbol="NEM", period="weekly", count=0)
        self.assertFalse(note.suggest_look)
        self.assertIsNone(note.upside)
        self.assertEqual("This weekly setup has not been seen before.", note.summary)


def _day(
    day: datetime.date, close: str, *, low: str = "9", high: str = "12"
) -> dict[str, object]:
    return {
        "date": day,
        "open": Decimal("10"),
        "high": Decimal(high),
        "low": Decimal(low),
        "close": Decimal(close),
    }


class BreakNoteTests(SimpleTestCase):
    def test_three_horizons_use_the_last_finished_bar(self):
        bars = [
            _day(datetime.date(2024, 1, 2), "11"),
            _day(datetime.date(2024, 1, 8), "11.5"),
            _day(datetime.date(2024, 1, 15), "12"),
            _day(datetime.date(2024, 1, 22), "9"),
            _day(datetime.date(2024, 6, 3), "13"),
        ]
        notes = break_notes("GGN", bars, datetime.date(2024, 6, 4))
        self.assertEqual(
            ["weekly", "monthly", "quarterly"], [note.period for note in notes]
        )
        weekly = notes[0]
        self.assertGreater(weekly.count, 0)
        self.assertFalse(weekly.suggest_look)
        self.assertIsNotNone(weekly.upside)

    def test_the_open_week_is_not_the_setup(self):
        bars = [
            _day(datetime.date(2024, 1, 2), "11"),
            _day(datetime.date(2024, 1, 8), "11"),
            _day(datetime.date(2024, 1, 15), "11"),
            _day(datetime.date(2024, 1, 22), "11"),
            _day(datetime.date(2024, 1, 29), "11"),
            _day(datetime.date(2024, 2, 5), "8", low="8"),
        ]
        during = break_note("GGN", bars, "weekly", datetime.date(2024, 2, 6))
        after = break_note("GGN", bars, "weekly", datetime.date(2024, 2, 12))
        self.assertEqual(2, during.count)
        self.assertEqual(0, after.count)

    def test_the_range_is_the_last_finished_bar(self):
        bars = [
            _day(datetime.date(2024, 1, 2), "11"),
            _day(datetime.date(2024, 1, 8), "11"),
            _day(datetime.date(2024, 1, 15), "11"),
            _day(datetime.date(2024, 1, 22), "11"),
            _day(datetime.date(2024, 1, 29), "11", low="9.5", high="12.5"),
            _day(datetime.date(2024, 2, 5), "8", low="8", high="8.5"),
        ]
        reading = range_reading(
            bars, "weekly", datetime.date(2024, 2, 6), Decimal("10")
        )
        self.assertEqual(Decimal("12.5"), reading.high)
        self.assertEqual(Decimal("9.5"), reading.low)
        self.assertEqual(Decimal("2.5"), reading.high_delta)
        self.assertEqual(Decimal("0.25"), reading.high_delta_percent)
        self.assertEqual(Decimal("-0.5"), reading.low_delta)
        self.assertEqual(Decimal("-0.05"), reading.low_delta_percent)

    def test_a_seen_setup_splits_the_next_bar_three_ways(self):
        bars = [
            _day(datetime.date(2024, 1, 2), "11"),
            _day(datetime.date(2024, 1, 8), "11.5"),
            _day(datetime.date(2024, 1, 15), "12"),
            _day(datetime.date(2024, 1, 22), "9"),
            _day(datetime.date(2024, 6, 3), "13"),
        ]
        reading = range_reading(
            bars, "weekly", datetime.date(2024, 6, 4), Decimal("10")
        )
        self.assertGreater(reading.count, 0)
        assert reading.upside is not None
        assert reading.downside is not None
        assert reading.inside is not None
        self.assertEqual(
            Decimal("1"),
            reading.upside + reading.downside + reading.inside,
        )
