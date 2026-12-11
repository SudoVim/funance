---
schema: 1
id: module-level-self
title: Domain functions take the model as self at module level
non_obvious: true
status: proposed
verified_by: ""
verified_at: ""
areas:
  - funds/funds.py
  - funds/portfolio/portfolio.py
  - holdings/account.py
---

## Pattern

Domain helpers in `funds/funds.py`, `funds/portfolio/portfolio.py`, and `holdings/account.py` are module-level functions whose first argument is named `self` and is the model instance. RQ jobs in those modules keep the same shape. Call them as `create_new_versions(portfolio)`, not as methods on the instance. Do not convert them into model methods in passing.

## Seen in

`create_new_versions` and the other helpers in `funds/portfolio/portfolio.py`, plus the matching modules listed in `areas`.
