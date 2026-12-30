---
schema: 1
id: trade-window-recent-trades
title: Fund version allocations expose recent trade dates for wash awareness
non_obvious: true
areas:
  - holdings/trade_window.py
  - funds/api.py
  - funds/serializers.py
  - docs/api.rst
  - docs/holdings.rst
---

## Pattern

This pattern is non-obvious. The fund version UI needs one informational badge per
position when a symbol was bought or sold recently. That is not the symmetric
±30 calendar days around an assumed sale session in `docs/sale-review.rst`. The
API uses a **backward** window: inclusive `[as_of - 30 days, as_of]`.

Purpose: wash-sale awareness before editing allocation actions—checking the
30-day window before trading a position.

Assumptions:

- Trades are synced `HoldingAccountAction` and `HoldingAccountSale` rows on
  holding accounts linked to the portfolio. Planned `version_action` rows are
  ignored.
- Buys use `action=buy` and `purchased_on`. Sells union `HoldingAccountSale.sale_date`
  and `action=sell` `purchased_on`; the same calendar date counts once.
- Symbol labels follow `symbol-rename-mapping`. One `PortfolioTradeWindowIndex`
  load per portfolio per request avoids N+1 on nested allocations.
- Optional query `as_of=YYYY-MM-DD` on `fund_versions` and `fund_version_allocations`
  GET list/retrieve; default `datetime.date.today()` in the server timezone.
- Fields never block saves.

## Seen in

`holdings/trade_window.py`. `FundVersionSerializer` / `FundVersionAllocationSerializer`.
`FundVersionViewSet` and `FundVersionAllocationViewSet` list and retrieve.