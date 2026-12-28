Professional portfolio tooling — planning report
=================================================

Purpose
-------

Institutional and professional portfolio managers layer **policy** (targets,
bands, risk limits, tax budgets), **analytics** (drift, risk, attribution), and
**controls** (pre-trade checks, audit trails) on top of position data. This note
maps those practices onto ``SudoVim/funance`` as documented on ``master`` (plus
:doc:`fund-templates-report` where stacked): what
the Django backend already computes, what is documented only in workflow pages
(``sale-review``, ``.notes/portfolio/``), and what would need new models,
services, or APIs. It proposes concrete tooling in six areas and breaks the
highest-value work into small backend pull requests. The React client is
``SudoVim/funance-ui``.

This document complements :doc:`dec-27-2026-ui-improvements-gap-analysis` and
defers implementation items already scoped there (trade-window API, portfolio
commit, position ledger API). It pairs with :doc:`fund-templates-report`: templates
address *how target weights are set* (benchmark replication and filters), while
this report addresses *how far live holdings drift from those targets*, tax and
risk governance, and pre-trade controls.

Terminology for allocation versus brokerage shares is in :doc:`../funds` (pattern
id ``shares-are-allocation-units``). Open-lot and wash-window definitions used
for tax-aware tooling match :doc:`../sale-review`.

Verified on branch ``cursor/fund-templates-report-8196`` (stacked on PR #162) by
code inspection against ``master``-era modules (not a running deploy).

Executive summary
-----------------

**Strengths today.** Funance already maintains split-adjusted brokerage ledgers
(``HoldingAccountAction``, ``HoldingAccountSale``, FIFO ``remaining_quantity`` via
``shore_up_buy_actions``), fund/portfolio **planning** versions with confidence
and share actions (``funds/version_actions.py``), a **shopping list** that nets
dollar budgets against holdings with a $200 default threshold
(``funds/shopping_list.py``), version-window **cost basis and revenue** figures
(``funds/portfolio/version_figures.py``), calendar performance periods with sale
and generation profit (``funds/portfolio/performance.py``), daily OHLC in
Elasticsearch (``TickerDailyStore`` via ``Ticker.daily``), and a documented
**sale-review** method including long-term lot tests and ±30-day wash windows.

**Gaps vs professional practice.** There is no stored **target weight** or
**tolerance band** model independent of implicit budgets; no **drift** or
**tracking-error** preview before ``create_new_versions`` or shopping-list
execution; no **lot-selection policy** beyond FIFO replay; no persisted **wash-sale
lockout** or **tax budget**; no **concentration** or **risk** metrics (beta,
volatility, drawdown); no structured **investment thesis** or **decision journal**
in Postgres; no unified **pre-trade validator**; and limited **data-integrity**
surfacing beyond skipped tickers with missing prices on the shopping list.

**Recommendation.** Introduce read-mostly **analytics and policy preview** layers
first (drift bands, concentration warnings, turnover estimator, pre-trade
validator) that consume existing models, then add **persisted policy** (bands,
caps, tax budget) and **lot-selection simulation** in small PRs. Keep brokerage
order placement out of scope; funance remains planning and reconciliation.

Assumptions (challenge here)
----------------------------

* **Target allocation** for drift math is the **current** active
  ``FundVersionAllocation`` row set: ``budget`` (dollars) and/or implied weight
  ``allocation.shares / FundVersion.shares``, not a separate IPS document unless
  a later slice adds one.
* **Portfolio value** for weight math uses summed ``position_value`` from
  live ``Ticker.current_price`` and ``HoldingAccountPosition.quantity``, same as
  shopping list and ``reset_portfolio_to_value``.
* **Tax tooling** uses funance's stored lots and ``sale-review`` holding-period
  rules; broker 1099-B and cost basis may differ (stated in :doc:`../sale-review`).
* **Sector** and **beta** need metadata from ``Ticker.info`` / Yahoo-backed
  ``query_info``; until ``Ticker`` caches sector, analytics may skip or mark
  ``unknown`` (see :doc:`fund-templates-report` sector metadata slice).
* **Cash flows** (contributions and withdrawals) are **manual inputs** or derived
  from holding-account cash deltas until a dedicated cash-event model exists.
* **Version commit** (``committed_at`` from the Dec 27 plan) is a prerequisite for
  treating shopping-list checks as an execution checklist; this report assumes
  that slice lands before or with pre-trade validation v1.
* **Reporting** new portfolio-level facts goes through ``funance/reporting.py``
  (pattern id ``reporting-application``), not ad-hoc serializer assemblies.

Current baseline (verified on master)
-------------------------------------

Planning and execution path
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Portfolio** ``active_version`` → **Fund** ``active_version`` tied to that
  ``portfolio_version`` → **allocations** with ``budget``, ``shares``,
  confidence integers, ``version_action`` / ``modify_shares``.
* **Apply** (``apply_version_actions``, ``apply_portfolio_share_action``) updates
  allocation units and fund ``portfolio_shares`` but does not trade
  (``docs/funds.rst``, :doc:`../sale-review`).
* **Shopping list** (``GET /api/v1/portfolios/{id}/shopping_list/``) compares
  summed ``target_budget`` to ``current_value``, emits whole-share BUY/SELL rows,
  default ``threshold`` $200, sells before buys (:doc:`../api`, ``docs/funds.rst``).
* **Checks** (``PUT .../shopping_list/checks/``) persist ``ShoppingListCheck`` per
  ``(portfolio_version, ticker, side)``.

Holdings and tax primitives
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Open lots:** ``HoldingAccountAction`` buys with ``remaining_quantity``;
  FIFO consumption in ``shore_up_buy_actions`` (:doc:`../sale-review`).
* **Realized:** ``HoldingAccountSale`` and cap-gain **generations**
  (``HoldingAccountGeneration``).
* **Cost basis as-of:** ``holdings.account.cost_basis_as_of`` replays synced
  actions; version figures reuse the same FIFO (:doc:`../funds`).
* **Wash window:** documented as ±30 **calendar** days around an assumed sale
  session date, symbol match; **not** computed in API today (:doc:`../sale-review`;
  Dec 27 gap analysis item 2).

Performance and market data
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Period rows:** ``PortfolioWeek`` / ``Month`` / ``Quarter`` with
  ``sale_profit``, ``sale_interest``, ``generation_profit``, ``net_cost_basis``
  (:doc:`../portfolio`).
* **Daily bars:** ``Ticker.daily``, split detection on refresh (``tickers.rst``);
  **candles** API for confidence UI (:doc:`../api`).
* **No** stored volatility, beta, correlation, or drawdown series in Postgres or
  ES indices today.

Workflow artifacts outside the database
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Sale decisions:** :doc:`../sale-review` and gitignored ``.notes/portfolio/``
  (:doc:`../portfolio`).
* **Version prose:** ``PortfolioVersion.version_summary`` from
  ``portfolio_version_report`` / optional LLM (:doc:`../portfolio`).

1. Rebalancing and drift tooling
--------------------------------

What exists
^^^^^^^^^^^

* Implicit targets: ``FundVersionAllocation.budget`` and allocation ``shares``.
* Rebalance **suggestion:** shopping list with ``budget_delta``, $200 floor,
  close-out rows when ``target_budget == 0``.
* **Confidence-driven** portfolio share shifts (``confidence_shift_percentage``,
  ``funds/confidence.py``) — orthogonal to weight drift.

What professionals expect
^^^^^^^^^^^^^^^^^^^^^^^^^

* **Tolerance bands** around target weights (absolute and relative, e.g. ±2% abs
  or ±20% of target weight).
* **Breach detection** before trades: which names are outside band, magnitude,
  suggested trade size to return to target **without** overshooting.
* **Cash-flow-aware rebalancing:** apply contributions to underweights and fund
  withdrawals from overweights before realizing gains.
* **Turnover and tracking-error preview** when committing a version or approving
  a shopping list.

Proposed tooling
^^^^^^^^^^^^^^^^

**Drift report (read API).** For one ``portfolio`` (optional ``as_of`` price
date):

* Compute **current weight** per ticker:
  ``position_value / sum(position_value)`` across linked holding accounts.
* Compute **target weight** per ticker:
  ``sum(allocation.budget) / portfolio_market_value`` or from allocation share
  fractions within each fund, rolled up to portfolio level (document chosen
  formula in ``docs/funds.rst`` when implemented).
* Emit ``absolute_drift``, ``relative_drift``, ``in_band``, and
  ``shares_to_target`` (whole shares, reusing shopping-list rounding rules).

**Policy model (v2).** ``PortfolioRebalancePolicy`` (name TBD) on ``Portfolio``:

* ``absolute_band_pct``, ``relative_band_pct`` (``Decimal``).
* Optional per-ticker overrides later.

**Cash-flow overlay (v2).** ``PortfolioCashFlowEvent`` (contribution / withdrawal,
date, amount) or short-lived query params on drift API:
``pending_contribution``, ``pending_withdrawal`` reallocate virtually before
computing required sells.

**Turnover / tracking-error preview.** Given proposed shopping-list items or
pending ``modify_shares`` on active allocations:

* **Turnover** ≈ ``sum(|trade_notional|) / (2 * portfolio_value)`` (document
  definition in pattern note).
* **Tracking error** proxy: RMS or sum of absolute weight deltas vs target after
  simulated trades (exact metric chosen in implementation PR).

Suggested backend PR slices
^^^^^^^^^^^^^^^^^^^^^^^^^^^

1. **``funds/drift.py`` + GET ``/portfolios/{id}/drift/``** — weights, bands as
   query params (no migration). Tests with factories. ``docs/api.rst``.
2. **Migration + policy defaults** on ``Portfolio`` — store bands; drift endpoint
   reads policy when params omitted.
3. **``preview_shopping_list_impact``** — extend shopping list response or sibling
   route returning turnover and post-trade weights (no new trades).

**funance-ui:** Drift dashboard on portfolio home; band breach badges on fund
allocation table; preview panel on shopping list before checking rows.

Assumptions
^^^^^^^^^^^

* Target weights for v1 come from **live budgets**; after templates ship, drift
  math should accept **template-derived target weights** as an alternate source
  (see :doc:`fund-templates-report`).
* Bands apply at **portfolio** ticker rollup, even when multiple funds allocate
  the same symbol.

2. Tax-aware execution and lot-level tooling
--------------------------------------------

What exists
^^^^^^^^^^^

* FIFO open lots and ``HoldingAccountSale`` realized rows.
* :doc:`../sale-review` definitions for long-term vs short-term and wash window.
* Shopping list does **not** choose lots; it suggests aggregate share counts.

What professionals expect
^^^^^^^^^^^^^^^^^^^^^^^^^

* **Lot selection policies:** FIFO (current), HIFO, LIFO, **Specific ID**, with
  ST/LT gain breakdown on a proposed sale.
* **Wash-sale guardrails:** block or warn when a buy falls in the lockout window;
  optional **substitute ticker** note (manual).
* **Tax-loss harvesting scanner:** rank sell candidates by estimated tax benefit
  vs estimated tracking error / band violation.
* **Annual realized gain/loss and tax budget** tracker.

Proposed tooling
^^^^^^^^^^^^^^^^

**Lot simulator (read service).** ``holdings/lot_selection.py``:

* Input: ``position``, ``quantity_to_sell``, ``sale_date``, ``method``
  (``fifo`` | ``hifo`` | ``specific`` + lot ids).
* Output: list of consumed lots, ``st_gain``, ``lt_gain``, ``st_loss``,
  ``lt_loss`` using :doc:`../sale-review` anniversary rule.
* **No** mutation until brokerage sync records actual sales.

**Wash calendar.** Build on Dec 27 **trade window** API:

* Return **lockout_until** date per symbol (last buy + 30 days, forward buys in
  ±30 around planned sale).
* Optional ``GET .../wash_calendar/`` for portfolio — matrix of symbols × blocked
  dates (expensive; v2).

**TLH scanner (read API).** For each allocation with negative unrealized lot
P&L (from open lots × ``current_price``):

* ``estimated_tax_benefit`` = loss × assumed rate (query param, not tax advice).
* ``tracking_error_cost`` = weight change if sold to target.
* Rank by ``benefit - λ * tracking_error_cost``.

**Tax budget tracker.** ``PortfolioTaxBudget`` model: ``tax_year``,
``realized_st_gain``, ``realized_lt_gain``, caps; updated from
``HoldingAccountSale`` and cap-gain generations on sync or via nightly job.

Suggested backend PR slices
^^^^^^^^^^^^^^^^^^^^^^^^^^^

1. **Lot simulator + unit tests** — parity with FIFO ``shore_up_buy_actions`` for
   default method.
2. **Trade window API** (from gap analysis item 2) — prerequisite for wash
   guardrails.
3. **TLH scan endpoint** — read-only, ``docs/sale-review.rst`` cross-link.
4. **Tax budget model + admin** — manual cap entry; roll up realized from sales.

**funance-ui:** Sell flow shows lot breakdown picker (Specific ID); TLH table;
tax budget widget on portfolio settings.

Assumptions
^^^^^^^^^^^

* Tax rates are **user-supplied parameters**, not computed advice.
* Simulator lots match **synced** actions, not broker-specific adjustments.

3. Risk, concentration, and portfolio analytics
-----------------------------------------------

What exists
^^^^^^^^^^^

* Per-ticker **value** and version **cost basis** figures.
* **Confidence** weighting and ``break_note`` range statistics on candles API
  (setup counts, not portfolio risk).
* Performance period **profits**, not volatility or drawdown.

What professionals expect
^^^^^^^^^^^^^^^^^^^^^^^^^

* **Concentration limits:** max weight per position, per sector, per factor bucket.
* **Risk analytics:** volatility, beta vs benchmark, correlation matrix, max
  drawdown over window.
* **Pre-commit preview:** impact of active version actions on concentration and
  simple risk metrics.

Proposed tooling
^^^^^^^^^^^^^^^^

**Concentration report.** ``GET /portfolios/{id}/concentration/``:

* Largest positions by weight; flags vs configurable caps (default warn-only).
* Sector rollup when ``Ticker`` gains ``sector`` (or joins ``TickerInfo`` cache).

**Risk analytics job (ES-backed).** ``funds/risk_analytics.py``:

* Load daily returns from ``TickerDailyStore`` for portfolio weights (fixed or
  rolling weights).
* Compute **annualized vol**, **beta** vs ``SPY`` (or query param benchmark),
  **pairwise correlation** for top N holdings, **max drawdown** on portfolio
  total return series.
* Cache snapshot on ``PortfolioRiskSnapshot`` (date, json metrics) to avoid
  recomputing on every HTTP request.

**What-if preview.** On ``POST /portfolios/{id}/version_preview/`` with body
mirroring pending allocation actions + shopping list:

* Return post-trade weights, concentration flags, delta vol/beta vs current.

Suggested backend PR slices
^^^^^^^^^^^^^^^^^^^^^^^^^^^

1. **Concentration endpoint** — no ES; weights from live holdings.
2. **``Ticker.sector`` migration** + ``query_info`` backfill (coordinate with
   :doc:`fund-templates-report` sector slice).
3. **Vol/beta/drawdown** for single portfolio + benchmark symbol.
4. **Version what-if preview** — composes drift + concentration + optional risk.

**funance-ui:** Risk tab on portfolio; concentration chips on allocation grid;
what-if drawer before ``create_new_versions``.

Assumptions
^^^^^^^^^^^

* Historical portfolio returns use **current weights** (static) for v1; dynamic
  weighted backtest is longer-term.
* Benchmark symbol must have daily bars in ES.

4. Investment thesis, decision journal, and performance attribution
---------------------------------------------------------------------

What exists
^^^^^^^^^^^

* **Confidence** integers per allocation with history API filters.
* **Version summary** prose via ``portfolio_version_report``.
* Gitignored **``.notes/portfolio/``** markdown for narrative.

What professionals expect
^^^^^^^^^^^^^^^^^^^^^^^^^

* **Per-position thesis:** thesis text, valuation range, target price band,
  review dates, catalysts.
* **Decision log:** who changed confidence, version actions, or allocations and why.
* **Attribution:** TWR/MWR, allocation vs selection vs interaction vs confidence
  timing; comparison to static benchmark or buy-and-hold baseline.

Proposed tooling
^^^^^^^^^^^^^^^^

**Thesis model.** ``FundVersionAllocationThesis`` (or per ``Ticker`` under fund):

* ``thesis``, ``bear_case``, ``bull_case``, ``review_on`` (date),
  ``catalysts`` (json), ``target_price_low/high`` (``Decimal``, optional).
* Tied to **allocation row** so historical versions keep frozen thesis snapshots
  if copied on ``create_new_versions`` (explicit copy rule in migration PR).

**Decision journal.** Append-only ``PortfolioDecisionLog``:

* ``decided_at``, ``actor`` (``Account``), ``entity_type``, ``entity_id``,
  ``field``, ``old_value``, ``new_value``, ``reason`` (text, optional).
* Populated via serializer ``save()`` hooks on confidence and version_action
  writes (v1); admin edits logged later.

**Attribution extension.** Extend ``portfolio_version_report`` or sibling
``portfolio_attribution_report`` application in ``funance/reporting.py``:

* **TWR** from performance periods + cash flows (when modeled).
* **MWR/IRR** optional slice when cash flows exist.
* **Selection vs allocation:** compare fund weights × fund returns vs portfolio;
  **confidence** overlay as descriptive tag, not automatic alpha claim.

Suggested backend PR slices
^^^^^^^^^^^^^^^^^^^^^^^^^^^

1. **Thesis CRUD API** on active allocations only; copy on new fund version.
2. **Decision log** on confidence PATCH only (smallest surface).
3. **Attribution report function** + tests with fixed fixture periods.
4. **TWR in API** — expose computed series on ``portfolio_versions``.

**funance-ui:** Thesis side panel on ticker row; journal timeline; attribution
chart on closed versions.

Assumptions
^^^^^^^^^^^

* Thesis and journal are **owner-visible**, not multi-user compliance audit (single
  ``Account`` owner today).
* Attribution v1 uses **existing** performance period rows, not reconstructed
  sub-daily NAV.

5. Pre-trade compliance and data-integrity checks
-------------------------------------------------

What exists
^^^^^^^^^^^

* Shopping list skips **missing price** tickers; **threshold** $200; version
  scoping via active ``portfolio_version`` on checks PUT.
* No single **validator** aggregating rules.

What professionals expect
^^^^^^^^^^^^^^^^^^^^^^^^^

* **Shopping-list validator** before execution: concentration, wash window,
  minimum trade, **cash sufficiency** (sells + buys net), **version lock** /
  commit status, optional **restricted list**.
* **Data hygiene:** stale ``current_price``, missing daily bars, split mismatch,
  rename map gaps, dividend vs generation reconciliation.

Proposed tooling
^^^^^^^^^^^^^^^^

**``funds/pre_trade.py`` validator.** Input: portfolio id, optional shopping list
payload (default: compute fresh). Output structured ``violations`` and
``warnings``:

.. list-table::
   :header-rows: 1
   :widths: 22 38

   * - Rule
     - Source
   * - ``min_trade_notional``
     - ``shopping_list`` threshold (default $200)
   * - ``wash_window``
     - Trade window API / sale-review ±30 days
   * - ``concentration_cap``
     - Drift/concentration policy
   * - ``cash_sufficient``
     - ``Portfolio.current_cash`` vs net buy notional (see :doc:`../api`)
   * - ``version_committed``
     - ``PortfolioVersion.committed_at`` (gap analysis item 6)
   * - ``planning_locked``
     - Reject if active version ended or missing

**Data integrity report.** ``GET /portfolios/{id}/data_health/``:

* Tickers on allocations with ``current_price`` null or stale vs last ``query_daily``.
* Positions with null ``ticker`` FK but quantity > 0.
* Symbols in ``HoldingAccountSymbolRename`` without live position.
* Large drift between summed **generations** dividends and broker statement
  totals (manual threshold; v2).

**Admin/RQ:** ``check_data_health`` enqueue from ``update_tickers`` completion.

Suggested backend PR slices
^^^^^^^^^^^^^^^^^^^^^^^^^^^

1. **Validator** returning warnings only (HTTP 200 + ``warnings`` array).
2. **Enforce mode** — query param ``enforce=true`` → 422 on violations (UI opt-in).
3. **Data health endpoint** — read-only.
4. **Wire validator** into shopping list GET as optional ``?validate=1`` embed.

**funance-ui:** Block "mark all checked" when enforce fails; data health banner on
portfolio.

Assumptions
^^^^^^^^^^^

* **Cash sufficiency** uses **portfolio** ``current_cash``, not per-account cash
  unless extended.
* Validator **does not place orders**; it gates human checklist completion.

6. Prioritized roadmap and PR slices
------------------------------------

Priority matrix
^^^^^^^^^^^^^^^

.. list-table::
   :header-rows: 1
   :widths: 10 30 12 12

   * - Tier
     - Capability
     - Impact
     - Effort
   * - Quick wins
     - Drift report API (query-param bands)
     - High
     - Low
   * - Quick wins
     - Concentration report
     - High
     - Low
   * - Quick wins
     - Pre-trade validator (warnings-only)
     - High
     - Medium
   * - Quick wins
     - Shopping list turnover preview
     - Medium
     - Low
   * - Near-term
     - Trade window / wash calendar (gap analysis #2)
     - High
     - Medium
   * - Near-term
     - Lot simulator (FIFO/HIFO/ST-LT breakdown)
     - High
     - Medium
   * - Near-term
     - Portfolio commit lock (gap analysis #6)
     - High
     - Medium
   * - Near-term
     - Persisted rebalance bands policy
     - Medium
     - Low
   * - Near-term
     - Data health endpoint
     - Medium
     - Medium
   * - Near-term
     - Decision log on confidence writes
     - Medium
     - Medium
   * - Longer-term
     - ES-backed vol/beta/drawdown snapshots
     - Medium
     - High
   * - Longer-term
     - TLH scanner with tracking-error tradeoff
     - Medium
     - High
   * - Longer-term
     - Tax budget model + rollups
     - Medium
     - Medium
   * - Longer-term
     - TWR/MWR attribution in ``reporting.py``
     - High
     - High
   * - Longer-term
     - Cash-flow-aware rebalance optimizer
     - Medium
     - High
   * - Longer-term
     - Thesis model + review reminders (notifications)
     - Medium
     - Medium

Recommended sequencing
^^^^^^^^^^^^^^^^^^^^^^

Work should **interleave** with :doc:`dec-27-2026-ui-improvements-gap-analysis`
and :doc:`fund-templates-report` implementation slices where dependencies overlap:

1. **Drift + concentration** (read APIs) — unblocks professional UI without
   migrations.
2. **Portfolio commit** (item 6) — unlocks validator ``version_committed`` rule.
3. **Trade window** (item 2) — unlocks wash guardrails in validator.
4. **Pre-trade validator** — composes threshold, wash, concentration, cash, commit.
5. **Lot simulator** — enables tax-aware sell preview and TLH v2.
6. **Risk snapshots** — after sector metadata exists.
7. **Thesis + decision log + attribution** — narrative and closed-loop learning.

Each implementation PR should update ``docs/api.rst``, the relevant area page
(``funds.rst``, ``holdings.rst``, ``portfolio.rst``), and add pattern notes when
behavior is non-obvious (pattern ids e.g. ``drift-target-weights``,
``pre-trade-validator``, ``lot-simulator-not-broker``).

Cross-repo checklist (``SudoVim/funance-ui``)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* Portfolio overview: drift and concentration widgets (new endpoints).
* Shopping list: embedded validator + turnover preview; pass planned sale session
  Monday for wash checks (:doc:`../sale-review`).
* Sell / version-action flows: lot simulator panel when API exists.
* Closed portfolio version: attribution when report exposes TWR series.
* No UI work for data health until endpoint exists; then non-blocking banner.

Open questions (challenge here)
-------------------------------

1. **Target weight:** roll up from **budget dollars** only, or blend allocation
   ``shares`` and live ``position_shares`` when budgets are stale?
2. **Bands:** per **fund**, per **portfolio**, or both?
3. **Cash-flow-aware rebalance:** model cash at **portfolio** only or per
   ``HoldingAccount``?
4. **Validator enforce:** default warnings-only vs block checks PUT on violation?
5. **Lot simulator:** expose on **holding account** API or portfolio rollup only?
6. **Risk benchmark:** fixed ``SPY`` vs configurable per portfolio?
7. **Thesis:** snapshot on **fund version** create only, or live-edit on active
   allocation with history table?
8. **Attribution:** primary benchmark is **buy-and-hold start weights** or
   **confidence-neutral static** weights?

Documentation maintenance
-------------------------

When a slice from this plan ships, add or update the matching pattern under
``docs/patterns/`` if the behavior is easy to misuse. Keep ``sale-review`` as the
human method for sell/harvest judgment; automated tools **surface** the same
definitions, they do not replace tax or investment advice.