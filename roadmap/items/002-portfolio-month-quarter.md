---
schema: 1
id: 002-portfolio-month-quarter
title: PortfolioMonth and PortfolioQuarter alongside PortfolioWeek
status: in_progress
priority: 50
areas:
  - funds/portfolio
  - funds/api.py
  - funds/serializers.py
  - AGENTS.md
depends_on: []
after: []
overlaps: []
claimed_by: "bc-6faec100-85fe-40f1-a52d-f73a19c93b0d"
claimed_at: "2026-12-11"
stack:
  - pr: 106
    branch: cursor/002-claim-3b0d
    base: master
  - pr: 107
    branch: cursor/002-month-quarter-models-3b0d
    base: master
  - pr: 109
    branch: cursor/002-sync-performance-periods-3b0d
    base: master
  - pr: 110
    branch: cursor/002-admin-month-quarter-3b0d
    base: master
  - pr: 111
    branch: cursor/002-api-month-quarter-3b0d
    base: cursor/002-admin-month-quarter-3b0d
---

## Summary

Add `PortfolioMonth` and `PortfolioQuarter` that mirror `PortfolioWeek`: same performance numbers (`sale_profit`, `sale_interest`, `generation_profit`, `net_cost_basis`), portfolio FK, period start `date`, and unique `(portfolio, date)`. Pull the shared columns and shared behavior (`total_profit`, building a `Performance` / `PerformanceQuery` for the period) onto one abstract Django model; the three concrete models only differ by related name, period length, and how the period start is stepped.

Refactor the sync path the same way. Today `sync_performance_weeks` walks Mondays and `sync_performance_week` writes one week. Extract common “ensure periods from first action through today, re-sync recent ones” logic parameterized by period step, and keep thin week/month/quarter entry points (or one entry that covers all three). Admin and API `sync_performance` must enqueue sync for weeks, months, and quarters together—not weeks alone.

Period rules: week stays Monday-aligned, end exclusive at `date + 7 days`. Month uses the first of the calendar month through the first of the next month. Quarter uses the first day of the calendar quarter through the first day of the next quarter. Recent re-sync windows should be analogous to the existing two-week window for weeks (for example about two months / two quarters of recent periods).

Expose months and quarters in admin and the REST API the same way weeks are today (list/retrieve filtered to the portfolio owner; portfolio admin performance links for Monthly and Quarterly next to Weekly). Update `AGENTS.md` where it only names weekly performance.

## Done when

- An abstract base holds the shared money columns and shared period helpers; `PortfolioWeek`, `PortfolioMonth`, and `PortfolioQuarter` are concrete subclasses.
- `sync_performance` (admin change action and `POST /api/v1/portfolios/{id}/sync_performance`) syncs weeks, months, and quarters.
- Month and quarter rows use the calendar boundaries above; week behavior is unchanged.
- Admin lists and API endpoints exist for months and quarters, parallel to weeks.
- Owner rules in `AGENTS.md` still apply. No new tests.

## Slices

1. Introduce the abstract performance-period model and migrate `PortfolioWeek` onto it (fields and helpers only; sync still week-only).
2. Add `PortfolioMonth` and `PortfolioQuarter` models (and migrations).
3. Shared sync helpers; week/month/quarter sync jobs; wire admin and API `sync_performance` to all three.
4. Admin registration and portfolio performance links for months and quarters.
5. Serializers and viewsets for months and quarters; `AGENTS.md` wording.
