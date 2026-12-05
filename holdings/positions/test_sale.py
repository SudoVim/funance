import datetime
from decimal import Decimal
from unittest import TestCase

from holdings.positions.sale import PositionSale


class PositionSaleTestCase(TestCase):
    def setUp(self) -> None:
        super().setUp()

        self.sale = PositionSale(
            "AAPL",
            Decimal("3"),
            datetime.date(2024, 3, 16),
            Decimal("200.00"),
            datetime.date(2025, 3, 16),
            Decimal("234.56"),
        )


class ProfitTests(PositionSaleTestCase):
    def test(self) -> None:
        self.assertEqual(Decimal("103.68"), self.sale.profit())


class InterestTests(PositionSaleTestCase):
    def test(self) -> None:
        self.assertEqual(Decimal("0.166036053500952274878889454"), self.sale.interest())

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
            sale.interest(),
        )
