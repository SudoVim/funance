import datetime
from decimal import Decimal
from unittest import TestCase

from holdings.positions.sale import PositionSale
from holdings.positions.sale_list import SaleList


class SaleListTestCase(TestCase):
    def setUp(self) -> None:
        super().setUp()

        self.list = SaleList(
            [
                PositionSale(
                    "AAPL",
                    Decimal("3"),
                    datetime.date(2024, 3, 16),
                    Decimal("200.00"),
                    datetime.date(2025, 3, 16),
                    Decimal("234.56"),
                ),
                PositionSale(
                    "AAPL",
                    Decimal("3"),
                    datetime.date(2024, 9, 16),
                    Decimal("220.00"),
                    datetime.date(2025, 3, 16),
                    Decimal("234.56"),
                ),
            ]
        )


class TotalInterestTests(SaleListTestCase):
    def test(self) -> None:
        self.assertEqual(
            Decimal("0.155153773963785660996520868"), self.list.total_interest()
        )

    def test_slice(self) -> None:
        self.assertEqual(
            Decimal("0.166036053500952274878889454"), self.list[:1].total_interest()
        )

    def test_slice_2(self) -> None:
        self.assertEqual(
            Decimal("0.133590820532492368685979388"), self.list[1:].total_interest()
        )

    def test_real(self) -> None:
        cmp_list = SaleList(
            [
                PositionSale(
                    "AMD",
                    Decimal("2"),
                    datetime.date(2023, 4, 13),
                    Decimal("92.60000000"),
                    datetime.date(2023, 5, 31),
                    Decimal("119.60000000"),
                ),
                PositionSale(
                    "AMD",
                    Decimal("2"),
                    datetime.date(2023, 6, 15),
                    Decimal("125.06000000"),
                    datetime.date(2023, 8, 31),
                    Decimal("105.35000000"),
                ),
                PositionSale(
                    "AMD",
                    Decimal("4"),
                    datetime.date(2023, 5, 9),
                    Decimal("95.67000000"),
                    datetime.date(2023, 8, 31),
                    Decimal("105.35000000"),
                ),
            ]
        )

        self.assertEqual(
            Decimal("0.298486429241897530330452678"), cmp_list.total_interest()
        )

    def test_empty(self) -> None:
        self.assertEqual(Decimal("0"), SaleList().total_interest())

    def test_same_day(self) -> None:
        sale = PositionSale(
            "AAPL",
            Decimal("1"),
            datetime.date(2024, 6, 1),
            Decimal("100.00"),
            datetime.date(2024, 6, 1),
            Decimal("102.00"),
        )
        self.assertEqual(
            Decimal("72.41086681574027235820537972"),
            SaleList([sale]).total_interest(),
        )

    def test_same_day_with_hold(self) -> None:
        sales = self.list.copy()
        sales.append(
            PositionSale(
                "AAPL",
                Decimal("1"),
                datetime.date(2024, 6, 1),
                Decimal("100.00"),
                datetime.date(2024, 6, 1),
                Decimal("102.00"),
            )
        )
        self.assertEqual(
            Decimal("0.157420628052063014335691244"),
            sales.total_interest(),
        )


class CopyTests(SaleListTestCase):
    def test(self) -> None:
        cmp_list = self.list.copy()
        self.assertEqual(self.list.to_python(), cmp_list.to_python())
