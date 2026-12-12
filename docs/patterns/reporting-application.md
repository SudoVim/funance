---
schema: 1
id: reporting-application
title: One function is the source of truth for a reporting application
non_obvious: true
status: proposed
verified_by: ""
verified_at: ""
areas:
  - funance/reporting.py
  - funds/portfolio/version_summary.py
---

## Pattern

`funance/reporting.py` lists reporting applications. Each id points at one function. That function's return value is the source of truth for the application's facts. Readers call `report_for(application)` or the function it names. They do not assemble those facts again from queries of their own.

A request for a fact the function does not return is a change to that function, with a test. The catalog entry stays on the same function. Stored prose is written from the function. It is not a second source.

`portfolio_version` points at `portfolio_version_report` in `funds/portfolio/version_summary.py`. `version_summary_context` calls it. `write_version_summary` stores prose written from it.

## Seen in

`funance/reporting.py` is the catalog. `funds/portfolio/version_summary.py` is the `portfolio_version` application.
