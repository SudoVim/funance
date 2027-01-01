"""
Import holdings rows onto ``FundHoldingsSnapshot`` for external fund templates.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import TypedDict

from django.db import transaction

from funds.models import FundHoldingsSnapshot, FundHoldingsSnapshotHolding
from tickers.models import TICKER_LENGTH, Ticker


class HoldingsImportRow(TypedDict):
    symbol: str
    weight: Decimal


def normalize_snapshot_symbol(raw: str) -> str:
    symbol = raw.strip().upper()
    if not symbol:
        raise ValueError("Ticker symbol may not be blank.")
    if len(symbol) > TICKER_LENGTH:
        raise ValueError(f"Ticker symbol must be at most {TICKER_LENGTH} characters.")
    return symbol


def resolve_ticker_for_import(raw_symbol: str) -> Ticker:
    symbol = normalize_snapshot_symbol(raw_symbol)
    existing = Ticker.objects.filter(symbol__iexact=symbol).first()
    if existing is not None:
        return existing
    ticker, _ = Ticker.objects.get_or_create(symbol=symbol)
    return ticker


def aggregate_holdings_rows(
    rows: Sequence[Mapping[str, object]],
) -> list[HoldingsImportRow]:
    if not rows:
        raise ValueError("Holdings list may not be empty.")

    by_symbol: dict[str, Decimal] = {}
    for index, row in enumerate(rows):
        raw_symbol = row.get("symbol")
        if raw_symbol is None:
            raise ValueError(f"Row {index + 1} is missing symbol.")
        symbol = normalize_snapshot_symbol(str(raw_symbol))

        raw_weight = row.get("weight")
        if raw_weight is None:
            raise ValueError(f"Row {index + 1} is missing weight.")
        try:
            weight = Decimal(str(raw_weight))
        except (InvalidOperation, TypeError) as exc:
            raise ValueError(f"Row {index + 1} has an invalid weight.") from exc
        if weight <= 0:
            raise ValueError(f"Row {index + 1} weight must be greater than zero.")

        by_symbol[symbol] = by_symbol.get(symbol, Decimal("0")) + weight

    return [
        {"symbol": symbol, "weight": weight} for symbol, weight in by_symbol.items()
    ]


def parse_holdings_csv(text: str) -> list[HoldingsImportRow]:
    if not text.strip():
        raise ValueError("CSV body is empty.")
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise ValueError("CSV must include a header row.")
    normalized_headers = {
        (name or "").strip().lower(): name for name in reader.fieldnames
    }
    symbol_key = normalized_headers.get("symbol")
    weight_key = normalized_headers.get("weight")
    if symbol_key is None or weight_key is None:
        raise ValueError("CSV header must include symbol and weight columns.")

    raw_rows: list[dict[str, object]] = []
    for _line_number, row in enumerate(reader, start=2):
        symbol_cell = (row.get(symbol_key) or "").strip()
        weight_cell = (row.get(weight_key) or "").strip()
        if not symbol_cell and not weight_cell:
            continue
        raw_rows.append({"symbol": symbol_cell, "weight": weight_cell})

    if not raw_rows:
        raise ValueError("CSV has no data rows.")

    try:
        return aggregate_holdings_rows(raw_rows)
    except ValueError as exc:
        raise ValueError(str(exc)) from exc


@transaction.atomic
def replace_snapshot_holdings(
    snapshot: FundHoldingsSnapshot,
    rows: Sequence[HoldingsImportRow],
) -> list[FundHoldingsSnapshotHolding]:
    aggregated = aggregate_holdings_rows(rows)
    _ = snapshot.holdings.all().delete()
    created: list[FundHoldingsSnapshotHolding] = []
    for row in aggregated:
        ticker = resolve_ticker_for_import(row["symbol"])
        created.append(
            FundHoldingsSnapshotHolding(
                snapshot=snapshot,
                ticker=ticker,
                weight=row["weight"],
            )
        )
    return list(FundHoldingsSnapshotHolding.objects.bulk_create(created))


def holdings_rows_from_json_payload(
    holdings: Iterable[Mapping[str, object]],
) -> list[HoldingsImportRow]:
    return aggregate_holdings_rows(list(holdings))
