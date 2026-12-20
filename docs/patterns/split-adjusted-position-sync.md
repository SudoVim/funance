---
schema: 1
id: split-adjusted-position-sync
title: Sync rewrites actions and sales into current split-adjusted units
non_obvious: true
areas:
  - holdings/account.py
  - holdings/fidelity.py
  - holdings/positions/position.py
  - holdings/positions/position_set.py
  - docs/holdings.rst
---

## Pattern

This pattern is non-obvious. A split, reverse split, merger split, or distribution rescales in-memory buys, sells, and sale lots. Append-only sync would skip stored actions and sales dated on or before the latest stored row, so earlier buys would stay in pre-split units while later sells landed in post-split units. FIFO replay of those mixed rows, including `shore_up_buy_actions`, would not match live `position.cost_basis`.

`sync_positions` therefore rewrites `HoldingAccountAction` and `HoldingAccountSale` rows from the latest parse. After a reverse split or merger rename, the live position sits on the new symbol and the old symbol is absent from the parse. Sync deletes that old `HoldingAccountPosition`, so the old rows are not left orphaned or double-counted. Sync also writes the old-to-new mapping to `HoldingAccountSymbolRename`. Pattern id `symbol-rename-mapping`. Generations stay append-only by date. An empty parse does not delete stored positions.

A statement seeds opening buys dated on the statement day. Those buys stand for holdings already held then. Activity files only contain later trades. `cost_basis_as_of` includes statement-dated opening buys even when the as-of date is before the statement date. It reads the statement date from the filename stored in Postgres and FIFO-replays `HoldingAccountAction` rows. HTTP serializers and views use that stored state. They do not reopen `HoldingAccountDocument` files from disk on a request.

Stored action quantities after sync are current-unit quantities. `cost_basis_as_of` returns remaining dollar cost, which a split does not change. It does not reconstruct the share count the broker showed on a past date. The full list of purposes and assumptions is `docs/holdings.rst` "Purpose and assumptions".

Existing rows written by the old append-only sync are not rewritten automatically on deploy. After deploying this change, run `parse_positions` once per holding account (admin action or API endpoint) so stored actions and sales are rewritten in split-adjusted units, any stale renamed-symbol positions are cleaned up, and reverse-split or merger renames are recorded.

When a reverse split or merger deletes the old symbol's `HoldingAccountPosition`, its manual `ticker` FK link is deleted with it, and the new symbol's row starts with `ticker = NULL` until relinked in Django admin. Until relinked, `HoldingAccount.positions_by_ticker` and `allocate_from_position` skip it.

## Seen in

`holdings/account.py` `sync_positions` and `cost_basis_as_of`. `holdings/fidelity.py` `statement_filename_date`. `docs/holdings.rst`.
