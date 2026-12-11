---
schema: 1
id: 001-weekly-version-summary
title: Weekly summary when a portfolio version is created
status: in_progress
priority: 50
areas:
  - funds/portfolio
  - funds/api.py
  - funds/serializers.py
depends_on: []
after: []
overlaps: []
claimed_by: "bc-422b2aac-b8a8-4ae2-b08a-05866821baa3"
claimed_at: "2026-12-11"
stack:
  - pr: 100
    branch: cursor/001-claim-baa3
    base: master
  - pr: 101
    branch: cursor/001-fill-week-summary-baa3
    base: cursor/001-claim-baa3
  - pr: 103
    branch: cursor/001-expose-week-summary-baa3
    base: cursor/001-fill-week-summary-baa3
  - pr: 105
    branch: cursor/001-write-tests-baa3
    base: cursor/001-expose-week-summary-baa3
---

## Summary

When `create_new_versions` closes the previous `PortfolioVersion`, write a
short prose summary of that version's activity and keep it on the closed
version. Prefer an xAI/Grok summary from the version's available numbers
and fund-version context when `XAI_API_KEY` is set; otherwise use a
deterministic prose fallback. Creating a new version is the trigger, both
from admin and from `POST /api/v1/portfolios/{id}/create_new_versions`.

A Grok bot should be able to read the summary. The read path is the
existing authenticated portfolio-version API
(`GET /api/v1/portfolio_versions/`), limited to `request.user`, with the
summary on `PortfolioVersionSerializer`.

## Done when

- Closing a portfolio version stores a summary of that version on it.
- `GET /api/v1/portfolio_versions/` returns that summary for the portfolio owner.
- Creating a version with no previous version still succeeds; the new version's summary stays empty.
- Owner rules in `AGENTS.md` still apply.

## Slices

1. Store the summary text on `PortfolioVersion`.
2. Fill it on the previous version inside `create_new_versions` (AI when keyed).
3. Return it from `PortfolioVersionSerializer`.
