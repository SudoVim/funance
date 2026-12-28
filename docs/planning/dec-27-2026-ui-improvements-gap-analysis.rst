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
     - Partial
     - On ``fund_versions``, not on ``funds`` list payload.
   * - 2
     - 30-day buy/sell warning
     - Missing
     - Data in Postgres; no query or API field.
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
     - History list exists; no deltas or parent snapshot fields.
   * - 6
     - Commit (lock) portfolio version
     - Missing
     - Active version still writable via allocations/fund PATCH and apply POSTs;
       no ``committed_at`` lock.
   * - 7
     - Ticker shares in a fund
     - Partial
     - On allocation serializer when UI loads allocations; not on slim portfolio-version nest.

Item 1 — Total fund shares not visible
--------------------------------------

Current codebase (verified)
^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Model:** ``FundVersion.shares`` — pool of fund allocation units
  (``funds/models.py``, ``PositiveIntegerField``, default 1000). Doc:
  :doc:`../funds`.
* **Computed:** ``FundVersionSerializer.get_remaining_shares`` —
  ``shares`` minus sum of allocation ``shares``
  (``funds/serializers.py``).
* **API:** ``GET /api/v1/fund_versions/`` and ``GET /api/v1/fund_versions/{id}/``
  return ``shares``, ``remaining_shares``, and ``portfolio_shares``
  (``funds/api.py`` ``FundVersionViewSet``, ``FundVersionSerializer``).
* **Gap payload:** ``GET /api/v1/funds/`` uses ``FundSerializer``, which exposes
  ``portfolio_shares`` (portfolio weight) but **not** ``shares`` or
  ``remaining_shares``. Those come only from properties on ``Fund`` that mirror
  ``active_version.portfolio_shares``, not ``active_version.shares``
  (``funds/models.py`` ``Fund.portfolio_shares``; ``funds/serializers.py``
  ``FundSerializer``).

Proposed backend PR — expose fund allocation pool on ``funds``
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Scope:** Add read-only ``shares`` and ``remaining_shares`` on
  ``FundSerializer``, sourced from ``active_version`` (same pattern as
  ``portfolio_shares``). Document in :doc:`../api`.
* **Files:** ``funds/serializers.py``, ``funds/models.py`` (optional thin
  ``@property`` helpers on ``Fund``), ``funds/test_api.py``, ``docs/api.rst``.
* **Tests:** List/retrieve fund returns correct ``shares`` / ``remaining_shares``
  when ``active_version`` is set; null/zero when no active version.
* **funance-ui:** If the screen already loads ``fund_versions``, it can show
  totals today without backend change; prefer one consistent source after this PR
  (fund list vs version detail).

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
* **API:** No endpoint or serializer field computes recency or wash proximity.
  ``GET /api/v1/portfolios/{portfolio_id}/funds/{fund_id}/activity`` returns
  **lifetime aggregates** only (``funds/portfolio/fund_activity.py``,
  ``funds/api.py``), not dated events.
* **Product wording:** Michael asked for trades within the **last** 30 days.
  :doc:`../sale-review` uses **±30 calendar days around an assumed sale session
  date** (the Monday the order would go out), not "backward from today" alone.
  Defaulting ``as_of=today`` in an API is **not** the same as last-30-days-only;
  the UI should pass the planned sale session date when warning on a sell.
* **Version actions:** Allocation ``version_action`` / ``modify_shares`` are
  plans; they do not substitute for synced brokerage dates.

Proposed backend PR — wash-window flags for trading UI
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Scope:** Add a read API the UI can call when editing sells (or the shopping
  list) that, for a given ``portfolio``, ``ticker``, and **as-of date** (default
  today), returns whether any **buy** or **sell** on that symbol in linked
  holding accounts falls in ``[as_of - 30 days, as_of + 30 days]`` (inclusive
  calendar dates, matching :doc:`../sale-review`).
* **Suggested shape:** ``GET /api/v1/portfolios/{id}/tickers/{symbol}/trade_window/``
  with optional query ``as_of=YYYY-MM-DD`` (sale session date, not implicit
  "today means last 30 days"). Response e.g.
  ``{"symbol", "as_of", "window_days": 30, "has_buy_in_window", "has_sell_in_window",
  "events": [{"kind": "buy"|"sell", "date", "quantity", "price"}]}`` capped
  (e.g. last 20 events in window) for UI snippets. Optional query
  ``direction=symmetric|backward`` if the product wants backward-only banners
  without changing the sale-review method.
* **Files:** New module e.g. ``holdings/trade_window.py``, ``funds/api.py``
  (nested under ``PortfolioViewSet``, like ``fund_activity``), tests in
  ``holdings/test_trade_window.py`` or ``funds/test_api.py``, ``docs/api.rst``.
* **Design:** Resolve symbols through ``HoldingAccountSymbolRename`` (pattern id
  ``symbol-rename-mapping``) so warnings match ticker labels the UI shows after
  reverse splits or mergers. For sells, ``HoldingAccountAction`` rows use
  ``purchased_on`` even when ``action=sell``; ``HoldingAccountSale`` rows use
  ``sale_date``. Document which source wins and how to dedupe against sync from
  ``holdings/account.py``—spike against real parse output, not factory rows only.
* **Tests:** Buy only inside window; sale date inside window; symbol on another
  ticker ignored; rename chain; owner scoping 404; empty portfolio accounts.
* **funance-ui:** Display banner on sell/confidence trade flows; pass Monday
  session date when the user schedules a trade (see sale-review scheduling).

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
* **Parent chain:** ``FundVersion.parent`` links version snapshots
  (``funds/models.py``); not exposed as "previous confidence" on retrieve.
* **Portfolio version nest:** ``PortfolioFundVersionSerializer`` / allocations
  omit confidence fields (``funds/serializers.py``; ``docs/api.rst``).

Proposed backend PR — confidence deltas vs prior snapshot
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Option A (smaller):** Extend ``FundVersionAllocationSerializer`` (active
  version retrieve only) with read-only
  ``previous_weekly_confidence``, ``previous_monthly_confidence``,
  ``previous_quarterly_confidence``, and ``*_delta`` integers, resolved by
  loading the parent ``FundVersion``'s allocation for the same ``ticker`` (if
  parent missing, null deltas).
* **Option B:** Extend history serializer with ``delta_*`` vs prior row in the
  ordered list (better for charts; client can already diff Option B in UI from
  existing history endpoint).

Recommend **Option A** for the active editing screen; document Option B as
optional client-side from existing history.

* **N+1 / payload shape:** ``FundVersionAllocationSerializer`` is nested under
  ``fund_versions`` (including ``portfolio_versions``). Parent lookups for
  Option A must use ``select_related("version__parent")`` and prefetch parent
  allocations by ticker, **or** a dedicated "active editing" embed serializer so
  ``portfolio_versions`` retrieve does not pay per-allocation parent queries.
* **Files:** ``funds/serializers.py`` or ``funds/confidence_history.py`` helper,
  ``funds/api.py`` queryset prefetch, ``funds/test_api.py``, ``docs/api.rst``.
  Fund-level rollup deltas can mirror allocation math in a follow-up slice.
* **Tests:** Parent version with lower confidence → positive delta; new ticker in
  version → null previous; closed version read-only unchanged.
* **funance-ui:** Show ± next to sliders on fund version page; use history API
  for sparklines.

Assumptions
^^^^^^^^^^^

* "Previous version" means **`FundVersion.parent`** allocation for the same
  ticker, not the previous **portfolio** version calendar window. If the product
  wants portfolio-version boundaries instead, use history API ordered by
  ``started_at`` and take the prior row (document if Michael prefers that).
* Deltas are simple integer differences (not weighted ``confidence_percentage``
  rollback).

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
  ``allocations`` uses ``PortfolioAllocationValueSerializer`` — only
  ``ticker_symbol``, value snapshots, ``position_value``, ``cost_basis``; **no**
  ``shares`` or ``position_shares`` (``docs/api.rst``).

Proposed backend PR — optional (only if UI uses portfolio version payload)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

* **Scope:** Add ``shares`` and ``position_shares`` to
  ``PortfolioAllocationValueSerializer`` **or** document that the UI must load
  ``fund_versions`` for the same ``portfolio_version`` filter (data already
  there).
* **Files:** ``funds/serializers.py``, ``funds/test_api.py``, ``docs/api.rst``.
* **Tests:** Portfolio version retrieve includes allocation ``shares``.
* **funance-ui:** Prefer ``fund_versions`` for editing screens; portfolio
  version history may need serializer extension.

Assumptions
^^^^^^^^^^^

* Michael wants **both** allocation ``shares`` and brokerage ``position_shares``
  visible (label per :doc:`../funds`).
* If the gap is only on the fund **list** card, item 1's ``FundSerializer``
  extension does not add per-ticker counts — ticker counts require allocation
  payload or a new aggregate field (out of scope unless requested).

Recommended PR order
--------------------

1. **Docs-only (this PR)** — gap analysis.
2. **Fund list shares** (item 1) — smallest serializer change.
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
