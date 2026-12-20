---
schema: 1
id: sell-remove-changes-portfolio-shares
title: SELL_REMOVE_SHARES also changes portfolio shares
non_obvious: true
areas:
  - funds/version_actions.py
  - funds/test_version_actions.py
---

## Pattern

`apply_portfolio_share_action` changes `portfolio_shares` from the fund version's action. It does not read allocation actions. A fund `HOLD` therefore leaves `portfolio_shares` unchanged in this function, even when a position is `BUY` or `SELL_REMOVE_SHARES`.

`apply_version_actions` changes `portfolio_shares` again, in its first loop, for `SELL_REMOVE_SHARES` and `BUY`. The brokerage-share gap is the one that name would have if its fund shares matched its position weight, not the `shares` stored on the row. The sell delta is that gap minus `modify_shares`. The buy delta is that gap plus `modify_shares`. That delta times `current_price`, divided by `start_budget / current_shares`, is added to `portfolio_shares`. When the fund budget already matches the positions, the gap is zero and the change is the trade alone. When they differ, that fund-level gap is folded into the traded name's portfolio-share change. `SELL_REALLOCATE_SHARES` is not in this loop. A stale fund-share split does not change this result. The unallocated fund-share pool then goes to `FLOAT` names in proportion to position value. Each FLOAT is quantized alone; the last FLOAT receives the leftover so the pool still sums to the unallocated count.

A sale already expressed as `HOLD_AND_REMOVE` on the fund is counted a second time when the allocation is still `SELL_REMOVE_SHARES`. The two functions look like sequential steps. The first loop of the second function repeats the portfolio-share effect of a remove.

## Seen in

`funds/version_actions.py`. `apply_portfolio_share_action` is the fund-level change. The first loop of `_apply_version_actions` is the allocation-level change to the same `portfolio_shares` field.
