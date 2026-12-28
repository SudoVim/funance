Fund templates — design report
=================================

Purpose
-------

This note proposes **fund templates**: a way to define a derived ``Fund`` whose
target ticker **weights** follow another fund's holdings (an internal
``funance`` fund or an external ETF/benchmark snapshot), optionally after
subset filters and weight renormalization. It also documents how professional
and institutional managers decide when to buy and sell individual positions,
and how those practices map onto ``funance`` today.

Verified on branch ``master`` by code inspection (not a running deploy).
Submodule checkouts for ``funance_data`` were empty in the authoring
environment; claims about ``TickerInfo`` fields assume the published
``SudoVim/funance-data`` package and Yahoo-backed ``query_info`` jobs.

Read :doc:`../funds`, :doc:`../api`, :doc:`../tickers`, and
:doc:`../sale-review` alongside this page. Terminology for allocation
**shares** is pattern id ``shares-are-allocation-units`` (see
:doc:`../funds`).

Locked-in design decisions (2026-12-28)
---------------------------------------

Michael reviewed the planning PR and chose the following. They are **product
assertions**, not options.

**Separate target shares from allocation shares**

* Template math produces **template target** allocation units per ticker,
  stored apart from the **planning** allocation ``shares`` on
  ``FundVersionAllocation`` that already drive ``budget_percentage``, budgets,
  and the shopping list (``funds/shopping_list.py``).
* Proposed column: ``FundVersionAllocation.target_shares`` (integer, same pool
  as ``shares``). Template **sync** updates ``target_shares`` only. It does
  **not** overwrite ``shares`` in one step.
* The UI and API expose both values so the owner sees **where the template
  points** versus **what the fund is budgeting toward today**.

**Dollar-cost-average glide toward targets (no hard snap)**

* Weight changes follow Michael's existing **DCA** habit: shift **slowly** from
  current ``shares`` toward ``target_shares`` over multiple planning cycles,
  not an immediate jump to the template on sync.
* A dedicated **glide** step (admin action, API ``POST``, or scheduled job —
  separate from target refresh) moves ``shares`` partway toward
  ``target_shares``. Default behavior is a **fractional step** per run (for
  example ``template_shift_percentage`` on ``FundTemplate`` or
  ``FundVersion``, analogous to ``confidence_shift_percentage``), not
  ``shares := target_shares``.
* Full catch-up to ``target_shares`` in one action is **out of scope** for v1
  unless Michael later asks for an explicit override.

Assumptions (challenge here)
----------------------------

* A template updates **target** weights on the derived fund's **active**
  ``FundVersion`` only. Glide updates **allocation** ``shares``. Neither places
  brokerage orders.
* **Weight** means the fraction of ``FundVersion.shares`` assigned to a ticker
  via ``target_shares`` (template) or ``shares`` (planning budget) unless
  stated otherwise.
* Template **target** sync is idempotent and safe to rerun; it does not rewrite
  closed fund versions. Glide steps only touch ``shares`` on the active version.
* External benchmark holdings are **point-in-time snapshots** ingested into
  Postgres or Elasticsearch, not live positions in a holding account.
* Sector labels for filtering come from **market-data metadata** (see
  :doc:`../tickers`), cached on ``Ticker`` or read from ``TickerInfo``, not
  from Fidelity parses.
* Confidence integers and allocation ``version_action`` / ``modify_shares``
  remain the owner's overlay; template targets and DCA glide do not replace
  confidence-driven ``apply_suggestions``.

Executive summary
-----------------

**Today.** A ``Fund`` points at one ``active_version``. Each
``FundVersion`` holds ``FundVersionAllocation`` rows (one per ticker) with
integer **allocation** ``shares``, confidence integers, and optional
``version_action`` / ``modify_shares`` for planned brokerage share changes.
Live brokerage size is ``HoldingAccountPosition.quantity`` on linked holding
accounts. ``allocate_from_positions`` (``funds/funds.py`` ``allocate_from_position``)
already sets allocation ``shares`` proportional to **current market value** of
held positions for tickers already on the version — but only for symbols that
already have allocation rows, and only from **this portfolio's** parsed
holdings.

**Missing for templates.** There is no model for a **source** fund or external
holdings file, no **target_shares** (or equivalent) separate from allocation
``shares``, no sector field on ``Ticker``, no API to ingest third-party fund
holdings, and no jobs to refresh template targets or **glide** planning shares
toward those targets.

**Recommendation.** Add a ``FundTemplate`` owned by ``Account``, pointing at a
**source specification** (internal ``Fund`` **or** external
``FundHoldingsSnapshot``), plus **filter rules** and **renormalization mode**.
Two services:

* ``sync_fund_template_targets(derived_version)`` — recompute filtered weights
  and write **``target_shares``** on the active version (create/update allocation
  rows for the template universe).
* ``advance_fund_template_dca(derived_version)`` — move **``shares``** toward
  ``target_shares`` by the configured DCA fraction, without snapping.

Target refresh is explicit (admin, API, or optional RQ). Glide is a separate,
deliberate step (or schedule) so budgets and the shopping list shift gradually.

Current codebase baseline
-------------------------

Funds, versions, and allocations
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Models** (``funds/models.py``):

  * ``Fund`` — ``portfolio``, ``active_version``, ``name``, ``owner``.
  * ``FundVersion`` — ``parent`` chain, ``portfolio_version``, ``active``,
    ``shares`` (allocation pool, default 1000), ``portfolio_shares`` (weight in
    the portfolio pool), ``confidence_shift_percentage``, fund-level
    ``version_action`` / ``modify_shares``.
  * ``FundVersionAllocation`` — ``ticker`` FK, allocation ``shares`` (planning;
    no separate template target column today), confidence fields,
    ``version_action`` / ``modify_shares``, ``start_value`` / ``end_value``.

* **Computed weights (live brokerage)**:

  * ``FundVersionAllocation.position_percentage`` =
    ``position_value / version.position_value`` where ``position_value`` sums
    ``HoldingAccountPosition.value`` for that ticker across the fund's
    portfolio holding accounts (``funds/models.py``).
  * ``FundVersionAllocation.budget_percentage`` =
    ``allocation.shares / version.shares`` (target from allocation units).
  * ``allocate_from_position`` sets ``allocation.shares`` from held **market
    values** for tickers already allocated on that version; it does not add new
    tickers or read external weights (``funds/funds.py``).

* **Version lifecycle** — ``create_new_version`` copies allocations and
  confidence onto a new ``FundVersion`` with ``active=False`` until
  ``activate``; ``create_new_versions`` on the portfolio snapshots every fund
  that has an active version (``funds/funds.py``, ``funds/portfolio/portfolio.py``).
  Historical versions keep their allocation rows; template sync must **not**
  mutate inactive versions.

HTTP API and serializers
^^^^^^^^^^^^^^^^^^^^^^^^

* **Funds** — ``GET/POST/PATCH /api/v1/funds/`` via ``FundSerializer`` (exposes
  portfolio-weight and budget fields from ``active_version``; see
  :doc:`dec-27-2026-ui-improvements-gap-analysis` for ``shares`` on list).
* **Fund versions** — ``GET/PATCH /api/v1/fund_versions/``; detail ``POST``
  ``allocate_from_positions``, ``reset_portfolio_to_value``, apply/preview
  version actions (``funds/api.py``, ``docs/api.rst``).
* **Allocations** — ``GET/PATCH/DELETE /api/v1/fund_version_allocations/``;
  history filter ``?fund=&ticker=``.
* **Portfolio** — ``GET .../shopping_list/`` (optional ``threshold``, default
  ``200``), ``PUT .../shopping_list/checks/`` (``funds/shopping_list.py``).

Confidence, budget, and shopping list
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Confidence** — Per-allocation integers roll up through ``funds/confidence.py``
  to ``suggested_portfolio_change`` on the fund version and
  ``unmodified_suggested_shares`` on allocations. ``apply_suggestions`` writes
  suggested allocation ``shares`` (``funds/funds.py``).
* **Budget** — ``FundVersion.budget`` = portfolio-percent × portfolio version
  ``start_budget``; allocation ``budget`` = fund budget × ``budget_percentage``.
* **Shopping list** — Nets allocation budgets across active fund versions tied
  to the portfolio's **active** ``PortfolioVersion``, compares to held
  quantities, emits whole-share BUY/SELL rows when ``|budget_delta|`` ≥
  ``threshold`` (default ``200`` USD). Skips tickers with no price.

Tickers and classification metadata
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Postgres** — ``Ticker`` has ``symbol`` (PK, max 10) and ``current_price``
  only (``tickers/models.py``). No sector, industry, or asset-class column.
* **Elasticsearch** — ``Ticker.info`` / ``Ticker.latest_info`` use
  ``TickerInfoStore`` (``funance_data``). ``tickers/tickers.py`` ``query_info``
  job stores info documents. Sector/industry fields are **not** referenced in
  this Django repo today; they are assumed available on ``TickerInfo`` from the
  upstream ``funance-data`` package (Yahoo Finance ``info`` payload).
* **Prices** — Daily OHLC in ES; split detection via ``refresh_daily_bars``
  (``docs/tickers.rst``).

Holdings and external ingestion
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* Positions enter only through **Fidelity** statement/activity parses on
  ``HoldingAccountDocument`` (``holdings/fidelity.py``, ``holdings/account.py``).
* There is **no** model for ETF constituent files, 13F filings, or issuer PDF
  holdings.

**Exists vs missing (summary).**

.. list-table::
   :header-rows: 1
   :widths: 20 12 28

   * - Capability
     - Status
     - Where / gap
   * - Internal fund weights from brokerage
     - Partial
     - ``allocate_from_positions``; existing allocations only
   * - Internal fund weights from allocation targets
     - Exists
     - ``shares`` / ``version.shares`` on active version
   * - External fund/ETF holdings
     - Missing
     - No ingest or snapshot model
   * - Sector / GICS filter
     - Missing in Django
     - Assume ``TickerInfo`` or new ``Ticker`` fields
   * - Template target vs planning shares
     - Missing
     - Proposed ``target_shares`` + DCA glide
   * - Template link derived → source
     - Missing
     - Proposed ``FundTemplate``
   * - Target refresh + DCA glide jobs
     - Missing
     - Proposed RQ jobs + API

Fund templates: tracking another fund's weights
-----------------------------------------------

Problem statement
^^^^^^^^^^^^^^^^^

Michael wants a **derived fund** whose target ticker mix tracks:

1. Another **internal** ``funance`` fund's current target or held weights, or
2. An **external** fund (ETF, mutual fund, index) published holdings.

Subset rules (sector, threshold, manual lists) produce a **theme sleeve** inside
the fund (for example "technology names from QQQ above 2% weight, renormalized
to 100%").

Source abstraction (recommended design)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Introduce a small **source protocol** implemented by two concrete types:

**InternalFundSource**

* ``fund_id`` → read ``source_fund.active_version`` allocations.
* **Weight basis** (assumption: configurable per template, default ``allocation``):

  * ``allocation`` — ``w_i = allocation.shares / sum(shares)`` on the source
    active version (matches planning UI).
  * ``brokerage`` — ``w_i = position_value_i / sum(position_value)`` on the
    source fund's portfolio (matches ``allocate_from_position`` math).

**ExternalHoldingsSource**

* ``snapshot_id`` → rows ``(symbol, weight_percent)`` as of ``as_of_date``.
* Ingest path stores immutable snapshots; the template points at **latest** or
  a pinned snapshot id.
* Symbols not in ``Ticker`` require a ``get_or_create`` on sync or a preflight
  import step.

Both implement ``def weights(self) -> dict[str, Decimal]`` returning symbol →
raw weight in ``[0, 1]`` summing to **≤ 1** (cash/residual allowed before
renormalization).

``FundTemplate`` (proposed fields)

* ``owner``, ``name``, ``derived_fund`` (OneToOne or FK),
  ``source_type`` + ``source_id`` (generic FK or two nullable FKs),
  ``weight_basis``, ``renormalize_mode``, JSON ``filter_rules``,
  ``template_shift_percentage`` (DCA fraction per glide step, default TBD),
  ``last_targets_synced_at``, ``auto_sync_targets`` boolean.

Assumption: one template per derived fund in v1; multiple templates per owner
are allowed for different derived funds.

Weight calculation and renormalization
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

**Pipeline** (see next section for filter order):

1. Load raw weights ``w_i`` from source.
2. Apply filters → subset ``S``.
3. Renormalize:

   * **``proportional_100``** (default) — ``w'_i = w_i / sum_{j in S} w_j``.
   * **``cash_sleeve``** — keep ``sum_{j in S} w_j`` as implicit cash; scale only
     if a ``target_invested_percent`` is set (optional v2).

4. Map to **template target** units — ``target_shares_i = int(w'_i * derived_version.shares)``,
   then **largest-remainder** or **assign leftover** to the top-weight name so
   ``sum(target_shares) == derived_version.shares`` among rows in the template
   universe (``allocate_from_position`` uses naive ``int()`` truncation today;
   templates should document and test rounding). **Do not** set planning
   ``shares`` here; glide handles that separately.

**Worked example (proportional)**

Source fund active version (allocation basis), three tickers:

.. list-table::
   :header-rows: 1

   * - Ticker
     - Source ``shares``
     - Raw ``w``
   * - AAPL
     - 400
     - 0.40
   * - MSFT
     - 350
     - 0.35
   * - NVDA
     - 250
     - 0.25

Filter: ``min_weight >= 0.30`` → keeps AAPL and MSFT only.

.. list-table::
   :header-rows: 1

   * - Ticker
     - Filtered ``w``
     - Renormalized ``w'``
   * - AAPL
     - 0.40
     - 0.40 / 0.75 ≈ 0.5333
   * - MSFT
     - 0.35
     - 0.35 / 0.75 ≈ 0.4667

Derived ``FundVersion.shares`` = 1000 → **target_shares**: AAPL ≈ 533, MSFT ≈ 467
(adjust +1 on AAPL if integer sum is 999). Planning ``shares`` stay at their
prior values until a glide step runs.

**DCA glide (same example):** suppose AAPL ``shares=400``, MSFT ``shares=350``,
and ``template_shift_percentage=20``. One glide step moves 20% of the gap:
AAPL ``shares`` → ``400 + int(0.2 * (533 - 400))`` = 426; MSFT → 373. Repeat
on later cycles until ``shares`` approach ``target_shares``; shopping list
budgets move with ``shares``, not with a one-shot target sync.

If **cash sleeve** mode with ``target_invested_percent = 0.75``, only 750
**target** units are split between AAPL and MSFT; remaining pool units are not
assigned ``target_shares`` until invested (planning ``shares`` glide separately).

Sync, glide, and refresh lifecycle
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Two operations; do not conflate them.

**1. Sync template targets** (refresh the model)

* Manual: admin on ``FundTemplate``, ``POST /api/v1/fund_templates/{id}/sync_targets/``,
  or fund version ``POST .../sync_template_targets/``.
* Optional RQ job when ``auto_sync_targets`` is true (e.g. after external
  snapshot import).

**Writes:** ``target_shares`` on ``derived_fund.active_version`` allocations
(create rows for new template tickers; clear or zero ``target_shares`` for names
that left the subset — see assumptions). Does **not** change planning ``shares``,
``weekly_confidence``, ``version_action``, or closed versions.

**2. Advance template DCA** (glide planning budgets)

* Manual: admin **Glide toward template**, ``POST .../advance_template_dca/``,
  or optional scheduled job (e.g. weekly).
* **Writes:** planning ``shares`` only, each tick moving toward ``target_shares``:

  ``delta_i = target_shares_i - shares_i``

  ``shares_i := shares_i + sign(delta_i) * min(|delta_i|, max(1, int(|delta_i| * shift / 100)))``

  (Exact formula and rounding are implementation detail; v1 must **not** assign
  ``shares_i := target_shares_i`` by default.)

**Interaction with portfolio versioning**

* ``create_new_version`` copies both ``shares`` and ``target_shares`` onto the
  new fund version (same as confidence and actions today). Run **target sync**
  before rollover if the next window should start from an updated model; glide
  can continue in the new version without snapping.
* Target sync during an open planning window is allowed; it changes the **goal
  line** only. Glide steps change budgets; shopping list reads **planning**
  ``shares`` via ``budget_percentage`` on next GET.

**Confidence and shopping list**

* Confidence and ``apply_suggestions`` still adjust planning ``shares`` by
  conviction rules; they do not read ``target_shares``. Product rule: DCA glide
  and confidence are separate knobs — document order of operations in UI (typical:
  sync targets → glide when desired → edit confidence / version actions).
* Shopping list compares brokerage holdings to budgets from **planning** ``shares``,
  so **template target moves do not spike trades** until glide (or manual
  allocation edits) shift ``shares``. The ``200`` default threshold further
  suppresses small deltas (see professional section).

Subset selection rules
------------------------

Filter rule types
^^^^^^^^^^^^^^^^^

**Manual include / exclude**

* ``include_symbols``: whitelist; if non-empty, only these symbols survive
  earlier structural filters (applied late; see pipeline).
* ``exclude_symbols``: blacklist applied after sector/threshold.

**Sector-based**

* ``sectors``: list of sector strings (e.g. ``Technology``, ``Healthcare``).
* **Data source (assumption):** add ``Ticker.sector`` (nullable, synced from
  ``Ticker.latest_info`` on ``query_info``) **or** join ES at filter time.
  Postgres column is preferred for deterministic tests and admin filters.
* Unclassified tickers: **exclude** by default; flag in sync report.

**Percentage threshold**

* ``min_weight``: drop symbols with raw ``w_i < min_weight`` (e.g. 0.02).
* ``max_positions`` (top-N): keep the N largest weights before renormalize.
* ``min_cumulative_weight``: keep smallest set whose cumulative weight ≥
  threshold (e.g. 0.80).

**Combinations**

* Store rules in ordered JSON; invalid combinations rejected at template save
  time (e.g. top-N and min_weight both set → validation error unless
  ``precedence`` documents order).

Filter pipeline order and precedence
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Recommended **fixed order** (document in code and admin help):

1. **Resolve source universe** — all symbols with ``w_i > 0`` from internal or
   external source.
2. **Sector filter** — if ``sectors`` set, keep symbols whose sector ∈ list.
3. **Percentage / rank filters** — apply ``min_weight``, then ``top max_positions``,
   then ``min_cumulative_weight`` if configured (assumption: threshold before
   top-N trims tails; challenge if product wants top-N first).
4. **Manual exclude** — remove ``exclude_symbols``.
5. **Manual include override** — if ``include_symbols`` non-empty, intersect;
   union is **not** used (whitelist replaces set).
6. **Renormalize** per ``renormalize_mode``.
7. **Map to ``target_shares``** on derived active version (not planning ``shares``).

Edge cases
^^^^^^^^^^

* **Empty result set** — abort sync with error; do not delete all allocations
  silently (assumption).
* **Single-position concentration** — after renormalize one name may be 100%;
  optional ``max_single_weight`` cap in v2.
* **Ticker rename** — external snapshots may use old symbol; resolve via
  ``HoldingAccountSymbolRename`` only for **brokerage** positions, not for
  template sources. Assumption: external ingest normalizes to current
  ``Ticker.symbol``; internal source uses allocation FK symbols.
* **Source fund deleted** — target sync fails with clear error; derived fund
  keeps last ``target_shares`` and planning ``shares`` until edited.
* **Missing price** — target sync still writes ``target_shares``; shopping list
  skips trades until ``current_price`` exists (current behavior).
* **Large target jump** — source rebalance may move ``target_shares`` sharply;
  planning ``shares`` follow only via repeated glide steps (by design).
* **Symbol not in Postgres** — ``ExternalHoldingsSource`` creates ``Ticker``
  row or rejects row in import report (assumption: create stub ticker).

Proposed implementation slices
------------------------------

Each slice is one reviewable backend PR unless noted. Update ``docs/api.rst``
and area pages in the same change as behavior (``AGENTS.md``).

.. list-table::
   :header-rows: 1
   :widths: 6 28 26

   * - Slice
     - Backend scope
     - ``funance-ui`` touchpoints
   * - **T0**
     - This planning doc only.
     - None.
   * - **T1 — Sector metadata**
     - ``Ticker.sector`` (+ optional ``industry``), sync from ``query_info``; expose on tickers API.
     - Sector in ticker pickers; template editor checkboxes.
   * - **T2 — External holdings snapshot**
     - ``FundHoldingsSnapshot`` model + CSV/JSON import; list/retrieve API.
     - Upload holdings file UI.
   * - **T3 — FundTemplate model + filter engine**
     - ``FundTemplate``, ``compute_template_weights``; migration ``target_shares``.
     - Template CRUD; show target vs planning on allocation rows.
   * - **T4 — Sync targets**
     - ``sync_fund_template_targets``; admin + POST API; tests for target only.
     - Sync targets button (no glide).
   * - **T5 — DCA glide**
     - ``advance_fund_template_dca`` + ``template_shift_percentage``; admin + POST.
     - Glide toward template control; drift UI (target vs shares).
   * - **T6 — Internal source + auto_sync job**
     - ``InternalFundSource``; RQ ``sync_fund_template_targets`` when enabled.
     - Optional target-sync schedule indicator.
   * - **T7 — Allocate vs template docs**
     - Docs: ``allocate_from_positions`` vs targets + glide (no snap).
     - Explain controls in fund version UI.

**Not in initial slices:** one-shot snap to ``target_shares``, merging glide with
``apply_suggestions``, tax-aware trade generation, or direct-indexing lot matching.

How professional fund managers choose buys and sells
----------------------------------------------------

This section is methodological, not tax advice. ``funance`` does not store
institutional compliance rules; it exposes planning, confidence, budgets, and
brokerage parses. Connect professional practice to those tools when templates
set **targets** and confidence / version actions express **active views**.

Manager archetypes
^^^^^^^^^^^^^^^^^^

**Active fundamental managers** overweight names with a variant perception
(earnings, moat, catalyst). They **buy** on thesis confirmation and **trim or
exit** on thesis break, position limits, or better opportunity elsewhere.
Rebalancing is often **secondary** to name-level decisions.

**Quantitative / systematic managers** follow rules: factor exposures, risk
parity, signal ranks. Trades fire when **implemented portfolio** drifts from
**model portfolio**, subject to turnover and transaction-cost budgets.

**Institutional model-portfolio / direct-indexing managers** track a benchmark
or custom model with **tolerance bands** and **tax-aware lot selection**. Subset
templates (tracking top holdings of an ETF in a taxable account) mirror
**direct indexing** without full index replication.

Tolerance bands and rebalancing calendar
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Absolute band** — rebalance ticker ``i`` when
  ``|w_actual - w_target| > δ_abs`` (e.g. 0.5% of portfolio).
* **Relative band** — rebalance when ``|w_actual - w_target| / w_target > δ_rel``.
* **Calendar** — quarterly or monthly full rebalance regardless of drift.
* **Minimum trade size** — skip trades below dollar or share floor (in ``funance``,
  shopping list ``threshold`` defaults to **``200``** USD —
  ``funds/shopping_list.py`` ``DEFAULT_THRESHOLD``).
* **Turnover budget** — cap annual turnover %; template sync should not force
  daily trades unless bands are breached.

**``funance`` pairing:** Template **target sync** sets ``target_shares``; **DCA
glide** moves planning ``shares`` and thus ``budget_percentage`` toward those
targets over time — this *is* the product expression of slow rebalancing. Compare
``shares / version.shares`` to ``target_shares / version.shares`` for drift.
Shopping list ``threshold`` and manual version actions add further bands.
Confidence-driven ``suggested_portfolio_change`` stays a separate overlay on fund
``portfolio_shares``, not per-ticker template glide.

Fundamental and valuation triggers
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Price vs fair value** — buy below intrinsic value band; trim above.
* **Thesis break** — exit on management change, leverage spike, or failed
  catalyst.
* **Catalyst realization** — sell after event (earnings beat priced in).
* **Opportunity cost** — rotate into higher conviction name (sell lowest
  conviction first).

**``funance`` pairing:** Confidence integers and :doc:`../tickers` candle range
readings inform conviction; they do not auto-sell. Allocation ``SELL_REMOVE_SHARES``
/ ``SELL_REALLOCATE_SHARES`` express planned brokerage share changes
(:doc:`../sale-review`). Templates do not replace fundamental judgment unless
the derived fund is purely systematic.

Risk and portfolio construction limits
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Single-name cap** — e.g. max 5% of fund NAV in one issuer.
* **Sector cap** — max 25% technology; sector filters in templates help **define**
  sleeves, caps need a post-sync validator (future).
* **Volatility / correlation sizing** — risk parity or MVP optimization;
  not in ``funance`` today.
* **Drawdown review** — reduce risk when fund or portfolio drawdown exceeds
  limit; performance periods in :doc:`../portfolio` support reporting, not
  automatic de-risk.

**``funance`` pairing:** ``position_percentage`` is live brokerage;
``budget_percentage`` is planning ``shares``; template caps apply to
``target_shares``. All three can diverge during DCA.

Tax-aware execution
^^^^^^^^^^^^^^^^^^^

* **Tax-loss harvesting** — sell losers to offset gains; avoid **wash sales**
  (IRC §1091). :doc:`../sale-review` defines a **30 calendar day** window
  before and after the **assumed sale date** matched on **ticker symbol**; the
  app does not persist wash outcomes.
* **Lot selection** — prefer long-term lots or highest-cost lots when trimming;
  FIFO in ``holdings/account.py`` for cost basis; broker may differ.
* **Direct indexing / subset tracking** — trade off **tracking error** vs **tax
  budget** (harvest only when drift remains inside band).

**``funance`` pairing:**

* Wash awareness — manual per :doc:`../sale-review`; gap analysis proposes
  ``trade_window`` API (:doc:`dec-27-2026-ui-improvements-gap-analysis`).
* Shopping list — whole-share trades toward budget; no lot-level control yet.
* **Templates + tax:** target sync can move ``target_shares`` immediately; **tax
  and turnover control** live in **glide frequency**, shopping list threshold,
  and manual sells — not in snapping planning ``shares`` to targets (future:
  tax-aware glide, not v1).

Systematic workflow with templates (suggested)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

1. **Set model** — create ``FundTemplate`` (source ETF snapshot or internal fund).
2. **Sync targets** — ``sync_fund_template_targets`` updates ``target_shares`` only.
3. **Glide (DCA)** — ``advance_fund_template_dca`` on a cadence Michael chooses;
   planning ``shares`` creep toward ``target_shares``.
4. **Overlay active views** — confidence or ``version_action`` where view
   diverges from the template goal.
5. **Check drift** — ``position_percentage`` vs ``budget_percentage`` (planning)
   vs template weight (``target_shares``); trade when shopping list exceeds
   ``threshold``.
6. **Tax / wash pass** — before sell, check ±30 day window for that symbol.
7. **Version boundary** — ``create_new_versions`` copies ``shares`` and
   ``target_shares``; sync targets before rollover if the model should change.

Open questions (challenge here)
-------------------------------

1. Should internal template sources prefer **allocation** or **brokerage**
   weights by default?
2. On external ingest, auto-create ``Ticker`` rows or require pre-declared
   universe?
3. When a ticker leaves the template subset, zero ``target_shares`` only, or
   also glide planning ``shares`` down over time while keeping the row for
   confidence history?
4. Renormalize: always 100% invested in ``target_shares``, or explicit cash
   sleeve (unallocated ``target_shares`` pool)?
5. Sector strings: normalize to GICS level 1 only, or free-text from Yahoo?
6. Tie ``auto_sync_targets`` to snapshot import only, or also when an internal
   source fund's allocations change?
7. Default ``template_shift_percentage`` per glide step (match
   ``confidence_shift_percentage`` default of 20, or slower for templates)?

Recommended PR order
--------------------

1. **T0** — this document.
2. **T1** — sector on ``Ticker``.
3. **T3** — filter engine + ``target_shares`` migration.
4. **T2** — external snapshot ingest.
5. **T4** — sync targets.
6. **T5** — DCA glide.
7. **T6** — internal source + ``auto_sync_targets`` job.

Cross-repo note for ``SudoVim/funance-ui``
------------------------------------------

* Fund version editor: **Sync targets** and **Glide toward template** beside
  ``allocate_from_positions``; show ``target_shares``, planning ``shares``, and
  ``position_shares`` per row.
* Shopping list and trade-window warnings should use the same ``portfolio`` and
  ``as_of`` session date; trades follow planning ``shares`` after glide, not raw
  target sync.
* Label **template target shares**, **planning allocation shares**, and
  **brokerage shares** per :doc:`../funds`.