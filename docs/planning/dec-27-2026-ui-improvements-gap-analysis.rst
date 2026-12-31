December 27, 2026 UI improvements — backend/API gap analysis
================================================================

Purpose
-------

Michael listed seven UI improvement areas on 2026-12-27. This note maps each
item to what ``SudoVim/funance`` already stores and exposes over HTTP, what is
missing on the backend, and suggested small backend pull requests. The React
client lives in ``SudoVim/funance-ui``; coordination notes call out which slices
need no Django work.

Terminology for shares is in :doc:`../funds` (pattern id
``shares-are-allocation-units``, documented inline there; a matching
``docs/patterns/shares-are-allocation-units.md`` note does not exist yet—same as
``fund-serializer-version-properties``).

* ``FundVersion.shares`` — total fund allocation units available to split across
  tickers (default 1000).
* ``FundVersion.portfolio_shares`` — this fund's weight in the portfolio
  allocation pool.
* ``FundVersionAllocation.shares`` — fund allocation units assigned to one
  ticker.
* ``FundVersionAllocation.position_shares`` — ``int`` sum of brokerage
  ``HoldingAccountPosition.quantity`` for that ticker across the portfolio's
  holding accounts (not the same as allocation ``shares``).

Verified on branch ``master`` as of this document (code inspection, not a
running deploy).

Summary table
-------------

.. list-table::
   :header-rows: 1
   :widths: 8 12 10 30

   * - #
     - Topic
     - Backend gap
     - Notes
   * - 1
     - Total fund shares visible
     - **Done (backend)**
     - ``GET /api/v1/funds/`` exposes ``shares`` and ``remaining_shares``
       from ``active_version``; funance-ui display pending.
   * - 2
     - 30-day buy/sell warning
     - **Done (backend)**
     - ``last_buy_on`` / ``last_sell_on`` on allocation payload; UI badge pending.
   * - 3
     - Actions, sales, available, generations in UI
     - Missing
     - Models synced; no read API for ledger rows.
   * - 4
     - Confidence click scroll position
     - **UI-only**
     - No backend scroll or fragment contract.
   * - 5
     - Confidence change vs previous version
     - Partial
     - Slices B/C shipped: ``previous_confidence_percentage`` and
       ``previous_position_confidence_percentage``; integer deltas and
       slice A remain UI-side from history or client diff.
   * - 6
     - Commit (lock) portfolio version
     - Missing
     - Active version still writable via allocations/fund PATCH and apply POSTs;
       no ``committed_at`` lock.
   * - 7
     - Ticker shares in a fund
     - **Done** (portfolio nest)
     - ``PortfolioAllocationValueSerializer`` includes allocation ``shares`` and
       brokerage ``position_shares`` on the portfolio-versions nest.

Item 1 — Total fund shares not visible
--------------------------------------

Current codebase (verified)
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Model:** ``FundVersion.shares`` — pool of fund allocation units
  (``funds/models.py``, ``PositiveIntegerField``, default 1000). Doc:
  :doc:`../funds`.
* **Computed:** ``FundVersion.remaining_shares`` and
  ``FundVersionSerializer.get_remaining_shares`` — ``shares`` minus sum of
  allocation ``shares`` (``funds/models.py``, ``funds/serializers.py``).
* **API:** ``GET /api/v1/fund_versions/`` and ``GET /api/v1/fund_versions/{id}/``
  return ``shares``, ``remaining_shares``, and ``portfolio_shares``
  (``funds/api.py`` ``FundVersionViewSet``, ``FundVersionSerializer``).
* **API:** ``GET /api/v1/funds/`` list and retrieve use ``FundSerializer`` with
  read-only ``shares`` and ``remaining_shares`` from ``active_version`` (same
  pattern as ``portfolio_shares``; PR #173).

Backend slice — **shipped**
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Scope:** Read-only ``shares`` and ``remaining_shares`` on
  ``FundSerializer``; ``Fund`` / ``FundVersion`` properties; docs in
  :doc:`../api`.
* **Files:** ``funds/models.py``, ``funds/serializers.py``, ``funds/test_api.py``,
  ``docs/api.rst``, ``docs/funds.rst``.
* **Tests:** List/retrieve fund figures; zero without ``active_version``; PATCH
  does not persist client-supplied share fields.
* **funance-ui:** Fund list / developer mode can use ``GET /api/v1/funds/``
  without loading full ``fund_versions`` for pool totals.

Assumptions
^^^^^^^^^^^

* "Total fund shares" means ``FundVersion.shares`` (allocation pool), not
  ``portfolio_shares`` and not summed brokerage quantities.
* Showing ``remaining_shares`` alongside ``shares`` matches the admin mental
  model of unallocated pool.

Item 2 — Warning if position bought or sold within last 30 days
---------------------------------------------------------------

Current codebase (verified)
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Stored trades:** ``HoldingAccountAction`` (buy/sell, ``purchased_on``,
  ``quantity``, ``price``) and ``HoldingAccountSale`` (FIFO lots,
  ``purchase_date``, ``sale_date``, prices) on ``HoldingAccountPosition``
  (``holdings/models.py``). Synced from Fidelity parses
  (``holdings/account.py``).
* **Method doc:** :doc:`../sale-review` "Wash window" — 30 calendar days before
  or after the **assumed sale session date**, matched on **ticker symbol**; app
  does not persist wash-sale outcomes today.
* **API:** ``GET /api/v1/fund_versions/`` list and retrieve (and
  ``fund_version_allocations`` list/retrieve with ``version=``) attach
  ``trade_window_as_of``, ``trade_window_days``, and per-allocation
  ``last_buy_on`` / ``last_sell_on`` via ``holdings/trade_window.py``.
  Optional ``as_of=YYYY-MM-DD``. Symmetric ±30 around a sale session remains
  a separate sale-review method; these fields use backward 30 calendar days.
  ``GET /api/v1/portfolios/{portfolio_id}/funds/{fund_id}/activity`` still
  returns lifetime aggregates only.
* **Product wording:** Michael asked for trades within the **last** 30 days.
  :doc:`../sale-review` uses **±30 calendar days around an assumed sale session
  date** (the Monday the order would go out), not "backward from today" alone.
  Defaulting ``as_of=today`` in an API is **not** the same as last-30-days-only;
  the UI should pass the planned sale session date when warning on a sell.
* **Version actions:** Allocation ``version_action`` / ``modify_shares`` are
  plans; they do not substitute for synced brokerage dates.

Backend slice — **shipped**
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Shape:** ``FundVersionAllocationSerializer`` adds read-only ``last_buy_on``
  and ``last_sell_on`` (``YYYY-MM-DD`` or ``null``). ``FundVersionSerializer``
  adds ``trade_window_as_of`` and ``trade_window_days`` (30). Optional query
  ``as_of=YYYY-MM-DD`` on ``fund_versions`` and ``fund_version_allocations``
  GET list/retrieve.
* **Window:** Inclusive backward ``[as_of - 30 calendar days, as_of]`` for
  informational badges. Symmetric ±30 around a sale session stays in
  :doc:`../sale-review`; the UI passes ``as_of`` when anchoring on a planned
  trade date.
* **Files:** ``holdings/trade_window.py``, ``funds/serializers.py``,
  ``funds/api.py``, ``holdings/test_trade_window.py``, ``funds/test_api.py``,
  ``docs/api.rst``, pattern ``trade-window-recent-trades``.
* **funance-ui:** Show badge when either date is non-null; blocked slice in
  funance-ui gap analysis Area 2.

Assumptions
^^^^^^^^^^^

* Window is **calendar** 30 days, not trading days; matches ``sale-review``.
* Scope is **one ticker symbol** across all holding accounts on the portfolio,
  not per-fund isolation.
* Warnings are informational; no new wash-sale accounting columns.
* ``HoldingAccountAction`` rows with ``action=sell`` count as sells;
  ``HoldingAccountSale`` rows also count (dedupe if same economic event is
  represented twice — **open question:** verify parsers never double-count;
  tests should use factory rows, not Fidelity fixtures, unless documented).

Item 3 — Position actions, sales, available, and generations in UI
------------------------------------------------------------------

Backend slice C (30-day recent activity for analysis surfaces) — **In progress**
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Scope:** ``GET /api/v1/portfolios/{id}/recent_activity/?fund=&ticker=&as_of=``
  returns structured ``actions``, ``sales``, and ``generations`` for the backward
  trade window (same bounds as ``holdings/trade_window.py``), not the active
  portfolio version calendar. Row shape matches version ``activity`` so
  funance-ui can point fund and ticker dashboards, confidence, and fund-version
  allocation **Recent activity** at one endpoint. Optional ``fund`` scopes to
  tickers on the fund's active (or newest) fund version; optional ``ticker`` is
  case-insensitive with symbol-rename resolution. Does not require an active
  portfolio version.
* **Files:** ``funds/portfolio/recent_activity.py``, ``funds/api.py``,
  ``funds/portfolio/test_recent_activity.py``, ``docs/api.rst``, pattern
  ``trade-window-recent-trades``.
* **funance-ui:** Analysis accordions (see funance-ui planning gap analysis);
  version-period blotters stay on ``portfolio_versions/{id}/activity/``.

Backend slices A and B (structured version-window activity) — **Done**
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Shipped:** ``GET /api/v1/portfolio_versions/{id}/activity/`` returns
  structured ``actions``, ``sales`` (FIFO ``HoldingAccountSale`` lots), and
  ``generations`` for the portfolio version date window. Optional query
  ``fund`` (fund UUID on that version) and ``ticker`` (case-insensitive symbol)
  filter rows for funance-ui Area 3 slices A and B without N+1. Active versions
  cap the window at local today; closed versions use ``ended_at``. Rows reuse
  ``funds/portfolio/version_summary.py`` action and generation aggregation;
  ``version_summary`` prose is unchanged. Contract and assumptions are in
  :doc:`../api`.
* **funance-ui:** Area 3 slice A — version activity panel; slice B — per-position
  activity via ``?fund=`` and ``?ticker=`` on one request per fund version.

Current codebase (verified)
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Models:** ``HoldingAccountAction``, ``HoldingAccountSale``,
  ``HoldingAccountGeneration`` (event type, amounts, dates) related to
  ``HoldingAccountPosition`` (``holdings/models.py``). In-memory
  ``available_purchases`` is derived from buy actions with
  ``remaining_quantity`` (``HoldingAccountAction.available_purchase``,
  ``holdings/positions/available_purchases.py``).
* **Admin:** CRUD-style visibility in Django admin (``holdings/admin.py``).
* **API — positions:** ``holding_account_positions`` list/retrieve returns
  aggregates only (quantity, cost_basis, profit totals). No nested
  actions, sales, or generations (``holdings/serializers.py``,
  ``holdings/api.py``).
* **API — available interest:** ``GET /api/v1/portfolios/{id}/available_interest``
  and per-ticker variants return one ``available_interest`` rate from open lots
  (``funds/portfolio/available_interest.py``), not per-lot detail.
* **API — fund activity:**
  ``GET /api/v1/portfolios/{portfolio_id}/funds/{fund_id}/activity`` returns
  portfolio-level aggregates, not a row-level ledger.
* **List filters today:** ``holding_account_positions`` list accepts
  ``holding_account`` and ``open=true`` only—**no** ``ticker`` or ``portfolio``
  filter (``holdings/api.py``). The queryset prefetches ``actions``, ``sales``,
  and ``generations``, but the serializer does not expose them.

Proposed backend PR — position ledger read API
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Scope:** Owner-scoped ``@action(detail=True, methods=["get"])`` routes on
  ``HoldingAccountPositionViewSet`` (same owner scoping as retrieve), with
  pagination on actions and sales:

  * ``.../holding_account_positions/{id}/actions/``
  * ``.../holding_account_positions/{id}/sales/``
  * ``.../holding_account_positions/{id}/generations/`` (cap page size if noisy)
  * ``.../holding_account_positions/{id}/available_lots/`` — open buys from
    synced ``remaining_quantity``.

  Add list filters ``?ticker=`` (case-insensitive symbol) and optionally
  ``?portfolio=`` so the UI can find position ids without scanning every
  account. Prefer actions over one enriched retrieve with nested arrays.

* **Files:** ``holdings/serializers.py``, ``holdings/api.py``, migrations **not**
  required, ``holdings/test_api.py``, ``docs/api.rst``, ``docs/holdings.rst``
  (purpose paragraph).
* **Tests:** Owner 404; ordering matches model ``Meta.ordering``; available lots
  exclude zero ``remaining_quantity``; ``?ticker=`` filter.
* **funance-ui:** Position detail drawer; resolve positions via new list filters
  from fund allocation ticker + portfolio context.

Assumptions
^^^^^^^^^^^

* UI needs **parsed/synced** Postgres rows, not live re-parse of documents on
  GET (same assumption as rest of API per ``docs/api.rst``).
* "Available" means **tax-lot style open buys** (FIFO remaining), not cash
  available to trade.

Item 4 — Clicking confidence scrolls to middle of page
------------------------------------------------------

Current codebase (verified)
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Confidence UI data:** ``GET /api/v1/fund_versions/{id}/`` (allocations +
  confidence fields), ``PATCH`` allocations, ``GET /api/v1/tickers/{symbol}/candles/``
  for range chart (``docs/api.rst``).
* **HTTP:** No ``Location`` fragments, no cursor tokens, no ordering guarantees
  beyond allocation list default ``-shares`` on
  ``fund_version_allocations`` list (``funds/api.py``). Responses do not influence
  browser scroll position.

Verdict — UI-only (``SudoVim/funance-ui``)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* Fix scroll restoration, hash routing, or focus management in the React app
  (e.g. chart mount height, ``scrollIntoView``, React Router ``preventScrollReset``,
  or duplicate element ids). Optional: pass an allocation id in the URL hash from
  the client only; **no backend change required** unless the product later wants
  a canonical ``#allocation-{uuid}`` link served from the server (still UI routing).

Assumptions
^^^^^^^^^^^

* Bug reproduces without a full page reload from API pagination (typical client
  navigation). If reproduction requires a specific API sort order, item 3 list
  ordering is still not a scroll fix — UI should scroll to the clicked allocation
  id.

Item 5 — Fund/position confidence change from previous version
--------------------------------------------------------------

Current codebase (verified)
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Stored:** Per-allocation ``weekly_confidence``, ``monthly_confidence``,
  ``quarterly_confidence`` on every ``FundVersionAllocation`` snapshot
  (``funds/models.py``).
* **Fund rollup:** ``FundVersion.confidence_percentage`` (computed from
  allocations via ``funds/confidence.py``) on ``FundVersionSerializer``.
* **History API:** ``GET /api/v1/fund_version_allocations/?fund={uuid}&ticker={sym}``
  switches to ``FundVersionAllocationHistorySerializer``: confidence integers +
  ``portfolio_version``, ``started_at``, ``ended_at``, ``version_active``
  (``funds/api.py`` ``_allocation_history_request``, ``docs/api.rst`` "Confidence
  history"). Chronological order by portfolio version ``started_at``.
  **Implementers:** ``_allocation_history_request`` is true when **either**
  ``fund`` **or** ``ticker`` is present (OR). The intended history contract is
  **both** query params together; ``?ticker=`` alone is not the supported chart
  path (see ``test_confidence_history_filters_by_fund_and_ticker``).
* **Parent chain:** ``PortfolioVersion.parent`` is the prior rebalance;
  ``FundVersion.parent`` links fund snapshots (``funds/models.py``). Shipped
  ``previous_*_percentage`` fields resolve via ``portfolio_version.parent``.
* **Portfolio version nest:** ``PortfolioFundVersionSerializer`` / allocations
  omit confidence fields (``funds/serializers.py``; ``docs/api.rst``).

Backend slices B and C — **shipped**
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Fields:** ``FundVersionSerializer.previous_confidence_percentage`` and
  ``FundVersionAllocationSerializer.previous_position_confidence_percentage``.
  Rolled-up decimals matching ``confidence_percentage`` /
  ``position_confidence_percentage``, not raw weekly/monthly/quarterly ints.
  Previous snapshot is the same ``fund`` (and ticker) on
  ``portfolio_version.parent`` (prior rebalance), not the previous calendar
  week.
* **Resolution:** ``funds/previous_confidence.py`` loads parent portfolio
  versions' fund rows once per request; ``fund_versions`` and
  ``fund_version_allocations`` (non-history) attach the index in serializer
  context. Pattern id ``previous-confidence-percentage``.
* **Out of scope here:** ``portfolio_versions`` nest still omits confidence;
  integer ``*_delta`` fields and per-period previous ints remain UI-side
  (diff current vs previous or use history list).
* **funance-ui:** Area 5 slices B/C can label conviction change on the active
  fund version editor; sparklines still use history API.

Assumptions
^^^^^^^^^^^

* "Previous version" means the same ``fund`` (and ``ticker`` for positions) on
  ``portfolio_version.parent``—the prior rebalance in the portfolio version
  chain—not the previous calendar week. ``FundVersion.parent`` aligns after
  ``create_new_versions`` but the API resolves via ``portfolio_version.parent``.
  History ordered by ``started_at`` remains available for longer charts.
* Rolled-up ``previous_*_percentage`` decimals are exposed; integer period deltas
  and ``*_delta`` fields are UI-side (diff current vs previous or history list).

Item 6 — Commit (lock) portfolio version so it cannot be edited
---------------------------------------------------------------

Current codebase (verified)
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Portfolio version:** ``PortfolioVersion`` — ``active``, ``started_at``,
  ``ended_at``; most fields ``editable=False`` in admin
  (``funds/portfolio/models.py``). Created/closed by ``create_new_versions``
  (``funds/portfolio/portfolio.py``): previous version ``active=False``,
  ``ended_at`` set; fund child versions snapshotted via ``create_new_version``.
* **API:** ``portfolio_versions`` — **list and retrieve only** (no PATCH)
  (``funds/api.py`` ``PortfolioVersionViewSet``). ``create_new_versions`` POST on
  portfolio creates the next version.
* **Allocations on closed fund versions:** PATCH/DELETE rejected when
  ``version.active`` is false.
* **Fund version PATCH:** ``FundVersionViewSet`` allows update with no
  ``active`` guard, so a closed fund version can still be PATCHed for
  ``version_action``, ``modify_shares``, ``portfolio_shares``, ``shares``, etc.
  (``funds/api.py``).
* **Shopping list checks:** PUT requires the portfolio's active version
  (``funds/api.py`` ``shopping_list_checks``).
* **Apply POSTs:** ``apply_portfolio_share_action``, ``apply_version_actions``,
  ``allocate_from_positions``, and ``reset_portfolio_to_value`` do not check
  ``fund_version.active`` (only ``preview_version_actions`` rejects closed
  versions). A committed active portfolio version would still be mutable through
  those paths without new guards.
* **No** ``committed_at`` or ``locked_by`` column on ``PortfolioVersion`` today.

Proposed backend PR — portfolio version commit flag and write guards
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Scope:**

  1. Migration: ``PortfolioVersion.committed_at`` (``DateTimeField``, null).
     Treat committed as ``committed_at is not None`` (no parallel boolean).
  2. ``POST /api/v1/portfolio_versions/{id}/commit/`` — sets ``committed_at`` when
     version is ``portfolio.active_version``; idempotent if already committed.
  3. Central helper e.g. ``planning_writes_allowed(portfolio)`` (false when active
     version has ``committed_at``) used by:

     * allocation PATCH/DELETE,
     * fund version PATCH,
     * fund version POST: ``apply_portfolio_share_action``,
       ``apply_version_actions``, ``allocate_from_positions``,
       ``reset_portfolio_to_value``, and ``preview_version_actions``,
     * shopping list check PUT.

  4. Admin: optional ``commit_version`` change action mirroring API.

* **Files:** ``funds/portfolio/models.py``, migration, ``funds/api.py``,
  ``funds/portfolio/portfolio.py`` (helper), ``funds/portfolio/admin.py``,
  tests, ``docs/api.rst``, :doc:`../funds`, :doc:`../portfolio`.

* **Tests:** Commit blocks allocation patch and apply POST; uncommitted active
  version still writable. ``create_new_versions`` is **not** blocked by commit
  (assume rolling forward is always allowed); the **new** active portfolio
  version starts with ``committed_at=null``. Whether commit on the outgoing
  version is required before create is a product choice (open question below).

* **funance-ui:** Commit button on portfolio version header; show read-only state.

Assumptions
^^^^^^^^^^^

* "Cannot be edited" includes confidence, allocation actions, fund version
  actions, and shopping-list checks; does **not** block brokerage parse/sync or
  read APIs.
* **Uncommit:** not in v1 API unless Michael asks; admin can clear ``committed_at``
  for emergencies.
* Committing does not replace ``create_new_versions``; it freezes the current
  planning snapshot until the next version is created.

Item 7 — Number of ticker shares in a fund
------------------------------------------

Current codebase (verified)
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Allocation units:** ``FundVersionAllocation.shares`` on model and on
  ``FundVersionAllocationSerializer`` (writable on active versions).
* **Brokerage integer:** ``FundVersionAllocation.position_shares`` read-only on
  same serializer (``funds/serializers.py``; property in ``funds/models.py``).
* **API paths:** Full fields on
  ``GET /api/v1/fund_version_allocations/?version={id}`` and nested under
  ``GET /api/v1/fund_versions/{id}/`` → ``allocations``.
* **Slim nest:** ``GET /api/v1/portfolio_versions/{id}/`` → ``fund_versions`` →
  ``allocations`` uses ``PortfolioAllocationValueSerializer`` —
  ``ticker_symbol``, fund ``shares``, brokerage ``position_shares``, value
  snapshots, ``position_value``, and ``cost_basis`` (``docs/api.rst``). Omitted:
  allocation ``version_action``, ``modify_shares``, and other full
  ``FundVersionAllocationSerializer`` fields.

Backend slice A (dashboard fund allocation) — **Done**
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Shipped:** ``shares`` and ``position_shares`` on
  ``PortfolioAllocationValueSerializer``
  (``GET /api/v1/portfolio_versions`` → ``fund_versions`` → ``allocations``).
* **funance-ui:** Area 7 can label nested allocations with fund units
  (``allocation.shares``) and held brokerage count (``allocation.position_shares``).
* Item 1's ``FundSerializer`` extension does not add per-ticker counts — ticker
  counts require allocation payload or a new aggregate field (out of scope
  unless requested).

Recommended PR order
--------------------

1. **Docs-only (this PR)** — gap analysis.
2. **Fund list shares** (item 1) — **shipped** (PR #173).
3. **Position ledger API** (item 3) — unblocks multiple UI panels.
4. **Trade window warnings** (item 2) — independent module.
5. **Portfolio commit** (item 6) — migration + shared ``planning_writes_allowed``
   guards (before confidence deltas if commit freezes the editing screen).
6. **Confidence deltas** (item 5) — serializer helper with prefetch care.
7. **Portfolio version allocation shares** (item 7) — only after funance-ui
   endpoint audit; extend ``portfolio_versions`` nest if needed.

Item 4 stays in **funance-ui** only.

When implementation slices land, update :doc:`../api` and the area page in the
same change as behavior (``AGENTS.md`` / :doc:`../conventions`).

Cross-repo checklist for ``SudoVim/funance-ui``
-----------------------------------------------

* Confirm which endpoints each screen uses today (``funds`` vs ``fund_versions`` vs
  ``portfolio_versions``).
* Item 4: reproduce with network tab — no API correlation expected.
* After backend slices land, regenerate or update API client types if the UI
  repo keeps them by hand.

Open questions (challenge here)
-------------------------------

1. Wash window: include **planned** ``modify_shares`` / ``version_action`` dates
   or only synced brokerage rows?
2. Trade window: expose matching **events** to the user or booleans only?
3. Commit: block ``create_new_versions`` until commit, or allow rolling forward?
4. Confidence previous: ``FundVersion.parent`` vs prior **portfolio** version by
   ``started_at``.
5. Item 7: which screen lacks data — fund version editor, portfolio timeline, or
   fund list?
6. Trade window: symmetric ±30 around ``as_of`` vs backward-only "last 30 days"
   for banners.
7. Commit: must the outgoing portfolio version be committed before
   ``create_new_versions``?
