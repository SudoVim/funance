---
schema: 1
id: symbol-rename-mapping
title: Sync records ticker renames so older allocations still find the live position
non_obvious: true
areas:
  - holdings/account.py
  - holdings/models.py
  - holdings/positions/position_set.py
  - funds/portfolio/version_figures.py
  - docs/holdings.rst
---

## Pattern

This pattern is non-obvious. A reverse split or merger can change the ticker. `PositionSet.add_split` moves the in-memory position to the new symbol. `sync_positions` then deletes the old `HoldingAccountPosition`. Older portfolio versions still allocate the ticker that was current when the version was snapshotted. Matching only the live `ticker_symbol` would drop that version's cost basis.

Purpose: keep remaining purchase cost for those older allocations after the live row has moved.

Assumptions:

- Parse records each observed `from_symbol -> to_symbol` on the `PositionSet`. `ActivityParser` copies that set between activity files, and `copy` keeps the mappings.
- `sync_positions` writes those mappings to `HoldingAccountSymbolRename`, alongside `HoldingAccount.aliases_dict`. Aliases still map CUSIPs and other discoverable symbols for the parser. Rename rows are the old-to-new ticker history.
- A later parse upserts a mapping for the same `from_symbol`. It does not delete earlier mappings, because older versions still need them.
- Resolution prefers a live position whose `ticker_symbol` is the allocated symbol. If that row is gone, it follows the chain, including `A -> B -> C`. A cycle stops.
- Resolved position primary keys are deduplicated. A version or lookup that names both `OLD` and `NEW` counts the live holding once.
- Deploy does not invent rename rows. Run `parse_positions` once per holding account after deploy so sync can record the mappings from the stored activity files.

`cost_basis_as_of` and `funds/portfolio/version_figures.py` both use that resolution. HTTP serializers and views read the stored mapping. They do not reopen activity files on the request.

## Seen in

`holdings/positions/position_set.py` `add_split`. `holdings/account.py` `sync_symbol_renames`, `follow_symbol_rename`, `resolve_positions_for_symbols`, and `cost_basis_as_of`. `funds/portfolio/version_figures.py`. `docs/holdings.rst`.
