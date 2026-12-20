---
schema: 1
id: version-cost-basis-as-of
title: Version cost basis is reconstructed as of a date, including splits
non_obvious: true
areas:
  - funds/portfolio/version_figures.py
  - holdings/account.py
  - holdings/fidelity.py
---

## Pattern

Stored `HoldingAccountAction` rows are append-only. A split, reverse split, merger split, or distribution rescales in-memory buys and sells, but sync does not rewrite actions already stored. Later sells can sit in post-split quantities beside earlier buys in pre-split quantities. Replaying those stored rows FIFO mixes the two units. A reverse split or merger that renames a ticker also leaves the older buys on the old symbol's position row.

`start_cost_basis` and a closed version's `current_cost_basis` therefore parse the holding account's documents through the as-of date. That replay applies the corporate action before later trades, and a rename keeps the lots on the new symbol. An account with no documents falls back to stored buy cost minus stored sale-lot cost, which stays the same across a split because `quantity * price` does not change. An open version still reads live `position.cost_basis` for the current end.

## Seen in

`funds/portfolio/version_figures.py` reconstructs the as-of cost. `holdings/account.py` `parse_positions` accepts `as_of`. `holdings/fidelity.py` skips activity rows after that date.
