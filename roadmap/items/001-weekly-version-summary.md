---
schema: 1
id: 001-weekly-version-summary
title: Weekly summary when a portfolio version is created
status: proposed
priority: 50
areas:
  - funds/portfolio
  - funds/api.py
  - funds/serializers.py
depends_on: []
after: []
overlaps: []
claimed_by: ""
claimed_at: ""
stack: []
---

## Summary

When `create_new_versions` creates a `PortfolioVersion`, write a short prose summary of the previous week's activity and keep it on that version. The week is the `PortfolioWeek` already stored for the portfolio (profit, generation profit, and net cost basis). Creating the version is the trigger, both from admin and from `POST /api/v1/portfolios/{id}/create_new_versions`.

A Grok bot should be able to read the summary. This repo has no Grok client. The read path is the existing authenticated portfolio-version API (`GET /api/v1/portfolio_versions/`), limited to `request.user`, with the summary on `PortfolioVersionSerializer`. A bot that calls that API as the owner can read it.

This item stays `proposed` until the owner sets `status: ready`.

## Done when

- Creating a portfolio version stores a summary of the previous `PortfolioWeek` on the new version.
- `GET /api/v1/portfolio_versions/` returns that summary for the portfolio owner.
- A version created when the portfolio has no previous week still succeeds, and the summary says there was no week to describe.
- Owner rules in `AGENTS.md` still apply. Weekly numbers stay the ones `PortfolioWeek` already stores.

## Slices

1. Store the summary text on `PortfolioVersion`.
2. Fill it from the previous `PortfolioWeek` inside `create_new_versions`.
3. Return it from `PortfolioVersionSerializer`.
