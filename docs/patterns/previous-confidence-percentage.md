# Previous rolled-up confidence on fund version API

This behavior is non-obvious.

## Purpose

Expose how fund- and position-level **rolled-up** conviction changed since the
prior portfolio rebalance, so the fund version UI can show deltas without N+1
queries or a second round trip.

## Contract

- `FundVersionSerializer.previous_confidence_percentage` — same decimal format
  as `confidence_percentage` on the matching `FundVersion` for this `fund` on
  `fund_version.portfolio_version.parent`. `null` when there is no parent
  portfolio version or no fund row on that version.
- `FundVersionAllocationSerializer.previous_position_confidence_percentage` —
  same decimal format as `position_confidence_percentage` for the same `ticker`
  on that parent fund version. `null` when absent (including new tickers).
- Present on `fund_versions` list/retrieve (including nested allocations) and
  `fund_version_allocations` list/retrieve when not using confidence history
  query params. Not on `portfolio_versions` nest or history serializer.

## Assumptions

- “Previous” means `PortfolioVersion.parent`, not `FundVersion.parent` alone
  (they align after `create_new_versions`).
- Values are rolled-up percentages from `funds/confidence.py`, not differences
  and not raw weekly/monthly/quarterly integers.
- One batched load of parent portfolio version fund rows per HTTP request;
  see `funds/previous_confidence.py`.

## Code

`funds/previous_confidence.py`, `funds/serializers.py`, `funds/api.py`.
