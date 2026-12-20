import datetime
from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import overload

from typing_extensions import override

from holdings.positions.common import Copyable, Pythonable
from holdings.positions.sale import PositionSale

SaleListList = list[PositionSale.Pythonic]


def _add_flow(
    flows: dict[datetime.date, Decimal], day: datetime.date, amount: Decimal
) -> None:
    flows[day] = flows.get(day, Decimal("0")) + amount


def _bond_equivalent_yield(flows: dict[datetime.date, Decimal]) -> Decimal:
    """
    Semiannual yield that zeros the present value of *flows*.

    The solved variable is the log of one plus half the quote, so a one-day
    holding still has a finite search range.
    """
    dated = [(day, amount) for day, amount in flows.items() if amount != 0]
    if len(dated) == 0:
        return Decimal("0")

    origin = min(day for day, _amount in dated)
    year = Decimal("365.25")

    def present_value(log_base: Decimal) -> Decimal:
        total = Decimal("0")
        for day, amount in dated:
            elapsed = (day - origin).days
            if elapsed == 0:
                total += amount
                continue
            exponent = -log_base * 2 * Decimal(elapsed) / year
            total += amount * exponent.exp()
        return total

    at_zero = present_value(Decimal("0"))
    if at_zero == 0:
        return Decimal("0")

    if at_zero > 0:
        low = Decimal("0")
        high = Decimal("1")
        while present_value(high) > 0 and high <= Decimal("10000"):
            high *= 2
    else:
        high = Decimal("0")
        low = Decimal("-1")
        while present_value(low) < 0 and low >= Decimal("-10000"):
            low *= 2

    if present_value(low) * present_value(high) > 0:
        return Decimal("0")

    for _ in range(300):
        mid = (low + high) / 2
        value = present_value(mid)
        if value == 0:
            return 2 * (mid.exp() - 1)
        if value > 0:
            low = mid
        else:
            high = mid

    return 2 * (((low + high) / 2).exp() - 1)


class SaleList(Sequence[PositionSale], Pythonable[SaleListList], Copyable):
    """
    Object representing a list of sales that were made on a position.

    .. automethod:: append
    .. automethod:: clear
    .. automethod:: total_profit
    .. automethod:: average_interest
    """

    Pythonic = SaleListList

    _sales: list[PositionSale]

    def __init__(self, sales: Iterable[PositionSale] | None = None) -> None:
        self._sales = list(sales or [])

    def append(self, sale: PositionSale) -> None:
        """
        Append the given *sale* to this list.
        """
        self._sales.append(sale)

    def extend(self, sales: Iterable[PositionSale]) -> None:
        """
        Extend the given *sales* to this list.
        """
        self._sales.extend(sales)

    def clear(self) -> None:
        """
        Clear out this list of sales
        """
        self._sales = []

    def add_split(self, new_symbol: str, proportion: Decimal) -> "SaleList":
        """
        Apply a split to this list using the given *proportion*.
        """
        return SaleList(s.add_split(new_symbol, proportion) for s in self)

    def total_profit(self) -> Decimal:
        """
        Total profit of all contained sales.
        """
        return Decimal(sum(s.profit() for s in self))

    def total_interest(self) -> Decimal:
        """
        Semiannual bond-equivalent yield of these sales.

        Purchases are outflows and sales are inflows. The yield is the single
        semiannual rate that makes those cash flows' present value zero.
        A sale bought and sold on the same day counts as one day held.
        """
        if len(self) == 0:
            return Decimal("0")
        if len(self) == 1:
            return self[0].interest()

        flows: dict[datetime.date, Decimal] = {}
        for sale in self:
            held_days = sale.days_held or 1
            sale_on = sale.purchase_date + datetime.timedelta(days=held_days)
            _add_flow(flows, sale.purchase_date, -sale.investment)
            _add_flow(flows, sale_on, sale.sale_price * sale.quantity)
        return _bond_equivalent_yield(flows)

    @override
    def to_python(self) -> Pythonic:
        return [s.to_python() for s in self]

    @override
    @classmethod
    def from_python(cls, raw: Pythonic) -> "SaleList":
        return cls(PositionSale.from_python(r) for r in raw)

    @override
    def copy(self) -> "SaleList":
        return SaleList(s.copy() for s in self)

    @overload
    def __getitem__(self, index: int) -> PositionSale: ...

    @overload
    def __getitem__(self, index: slice) -> "SaleList": ...

    @override
    def __getitem__(self, index: int | slice) -> "PositionSale | SaleList":
        if isinstance(index, slice):
            return SaleList(self._sales[index])
        return self._sales[index]

    @override
    def __len__(self) -> int:
        return len(self._sales)
