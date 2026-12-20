---
schema: 1
id: version-cost-basis-as-of
title: Version cost basis is remaining purchase cost as of a date from Postgres
non_obvious: true
areas:
  - funds/portfolio/version_figures.py
  - holdings/account.py
---

## Pattern

This pattern is non-obvious. `start_cost_basis` and `current_cost_basis` are remaining purchase cost of the tickers allocated on that portfolio version. They are not the live `FundVersion.cost_basis` walk, which skips a position whose `ticker` foreign key is null. Version figures match `HoldingAccountPosition.ticker_symbol` to the allocation ticker, so an unlinked row still counts and an open version's current cost agrees with start cost. An older allocation to a ticker that a reverse split or merger renamed is resolved through `HoldingAccountSymbolRename`. Pattern id `symbol-rename-mapping`.

The as-of replay is the same Postgres FIFO as `holdings.account.cost_basis_as_of`. Sync has already rewritten actions into split- and distribution-adjusted units. Statement opening buys dated on the statement day still count when the as-of date is before that statement. HTTP serializers and views read those stored rows. They do not reopen `HoldingAccountDocument` files from disk.

`start_cost_basis` uses the day before `started_at`. A closed version's `current_cost_basis` uses `ended_at`. An open version uses the stored book. Sale revenue and dividend revenue stay account-wide for the version window. Cost basis stays limited to allocated tickers. `create_new_versions` writes the same timestamp onto the previous version's `ended_at` and the new version's `started_at`, so a sale on that calendar day is inside both windows, while the new version's start cost still excludes that day's trades.

## Seen in

`funds/portfolio/version_figures.py` computes the figures. `holdings/account.py` `cost_basis_as_of` is the Postgres helper. Pattern id `split-adjusted-position-sync` is the sync those rows rely on. Pattern id `symbol-rename-mapping` is how an older allocated ticker finds the live renamed position. Listing several versions through `PortfolioVersionViewSet` loads one cost book per portfolio.
