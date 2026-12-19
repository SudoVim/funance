import datetime
from decimal import Decimal

from django.test import SimpleTestCase

from tickers.luongo import (
    Probabilities,
    aggregate_bars,
    annotate_ohlc,
    break_brier,
    completed_bars,
    walk_forward_breaks,
)


def bar(
    day: datetime.date,
    open_: str,
    high: str,
    low: str,
    close: str,
) -> dict[str, object]:
    return {
        "date": day,
        "open": Decimal(open_),
        "high": Decimal(high),
        "low": Decimal(low),
        "close": Decimal(close),
    }


class AnnotateTests(SimpleTestCase):
    def test_close_through_the_prior_low_reverses_an_uptrend(self):
        entries = annotate_ohlc(
            [
                bar(datetime.date(2024, 1, 1), "10", "12", "9", "11"),
                bar(datetime.date(2024, 1, 8), "11", "13", "10", "12"),
                bar(datetime.date(2024, 1, 15), "12", "14", "11", "13"),
                bar(datetime.date(2024, 1, 22), "13", "16", "12", "15"),
                bar(datetime.date(2024, 1, 29), "15", "15", "10", "9"),
            ]
        )

        self.assertEqual("up", entries[0]["direction"])
        self.assertEqual("up", entries[0]["trend"])
        self.assertNotIn("type", entries[0])
        self.assertEqual("up", entries[1]["trend"])
        self.assertEqual("outside", entries[3]["type"])
        self.assertEqual("upside", entries[3]["break"])
        self.assertIsNone(entries[3]["reversal"])
        self.assertEqual("down", entries[4]["direction"])
        self.assertEqual("downside", entries[4]["break"])
        self.assertEqual("down", entries[4]["trend"])
        self.assertEqual("downside", entries[4]["reversal"])
        self.assertEqual("one_bar", entries[4]["reversal_type"])

    def test_a_flat_close_counts_as_down(self):
        entries = annotate_ohlc([bar(datetime.date(2024, 1, 1), "10", "11", "9", "10")])
        self.assertEqual("down", entries[0]["direction"])

    def test_a_wick_through_the_high_is_not_a_break(self):
        entries = annotate_ohlc(
            [
                bar(datetime.date(2024, 1, 1), "10", "12", "9", "11"),
                bar(datetime.date(2024, 1, 8), "11", "13", "10", "12"),
                bar(datetime.date(2024, 1, 15), "12", "14", "11", "13"),
            ]
        )
        self.assertEqual("outside", entries[2]["type"])
        self.assertIsNone(entries[2]["break"])

    def test_two_bar_reversal_uses_the_bar_before_last(self):
        entries = annotate_ohlc(
            [
                bar(datetime.date(2024, 1, 1), "10", "11", "9", "10.5"),
                bar(datetime.date(2024, 1, 8), "10.5", "12", "10", "11.5"),
                bar(datetime.date(2024, 1, 15), "11.5", "12", "10.2", "10.4"),
                bar(datetime.date(2024, 1, 22), "10.4", "10.5", "8", "8.5"),
            ]
        )
        self.assertEqual("up", entries[2]["trend"])
        self.assertIsNone(entries[2]["reversal"])
        self.assertEqual("down", entries[3]["trend"])
        self.assertEqual("downside", entries[3]["reversal"])
        self.assertEqual("two_bar", entries[3]["reversal_type"])

    def test_annotation_does_not_change_the_input(self):
        original = [bar(datetime.date(2024, 1, 1), "10", "11", "9", "10.5")]
        _ = annotate_ohlc(original)
        self.assertNotIn("direction", original[0])


class AggregateTests(SimpleTestCase):
    def test_iso_week_keeps_late_december_out_of_january(self):
        bars = aggregate_bars(
            [
                bar(datetime.date(2024, 1, 2), "1", "2", "1", "2"),
                bar(datetime.date(2024, 12, 30), "10", "11", "9", "10"),
                bar(datetime.date(2024, 12, 31), "10", "12", "9", "11"),
            ],
            "weekly",
        )
        self.assertEqual(2, len(bars))
        self.assertEqual(datetime.date(2024, 1, 2), bars[0]["date"])
        self.assertEqual(Decimal("2"), bars[0]["close"])
        self.assertEqual(datetime.date(2024, 12, 30), bars[1]["date"])
        self.assertEqual(Decimal("12"), bars[1]["high"])
        self.assertEqual(Decimal("11"), bars[1]["close"])

    def test_quarters_follow_the_calendar(self):
        bars = aggregate_bars(
            [
                bar(datetime.date(2024, 4, 1), "1", "1", "1", "1"),
                bar(datetime.date(2024, 7, 1), "2", "2", "2", "2"),
                bar(datetime.date(2024, 12, 2), "3", "4", "3", "4"),
            ],
            "quarterly",
        )
        self.assertEqual(
            [
                datetime.date(2024, 4, 1),
                datetime.date(2024, 7, 1),
                datetime.date(2024, 12, 2),
            ],
            [entry["date"] for entry in bars],
        )

    def test_open_period_is_dropped(self):
        bars = completed_bars(
            [
                bar(datetime.date(2024, 1, 2), "1", "2", "1", "2"),
                bar(datetime.date(2024, 1, 3), "2", "3", "2", "3"),
            ],
            "weekly",
            datetime.date(2024, 1, 4),
        )
        self.assertEqual([], bars)


class ProbabilityTests(SimpleTestCase):
    def _series(self) -> list[dict[str, object]]:
        # Four copies of one up week, then a down week that closes through
        # the prior low, then another up week. Enough repeats to count.
        days = [
            datetime.date(2024, 1, 1),
            datetime.date(2024, 1, 8),
            datetime.date(2024, 1, 15),
            datetime.date(2024, 1, 22),
            datetime.date(2024, 1, 29),
            datetime.date(2024, 2, 5),
        ]
        prices = [
            ("10", "11", "9", "10.5"),
            ("10.5", "12", "10", "11.5"),
            ("11.5", "13", "11", "12.5"),
            ("12.5", "14", "12", "13.5"),
            ("13.5", "14", "10", "11"),
            ("11", "15", "11", "14.5"),
        ]
        return [bar(day, *price) for day, price in zip(days, prices, strict=True)]

    def test_rates_include_bars_that_did_not_break(self):
        setup = {
            "break": "upside",
            "prev_break": None,
            "trend": "up",
            "type": "outside",
            "reversal": None,
        }
        entries = [
            setup,
            {**setup, "break": None},
            setup,
            {**setup, "break": "downside"},
            setup,
            setup,
        ]
        probabilities = Probabilities(entries, use_prev_break=False).get_probabilities(
            setup
        )
        self.assertEqual(3, probabilities["count"])
        shares = probabilities["break"]
        self.assertEqual(Decimal("1") / Decimal("3"), shares["upside"])
        self.assertEqual(Decimal("1") / Decimal("3"), shares["downside"])
        self.assertEqual(Decimal("1") / Decimal("3"), shares["none"])

    def test_a_short_bar_has_no_setup(self):
        annotated = annotate_ohlc(self._series())
        self.assertEqual({}, Probabilities(annotated).get_probabilities(annotated[0]))

    def test_walk_forward_does_not_count_the_outcome_bar(self):
        forecasts = walk_forward_breaks(self._series(), use_prev_break=False)
        self.assertTrue(forecasts)
        self.assertEqual(0, forecasts[0]["count"])
        scored = break_brier(forecasts, side="upside", min_count=1)
        self.assertIsNotNone(scored)
        assert scored is not None
        self.assertLess(scored["count"], len(forecasts))
