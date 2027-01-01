---
schema: 1
id: trade-window-recent-trades
title: Fund version allocations expose recent trade dates for wash awareness
non_obvious: true
areas:
  - holdings/trade_window.py
  - funds/api.py
  - funds/serializers.py
  - funds/shopping_list.py
  - funds/portfolio/recent_activity.py
  - docs/api.rst
  - docs/holdings.rst
---

## Pattern

This pattern is non-obvious. The fund version UI needs one informational badge per
position when a symbol was bought or sold recently. That is not the symmetric
±30 calendar days around an assumed sale session in `docs/sale-review.rst`. The
API uses a **backward-only** window: inclusive `[as_of - 30 days, as_of]` (up to
31 calendar dates when both endpoints count).

Purpose: wash-sale awareness before editing allocation actions—checking the
30-day window before trading a position.

Assumptions:

- **Scope:** all holding accounts on the portfolio. Active and closed fund
  versions both show **live** synced brokerage dates, not trades clipped to the
  version's `started_at` / `ended_at`.
- **Default anchor:** `timezone.localdate()` when `as_of` is omitted (Django
  `TIME_ZONE`; clients pass `as_of` when the user's local calendar differs).
- **Counts as buy:** `HoldingAccountAction` with `action=buy` (Fidelity dividend
  reinvestments parse as buys).
- **Counts as sell:** union of `HoldingAccountSale.sale_date` and `action=sell`
  `purchased_on`; same calendar day counted once.
- **Does not count:** `HoldingAccountGeneration` cash events, Fidelity transfers,
  splits/mergers, planned `version_action` / `modify_shares`.
- Symbol labels follow `symbol-rename-mapping`. `PortfolioTradeWindowIndex`
  filters in SQL to the window, aggregates per position, memoizes per symbol;
  one index per portfolio per request avoids N+1.
- Apply detail `POST` responses include the same fields when optional `as_of`
  is on the request (same as GET retrieve).
- Fields never block saves.
- **Recent activity blotter:** `GET /api/v1/portfolios/{id}/recent_activity/`
  returns the same `actions`, `sales`, and `generations` row shapes as
  `portfolio_versions/{id}/activity/`, scoped to this backward window instead
  of the version calendar. Optional `fund=` uses tickers on the fund's active
  version, or the newest fund version when none is active. Optional `ticker=`
  is case-insensitive with rename chains. No active portfolio version is
  required.

## Seen in

`holdings/trade_window.py`. `FundVersionSerializer` / `FundVersionAllocationSerializer`.
`FundVersionViewSet` and `FundVersionAllocationViewSet` list and retrieve; apply POSTs
on `FundVersionViewSet`. `GET /api/v1/portfolios/{id}/shopping_list/` in
`funds/shopping_list.py` (sell rows anchor on the Monday sale session; buy rows
use request `as_of`). `PortfolioViewSet.recent_activity` and
`funds/portfolio/recent_activity.py`.