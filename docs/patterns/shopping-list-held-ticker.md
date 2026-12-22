---
schema: 1
id: shopping-list-held-ticker
title: Shopping list held quantity follows the linked ticker symbol
non_obvious: true
areas:
  - funds/shopping_list.py
  - funds/test_shopping_list.py
  - docs/funds.rst
---

## Pattern

This pattern is non-obvious. A brokerage position can store a `ticker_symbol` that differs from the linked `Ticker.symbol`. Fidelity keeps Petrobras preferred as `PBRA` on the position row, and the ticker row is `PBR-A`. Spot bitcoin is `BTC` on the position row, and the ticker row is `BTC-USD`. Fund allocations key on `Ticker.symbol`. Matching shopping-list holdings by `ticker_symbol` leaves those allocations looking unheld.

Purpose: count the live brokerage quantity against the same ticker the active allocation uses.

Assumptions:

- When `HoldingAccountPosition.ticker` is set, `held_quantity` is keyed by `position.ticker.symbol`.
- When that foreign key is still null, `held_quantity` is keyed by `position.ticker_symbol`.
- The shopping-list loader prefetches `holding_accounts__positions__ticker` so that lookup stays off the per-row query path.
- `held_quantity` stays the raw quantity sum, including fractions. It is not `int`-truncated `position_shares`.

## Seen in

`funds/shopping_list.py` `_held_symbol` and `_held_quantities`. `funds/test_shopping_list.py`. `docs/funds.rst` shopping list assumptions.
