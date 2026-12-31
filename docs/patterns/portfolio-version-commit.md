---
schema: 1
id: portfolio-version-commit
title: Active portfolio version commit lock
non_obvious: true
areas:
  - funds/api.py
  - funds/portfolio/portfolio.py
  - funds/portfolio/models.py
---

## Pattern

`PortfolioVersion.committed_at` locks planning edits for the portfolio's **active**
version. Committed means `committed_at is not None`. `planning_writes_allowed`
returns false when the active version is committed.

While locked, the API rejects allocation PATCH/DELETE, fund version PATCH,
fund-version apply and preview POSTs, and shopping-list check PUT. Read APIs,
brokerage parse/sync, performance sync, and `create_new_versions` are unchanged.
The new active version after rollover starts with `committed_at=null`. There is
no uncommit endpoint in v1; Django admin may clear `committed_at` for emergencies.

Django admin is the operational escape hatch: fund-version allocate/apply/reset
actions and portfolio `reset_shares_to_value` are not gated by
`planning_writes_allowed`. Only the REST API enforces the lock so the React app
cannot edit a committed plan; admins can still run those buttons when needed.

## Seen in

`POST /api/v1/portfolio_versions/{id}/commit/` calls `commit_version` only when
the row is `portfolio.active_version`. The call is idempotent when already
committed. Guards live in `funds/api.py` and use `planning_writes_allowed` from
`funds/portfolio/portfolio.py`.
