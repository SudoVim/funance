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
set **template target** weights (``target_shares``), **DCA glide** moves **planning**
allocation ``shares`` toward those targets slowly, and this report covers analytics
and controls across **three layers** — template targets, planning budgets
(``shares`` / ``budget``), and live brokerage holdings — plus tax and risk
governance.

Terminology for allocation versus brokerage shares is in :doc:`../funds` (pattern
id ``shares-are-allocation-units``). Open-lot and wash-window definitions used
for tax-aware tooling match :doc:`../sale-review`.

Verified after merging ``cursor/fund-templates-report-8196`` (PR #162,
``fund-templates-report`` locked decisions) by code inspection (not a running
deploy). ``target_shares`` and ``advance_fund_template_dca`` are **proposed** in
that report, not implemented on ``master`` yet.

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

**Gaps vs professional practice.** On ``master`` there is no separate **template
target** column (``target_shares`` is proposed in :doc:`fund-templates-report`);
planning weights and brokerage weights can diverge with no **multi-layer drift**
report; no **tolerance band** model; no **tracking-error** preview before
``create_new_versions`` or shopping-list execution; no **lot-selection policy**
beyond FIFO replay; no persisted **wash-sale lockout** or **tax budget**; no
**concentration** or **risk** metrics (beta, volatility, drawdown); no structured
**investment thesis** or **decision journal** in Postgres; no unified
**pre-trade validator**; and limited **data-integrity** surfacing beyond skipped
tickers with missing prices on the shopping list.

**Recommendation.** Introduce read-mostly **analytics and policy preview** layers
first (drift versus planning, versus template targets, and holdings; concentration
warnings; turnover estimator; pre-trade validator) that consume existing models and
the template design, then add **persisted policy** (bands, caps, tax budget) and
**lot-selection simulation** in small PRs. **Do not** plan one-shot snaps of
planning ``shares`` to ``target_shares``; rebalancing **execution** stays the
shopping list toward planning budgets, while template alignment stays **DCA glide**
per Michael's decision in :doc:`fund-templates-report`. Keep brokerage order
placement out of scope; funance remains planning and reconciliation.

Assumptions (challenge here)
----------------------------

* **Three weight layers** must stay distinct in APIs and UI labels (see
  :doc:`fund-templates-report`):

  #. **Template target** — ``target_shares / FundVersion.shares`` (after templates
     ship; updated only by template target sync).
  #. **Planning budget** — planning ``shares`` / ``budget`` / ``budget_percentage``
     (what the shopping list already chases).
  #. **Brokerage actual (portfolio rollup)** — ``holding_weight``: live ticker
     ``position_value / sum(position_value)`` at **portfolio** scope (same
     dollar basis as the shopping list's ``current_value`` vs ``target_budget``).
     **Fund allocation row** weight is separate: ``FundVersionAllocation.position_percentage``
     is that row's ``position_value / FundVersion.position_value``, not the
     portfolio ticker rollup.

* **Drift tooling** reports each pairwise gap explicitly. **Breaches** for
  template policy use planning-vs-target and holdings-vs-planning; snapping
  planning to ``target_shares`` is **not** a valid remediation action in v1.
* **DCA glide** (``advance_fund_template_dca``) is the only **scheduled automated**
  mover from planning ``shares`` toward ``target_shares``, via
  ``template_shift_percentage``; it preserves
  ``sum(allocation.shares) <= version.shares`` per the template report. **Manual**
  paths still change planning ``shares``: allocation PATCH, ``apply_version_actions``,
  and ``apply_suggestions`` (confidence). Typical order:
  sync template targets → optional DCA glide → confidence / version actions →
  shopping list toward resulting budgets (:doc:`fund-templates-report`).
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
  ``portfolio_version`` → **allocations** with ``budget``, planning ``shares``,
  confidence integers, ``version_action`` / ``modify_shares``. After templates
  (proposed): same rows also carry ``target_shares``, updated only by template
  target sync; planning ``shares`` move toward targets via DCA glide
  (:doc:`fund-templates-report`).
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

* **Planning targets:** ``FundVersionAllocation.budget`` and planning ``shares``
  (``budget_percentage`` on the model).
* **Brokerage rebalance suggestion:** shopping list compares summed
  ``target_budget`` to ``current_value``; ``budget_delta``; $200 floor;
  close-out when planning ``target_budget == 0`` (:doc:`../funds`).
* **Template design (proposed)** in :doc:`fund-templates-report`: separate
  ``target_shares``; ``sync_fund_template_targets`` refreshes template targets
  without changing planning ``shares``; ``advance_fund_template_dca`` glides
  planning ``shares`` toward ``target_shares`` by ``template_shift_percentage``
  (no hard snap in v1).
* **Confidence-driven** fund ``portfolio_shares`` shifts
  (``confidence_shift_percentage``, ``funds/confidence.py``) — separate overlay,
  not per-ticker template glide.

What professionals expect
^^^^^^^^^^^^^^^^^^^^^^^^^

* **Tolerance bands** around policy weights (absolute and relative).
* **Breach detection** with **action hints** that match funance's mechanics:
  holdings gaps → shopping list; planning-vs-template gaps → DCA glide cadence,
  not a single rebalance trade.
* **Cash-flow-aware rebalancing:** direct new cash to underweights before
  taxable sells (virtual overlay on shopping-list ordering).
* **Turnover and tracking-error preview** when approving a shopping list,
  advancing DCA, or committing a portfolio version.

Proposed tooling
^^^^^^^^^^^^^^^^

**Drift report (read API).** For one ``portfolio`` (optional fund filter,
``as_of`` price date). Expose **three** weight vectors per ticker (fund rollup
and portfolio rollup documented in the implementation PR):

.. list-table::
   :header-rows: 1
   :widths: 18 32

   * - Vector
     - Source
   * - ``template_weight``
     - ``target_shares / FundVersion.shares`` when templates linked; else null
   * - ``planning_weight``
     - planning ``shares / FundVersion.shares`` (same basis as ``budget_percentage``)
   * - ``holding_weight``
     - live ``position_value / sum(position_value)`` (shopping-list scope)

For each ticker emit pairwise metrics, for example:

* **Planning vs template** — ``planning_weight - template_weight`` (glide
  progress; breach vs template **policy** bands).
* **Holdings vs planning** — drives shopping list today; ``shares_to_close_gap``
  uses existing whole-share rules.
* **Holdings vs template** — optional long-horizon tracking error vs model.

**Dollar vs allocation-unit breach basis.** Today, **execution** gaps are **dollar**
notional: shopping list compares summed ``target_budget`` to ``current_value`` per
ticker. **Policy** vectors ``template_weight`` and ``planning_weight`` use
**allocation units** (``shares / FundVersion.shares``, same basis as
``budget_percentage``). v1 drift uses weight deltas (for example
``holdings_vs_planning``); dollar ``budget_delta`` stays on the shopping
list. A later slice may add dollar fields beside weights; document which
fields drive breach badges versus the shopping list so UI does not disagree
when prices move.

Query param ``basis=planning_vs_template|holdings_vs_planning|holdings_vs_template``
selects default emphasis. **Tolerance bands in v1** are optional **query parameters**
on the drift GET (for example ``absolute_band_pct``); **persisted**
``PortfolioRebalancePolicy`` defaults ship in slice 2 below. **Never** emit a
``snap_planning_to_template`` trade row.

**Policy model (v2).** ``PortfolioRebalancePolicy`` (name TBD) on ``Portfolio``:

* ``absolute_band_pct``, ``relative_band_pct`` (``Decimal``) — applied per
  ``basis`` (template policy bands may differ from execution bands).
* Optional per-ticker overrides later.

**Cash-flow overlay (v2).** ``PortfolioCashFlowEvent`` (contribution / withdrawal,
date, amount) or query params on drift API: ``pending_contribution``,
``pending_withdrawal`` — allocate virtually to underweight names **in planning
space** before computing brokerage sells.

**Turnover / tracking-error preview.**

* **Shopping list** — turnover ≈ ``sum(|trade_notional|) / (2 * portfolio_value)``;
  post-trade ``holding_weight`` vs ``planning_weight``.
* **DCA glide step** — preview one ``advance_fund_template_dca`` pass: delta
  planning weights, zero-sum donor reductions, **no** change to brokerage until
  budgets move and a later shopping list runs.
* **Tracking error** — RMS of weight deltas vs ``template_weight`` (when set) or
  vs ``planning_weight`` when the caller chooses execution view.

Suggested backend PR slices
^^^^^^^^^^^^^^^^^^^^^^^^^^^

1. **``funds/drift.py`` + GET ``/portfolios/{id}/drift/``** — **shipped**
   (per-ticker ``template_weight``, ``planning_weight``, ``holding_weight``,
   optional ``absolute_band_pct`` breach bands via query params; pairwise
   weight deltas in v1 — dollar ``budget_delta`` remains on the shopping
   list for execution gaps).
2. **Migration + policy defaults** on ``Portfolio`` — **persisted** bands per
   ``basis`` (replaces ad-hoc query params for defaults).
3. **``preview_shopping_list_impact``** and **``preview_template_dca_step``**
   (stub until ``T5`` glide exists) — turnover and weight previews.

**funance-ui:** Show template / planning / held weights per row (per template
report); breach badges by layer; shopping-list preview unchanged; **Glide toward
template** button calls DCA API, not drift "fix all".

Assumptions
^^^^^^^^^^^

* **Template target sync** may move ``target_shares`` immediately when the source
  model changes; that is **not** an instruction to trade and does not move
  planning ``shares`` (:doc:`fund-templates-report`).
* **Professional "rebalance" in funance** means (a) glide planning toward template
  targets on a schedule, and (b) shopping-list trades toward planning budgets —
  not snapping (a) and (b) in one step.
* Bands at **portfolio** ticker rollup still apply when multiple funds allocate
  the same symbol; fund-level bands are a later option.
* When one ticker appears in multiple funds, portfolio rollup **sums budgets**
  across funds (shopping list ``_net_active_allocations``). Drift breach math
  at portfolio scope uses that summed budget unless a later API adds per-fund
  rows; fund-weighted vs summed-budget rollup is an open question below.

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
* ``tracking_error_cost`` = weight change vs **``template_weight``** when templates
  apply, else vs ``planning_weight`` (sell moves **holdings**, not planning
  ``shares`` directly).
* Rank by ``benefit - λ * tracking_error_cost``. Harvest candidates do **not**
  trigger template snap or DCA; they inform manual sells and shopping-list rows.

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
* Template **target sync** may change ``target_shares`` immediately; **tax and
  turnover control** stay in glide frequency, shopping-list threshold, and manual
  sells (:doc:`fund-templates-report` tax pairing). Tax-aware **glide** is
  longer-term, not v1.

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

* **Concentration limits:** max weight per position, per sector, per factor bucket
  (caps may apply to ``target_shares``, planning ``shares``, or live holdings —
  all three can diverge during DCA).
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
     - ``Portfolio.available_cash`` vs net buy notional (portfolio detail in
       :doc:`../api`; active ``PortfolioVersion.current_cash`` mirrors the same
       live total until ``end_cash`` is set)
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

* **Cash sufficiency** uses summed **portfolio** ``available_cash`` (holding
  accounts), not per-account cash unless extended.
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
     - Drift report API (holdings vs planning; optional query-param bands)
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

1. **Drift + concentration** (read APIs) — holdings vs planning first; add
   template layer after :doc:`fund-templates-report` **T3** ``target_shares``.
2. **Portfolio commit** (item 6) — unlocks validator ``version_committed`` rule.
3. **Trade window** (item 2) — unlocks wash guardrails in validator.
4. **Pre-trade validator** — composes threshold, wash, concentration, cash, commit.
5. **Template T5 DCA glide** — ``preview_template_dca_step`` pairs with drift.
6. **Lot simulator** — enables tax-aware sell preview and TLH v2.
7. **Risk snapshots** — after sector metadata exists.
8. **Thesis + decision log + attribution** — narrative and closed-loop learning.

Each implementation PR should update ``docs/api.rst``, the relevant area page
(``funds.rst``, ``holdings.rst``, ``portfolio.rst``), and add pattern notes when
behavior is non-obvious (pattern ids e.g. ``drift-target-weights``,
``pre-trade-validator``, ``lot-simulator-not-broker``).

Cross-repo checklist (``SudoVim/funance-ui``)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* Portfolio overview: drift and concentration widgets (new endpoints); three-layer
  weights when templates exist (:doc:`fund-templates-report` UI checklist).
* Shopping list: embedded validator + turnover preview; pass planned sale session
  Monday for wash checks (:doc:`../sale-review`). DCA glide is a separate control,
  not a shopping-list side effect.
* Sell / version-action flows: lot simulator panel when API exists.
* Closed portfolio version: attribution when report exposes TWR series.
* No UI work for data health until endpoint exists; then non-blocking banner.

Open questions (challenge here)
-------------------------------

1. **Drift default view:** emphasize holdings-vs-planning (execution) or
   planning-vs-template (policy) on the portfolio home?
2. **Bands:** per **fund**, per **portfolio**, or both — and do template policy
   bands use the same thresholds as execution bands?
3. **Cash-flow-aware rebalance:** model cash at **portfolio** only or per
   ``HoldingAccount``?
4. **Validator enforce:** default warnings-only vs block checks PUT on violation?
5. **Lot simulator:** expose on **holding account** API or portfolio rollup only?
6. **Risk benchmark:** fixed ``SPY`` vs configurable per portfolio?
7. **Thesis:** snapshot on **fund version** create only, or live-edit on active
   allocation with history table?
8. **Attribution:** primary benchmark is **buy-and-hold start weights** or
   **confidence-neutral static** weights?
9. **Duplicate tickers across funds:** portfolio drift breach on a symbol —
   **fund-weighted** average of fund-level gaps, or **summed** ``target_budget``
   vs one portfolio ``holding_weight`` (shopping-list alignment)?

Documentation maintenance
-------------------------

When a slice from this plan ships, add or update the matching pattern under
``docs/patterns/`` if the behavior is easy to misuse. Keep ``sale-review`` as the
human method for sell/harvest judgment; automated tools **surface** the same
definitions, they do not replace tax or investment advice.
