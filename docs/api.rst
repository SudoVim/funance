HTTP API
========

``GET /healthz`` returns 200 when the process can serve requests. It
does not require authentication, and a Host that is not in
``ALLOWED_HOSTS`` still gets 200. Pattern id ``healthz-readiness``.

Routes mount at ``/api/v1/``. ``api/urls.py`` builds one DRF router from
``funds.api.register_routes``, ``holdings.api.register_routes``, and
``tickers.api.register_routes``, then includes ``accounts.api``. Knox
token auth. Settings set the authentication class and a page size of
100, and do not set ``DEFAULT_PERMISSION_CLASSES``. Views that need a
user set ``IsAuthenticated`` themselves.

Querysets that take an owner are limited to ``request.user``. Create
sets ``owner``. ``fund_version_allocations`` accepts ``DELETE`` to
remove one allocation from an active fund version. The other list
viewsets keep list, retrieve, create, and update.

Accounts, in ``accounts/api.py``:

* ``POST /api/v1/accounts/login``
* ``POST /api/v1/accounts/logout``
* ``POST /api/v1/accounts/logoutall``
* ``GET /api/v1/accounts/account``

Funds, from ``funds/api.py``:

* ``funds`` — list, retrieve, create, update.
* ``fund_templates`` — list, retrieve, create, update. Create and update
  require ``derived_fund``, optional ``source_fund``, and optional
  ``holdings_snapshot`` to belong to ``request.user``. Detail ``POST``
  ``sync_targets`` recomputes ``target_shares`` on the derived fund's
  active version without changing planning ``shares``. Templates with
  ``auto_sync_targets`` true are included in the scheduled RQ job
  ``sync_auto_fund_template_targets_job`` (weekly via ``run_scheduler``;
  pattern id ``fund-template-auto-sync``). Manual ``sync_targets`` and
  fund-version ``sync_template_targets`` remain available for any template.
* ``fund_holdings_snapshots`` — list, retrieve, create (external template
  sources). Responses include read-only ``holdings_rows`` (``id``, ``symbol``,
  ``weight``) for each constituent. ``POST`` create accepts optional writable
  ``holdings``: ``[{"symbol": "<ticker>", "weight": "<decimal>"}, ...]``. Symbols
  are trimmed and uppercased; duplicate symbols in one request are merged by
  summing weights. Unknown symbols create a stub ``Ticker`` row. Weights must
  be greater than zero. Detail ``POST`` ``import_holdings`` replaces all rows on
  that snapshot. Send JSON ``{"holdings": [...]}`` or multipart form field
  ``file`` with a UTF-8 CSV whose header includes ``symbol`` and ``weight``
  columns. When both ``file`` and JSON ``holdings`` are present, the CSV file
  is used and JSON holdings are ignored. Invalid symbols or weights return 400;
  nested create rolls back the snapshot if holdings cannot be written.
  Snapshots and their holdings are limited to ``request.user``.
* ``fund_versions`` — list, retrieve, update. Filter with
  ``portfolio_version``, ``fund``, or ``active``. Detail ``POST``
  actions: ``apply_portfolio_share_action``, ``apply_version_actions``,
  ``preview_version_actions``, ``allocate_from_positions``,
  ``reset_portfolio_to_value``, ``sync_template_targets``,
  ``advance_template_dca``. ``POST sync_template_targets`` refreshes
  template ``target_shares`` only and does **not** check the portfolio
  planning lock (committed active portfolio version), so targets can be
  updated after commit while planning ``shares`` stay unchanged until
  glide. ``POST advance_template_dca`` uses the same planning-lock guard
  as other apply actions; it does not require a ``FundTemplate`` row and
  moves planning ``shares`` toward each allocation's existing
  ``target_shares`` (often zero when no template is linked).
  ``FundVersionSerializer`` includes ``confidence_percentage``,
  read-only ``previous_confidence_percentage`` (rolled-up fund
  conviction on the prior portfolio version in the ``parent`` chain,
  same decimal shape as ``confidence_percentage``, or ``null`` when
  there is no parent portfolio version or no matching fund row), and
  nested allocations with planning ``shares``, read-only ``target_shares``
  (template goal units when a template is linked), ``version_action`` and
  ``modify_shares``. ``template_shift_percentage`` sets the DCA glide step
  size; ``has_template`` is read-only.
  Each nested allocation includes read-only
  ``previous_position_confidence_percentage`` (that ticker's rolled-up
  position conviction on the parent fund version, or ``null`` when the
  ticker was not allocated there). These fields are not on confidence
  history list or on ``portfolio_versions`` nest payloads.
  ``POST /api/v1/fund_versions/{id}/preview_version_actions/`` is a
  dry run of ``apply_version_actions``. An empty body previews the
  saved plan. The optional body is
  ``{"allocations": [{"id": "<allocation uuid>", "version_action":
  "BUY", "modify_shares": 10}]}``. Each allocation row needs ``id``
  and at least one of ``version_action`` or ``modify_shares``. Rows
  omitted from the body keep their saved actions. The response is
  ``id``, fund ``budget``, fund ``budget_delta``, and ``allocations``
  with ``id``, ``ticker``, ``budget``, ``budget_delta``, and
  ``budget_delta_shares``. A closed fund version (``active=False``)
  returns 400. Another owner's version returns 404.
  Retrieve, list, and successful PATCH prefetch trade-window and
  previous-confidence context so nested ``previous_*`` fields are not
  ``null``. Parent snapshot rows load with ``fund__owner`` and
  ``fund__portfolio`` filters. Retrieve and list prefetch this
  version's positions, the live portfolio funds, and the linked
  portfolio version's fund versions so those computed fields do not N+1.
  Optional query ``as_of=YYYY-MM-DD`` on list, retrieve, and apply
  detail ``POST`` actions sets the trade-window anchor. When omitted,
  ``trade_window_as_of`` defaults to ``django.utils.timezone.localdate()``
  (Django ``TIME_ZONE``; the UI should pass ``as_of`` for the user's
  local calendar when it differs). Every response on the non-history
  paths always includes read-only ``trade_window_as_of``
  (``YYYY-MM-DD``), ``trade_window_days`` (30), and on each nested
  allocation ``last_buy_on`` and ``last_sell_on`` (``YYYY-MM-DD`` or
  ``null``). The window is **backward-only** and **inclusive** on both
  ends: trades on ``as_of - 30`` through ``as_of`` (31 calendar dates
  when both endpoints count). It is not the symmetric ±30-day wash
  session in :doc:`sale-review`. Dates come from **live** synced
  brokerage rows for the portfolio's holding accounts, not from the fund
  or portfolio version date range (closed versions still show recent
  trades when the ticker is held). Symbol-rename resolution applies.
  Buys are ``HoldingAccountAction`` ``buy`` rows (including dividend
  reinvestments). Sells union ``HoldingAccountSale`` and ``action=sell``
  actions. Cash dividends, interest generations, transfers, splits, and
  planned allocation actions do not set these fields. Informational only.
* ``fund_version_allocations`` — list, retrieve, update, delete.
  Filter with ``version``. ``PATCH`` and ``PUT`` accept
  ``weekly_confidence``, ``monthly_confidence``, and
  ``quarterly_confidence`` only in ``0``–``100``, and reject the
  write with 400 when ``instance.version.active`` is false.
  ``target_shares`` is read-only on this serializer; use template sync
  endpoints to change targets.
  ``DELETE /api/v1/fund_version_allocations/{id}/`` removes that
  allocation from an active fund version and returns 204. A closed
  fund version (``active=False``) rejects the delete with 400 and
  ``Cannot delete an allocation on a closed fund version.`` Another
  owner's allocation is 404. Deleting the row leaves that row's
  fund ``shares`` in the unallocated pool: ``remaining_shares`` is
  ``FundVersion.shares`` minus the sum of remaining allocation
  ``shares``, so it rises by the deleted row's ``shares``. Other
  allocations keep their stored ``shares``. ``apply_version_actions``
  later hands that pool to remaining ``FLOAT`` names. Filter with
  ``fund`` and/or ``ticker`` for confidence history. That list uses a
  lighter serializer: ``id``, ``version``, ``ticker``, the three
  confidence integers, ``version_active``, ``portfolio_version``,
  ``started_at``, and ``ended_at``. Rows are ordered by the linked
  portfolio version's ``started_at``, then the fund version's
  ``created_at``, then the allocation's ``created_at``. That path
  does not prefetch holding accounts.
  ``GET /api/v1/fund_version_allocations/?version=`` keeps the
  existing allocation serializer, including live position and budget
  fields and the trade-window dates on every row (same semantics as
  nested allocations under ``fund_versions``; optional ``as_of`` sets the
  anchor). Confidence-history list with ``fund`` and/or ``ticker`` does
  not include trade-window fields.
* ``portfolios`` — list and retrieve. Detail ``POST``:
  ``update_tickers``, ``sync_performance``, ``create_new_versions``.
  Detail ``GET``: ``recent_activity``, ``shopping_list``, ``drift``,
  ``available_interest``, ``funds/{fund_id}/activity``,
  ``funds/{fund_id}/tickers/{symbol}/activity``, and
  ``funds/{fund_id}/tickers/{symbol}/available_interest``.
  ``GET /api/v1/portfolios/{id}/available_interest/`` returns portfolio-
  and fund-level value-weighted open-lot yield plus, on each ``funds[]``
  row, ``tickers[]`` with ``symbol`` and ``available_interest`` for that
  fund's active version allocations (one batched call; same rate math as
  the per-ticker URL).
  Detail ``PUT``: ``shopping_list/checks``.
  ``GET /api/v1/portfolios/{id}/recent_activity/`` returns structured
  ``actions``, ``sales`` (FIFO ``HoldingAccountSale`` lots), and
  ``generations`` for the **backward** trade window
  ``[as_of - 30 calendar days, as_of]`` (same bounds as
  ``holdings/trade_window.py``). Optional query ``as_of=YYYY-MM-DD``
  sets the window end; when omitted, ``window_end`` is
  ``django.utils.timezone.localdate()``. The payload includes
  ``portfolio_id``, ``window_start``, ``window_end``,
  ``trade_window_days`` (30), and the three row arrays. Row shape matches
  ``GET /api/v1/portfolio_versions/{id}/activity/`` so the UI can reuse
  the same tables. Optional ``fund`` (UUID on this portfolio) limits
  rows to tickers on that fund's active fund version, or the newest fund
  version when none is active; an unknown fund is 404. Optional ``ticker``
  is case-insensitive. Symbol-rename resolution matches the trade-window
  index. Live synced brokerage dates apply; an active portfolio version
  is not required (200 with rows or empty arrays). This is not the
  portfolio version calendar window; version-period activity stays on
  ``portfolio_versions/{id}/activity/``. Pattern id
  ``trade-window-recent-trades``.
  ``GET /api/v1/portfolios/{id}/shopping_list/`` is the
  brokerage shopping list from ``funds/shopping_list.py``. Optional
  query ``threshold`` is a non-negative decimal, default ``200``.
  Invalid or negative ``threshold`` is 400. Optional ``as_of``
  (``YYYY-MM-DD``) anchors the buy-side trade window; when omitted it
  defaults to ``timezone.localdate()``. Sell rows use the Monday sale
  session derived from that anchor (same rule as fund-version planned
  sells). Invalid ``as_of`` is 400. Another owner's portfolio is 404.
  The shopping list payload has ``portfolio_id``,
  ``portfolio_version_id``, ``threshold``, ``trade_window_days`` (30),
  ``items``, ``skipped_no_price``, and ``totals``. Each item has
  ``ticker``, ``side``, ``shares``, ``estimated_amount``,
  ``current_price``, ``held_quantity``, ``target_budget``,
  ``current_value``, ``budget_delta``, ``close_out``, ``checked``,
  ``funds``, ``trade_window_as_of``, ``last_buy_on``, and
  ``last_sell_on`` (recent-trade dates match
  ``holdings/trade_window.py`` for that row's anchor).
  ``PUT /api/v1/portfolios/{id}/shopping_list/checks/`` saves one
  check. Purpose and assumptions are on :doc:`funds`.
  ``GET /api/v1/portfolios/{id}/drift/`` returns per-ticker
  ``template_weight``, ``planning_weight``, and ``holding_weight``
  from ``funds/drift.py``, with the same ticker rolled up across funds
  on the active portfolio version (summed planning budgets, portfolio-
  scope holding values). ``template_weight`` is ``null`` when a
  contributing fund has no ``FundTemplate`` link or when that ticker
  only appears on funds without templates. Weights are decimal strings
  (eight places). Pairwise fields are ``planning_vs_template``,
  ``holdings_vs_planning``, and ``holdings_vs_template``; optional
  breach booleans appear when ``absolute_band_pct`` is set (percent
  points converted to a weight band, for example ``5`` → ``0.05``).
  Optional ``basis`` is ``holdings_vs_planning`` (default),
  ``planning_vs_template``, or ``holdings_vs_template`` (echoed on
  the payload; all pairwise metrics are still returned). Optional
  ``as_of`` (``YYYY-MM-DD``) is echoed on the payload only; it does
  **not** select valuation prices — holdings always use live
  ``Ticker.current_price``, same as the shopping list (not a
  historical valuation date). For trade-window semantics of ``as_of``
  elsewhere, see optional ``as_of`` on ``fund_versions`` and
  ``shopping_list`` above (`holdings/trade_window.py`).
  v1 returns ``tickers`` only for symbols on an in-scope active
  fund allocation; brokerage positions with no allocation on the
  active portfolio version do not appear. Tickers with a missing or
  zero ``current_price`` stay in the rollup with zero holding value;
  the shopping list omits such symbols from ``items`` instead.
  Breach flags use strict ``abs(delta) > band`` when
  ``absolute_band_pct`` is set. Invalid ``basis``,
  ``absolute_band_pct``, or ``as_of`` is 400. Unauthenticated
  requests are 401. Another owner's portfolio is 404.
* ``portfolio_versions``, ``portfolio_weeks``, ``portfolio_months``,
  ``portfolio_quarters`` — list and retrieve.
  ``PortfolioVersionSerializer`` includes read-only ``committed_at``
  (``null`` while planning is open). Committed means
  ``committed_at is not None``. ``POST /api/v1/portfolio_versions/{id}/commit/``
  sets ``committed_at`` when that row is the portfolio's ``active_version``.
  The call is idempotent when already committed. Committing a non-active
  version is 400. While the active version is committed, planning writes
  return 400: ``fund_version_allocations`` PATCH and DELETE,
  ``fund_versions`` PATCH, ``apply_portfolio_share_action``,
  ``apply_version_actions``, ``allocate_from_positions``,
  ``reset_portfolio_to_value``, ``preview_version_actions``, and
  ``PUT /api/v1/portfolios/{id}/shopping_list/checks/``. Read routes,
  brokerage sync, performance sync, and ``create_new_versions`` are
  not blocked; the new active version starts with ``committed_at=null``.
  There is no uncommit API in v1. Pattern id ``portfolio-version-commit``.
  ``PortfolioVersionSerializer`` nests ``fund_versions`` through
  ``PortfolioFundVersionSerializer``. Those nested funds include
  shares, fund ``version_action``, start/end/position value, budget,
  and allocation value snapshots. They omit ``confidence_percentage``.
  Nested allocations are ``PortfolioAllocationValueSerializer``:
  ``ticker_symbol``, ``shares`` (fund allocation units for that ticker),
  ``position_shares`` (brokerage held share count, ``int`` sum of
  quantity), ``start_value``, ``end_value``, ``position_value``, and
  ``cost_basis``. They omit allocation ``version_action`` and
  ``modify_shares``. A client that needs editing fields or other
  fund-version allocation figures lists
  ``GET /api/v1/fund_versions/?portfolio_version=`` or retrieves one
  ``fund_versions/{id}/``.
  ``position_value`` on a fund or allocation is live holdings, even
  after the portfolio version has closed. A closed version's frozen
  fund value is ``end_value``. The same payload includes
  ``sale_revenue``, ``dividend_revenue``, ``start_cost_basis``,
  ``current_cost_basis``, ``cost_basis_change``, and
  ``value_change_ex_basis``. Those come from
  ``funds/portfolio/version_figures.py``. Sale revenue is
  account-wide closed-sale proceeds in the version window. Dividend
  revenue is account-wide dividend generations in that window. Cost
  basis is remaining purchase cost of this version's allocated
  tickers, matched by ``ticker_symbol``. An older allocation to a
  ticker that a reverse split or merger renamed is resolved through
  ``HoldingAccountSymbolRename``. Start cost is the day
  before ``started_at``. A closed version's current cost is through
  ``ended_at``. An open version uses the stored book. Both ends
  FIFO-replay synced Postgres actions, the same dollars as
  ``holdings.account.cost_basis_as_of``. They do not open uploaded
  statement or activity files. A statement filename that does not
  match ``statement-MMDDYYYY-...`` does not 500 this payload. Listing
  several versions loads one cost book per portfolio. Cost basis
  change is current cost minus start cost. Value change separate from
  cost basis is market-value change minus that cost-basis change.
  Rollover-day boundaries and the rest of the assumptions are on
  :doc:`funds`. Pattern id ``symbol-rename-mapping``.
  ``GET /api/v1/portfolio_versions/{id}/activity/`` returns structured
  brokerage ledger rows for that version's date window so the UI does not
  parse ``version_summary`` prose. Optional query ``fund`` (UUID of a
  ``Fund`` on this portfolio version) and ``ticker`` (case-insensitive
  symbol) narrow ``actions``, ``sales``, and ``generations`` in one
  response. Another owner's version returns 404. A ``fund`` value that is
  not a UUID, or a UUID that is not a fund on this portfolio version,
  returns 404 (same as unknown fund). The payload has
  ``portfolio_version_id``, ``active``, ``started_at``, ``ended_at``
  (aware datetimes from the model, ISO), ``window_start`` and
  ``window_end`` (inclusive **calendar** bounds used to filter rows,
  ``YYYY-MM-DD``). ``window_start`` is ``started_at.date()`` in the
  server timezone; it can differ from the calendar day shown in
  ``started_at`` when offsets cross midnight. Use ``window_*`` for row
  filtering; use ``started_at`` / ``ended_at`` for version metadata.

  Three arrays:

  * ``actions`` — trade blotter: synced ``HoldingAccountAction`` rows
    (``buy`` and ``sell``, including dividend reinvest buys). Each
    object has ``ticker``, ``date``, ``action``, ``quantity``,
    ``price``, ``notional``, and ``funds`` (``{id, name}`` for funds
    that allocated this ticker on this portfolio version).
  * ``sales`` — lot detail: FIFO ``HoldingAccountSale`` rows for the same
    window. Fields: ``ticker``, ``sale_date``, ``quantity``,
    ``sale_price``, ``proceeds``, ``purchase_date``, ``purchase_price``,
    ``realized_gain``, ``funds``. A disposal can appear both as an
    ``action`` with ``sell`` and as one or more ``sales`` lots; treat them
    as complementary views, not one additive proceeds total.
  * ``generations`` — cash events (dividends, cap gains, fees, etc.):
    ``ticker``, ``date``, ``event``, ``amount``, ``cost_basis``,
    ``funds``.

  Closed versions set ``window_end`` from ``ended_at.date()``. The active
  version uses ``django.utils.timezone.localdate()`` when ``ended_at`` is
  null. That cap differs from ``portfolio_version_report``, which has no
  upper bound while a version is still open. For a **closed** version,
  unfiltered ``actions`` and ``generations`` match
  ``portfolio_version_report`` for the same calendar window (fund ids
  are added on the activity payload). Inactive versions with no
  ``ended_at`` leave ``window_end`` null and apply no upper date filter.
  Implementation: ``funds/portfolio/version_activity.py``.

Tickers, from ``tickers/api.py``:

* ``GET /api/v1/tickers/{symbol}/candles/`` — authenticated read of
  aggregated candles and the last finished range. Query ``period`` is
  ``weekly``, ``monthly``, or ``quarterly`` (default ``weekly``).
  Query ``limit`` is the number of finished bars to return (default
  26, max 120). The payload includes ``symbol``, ``period``,
  ``limit``, ``bars``, ``break_levels``, and
  ``break_probabilities``. Each bar has ``date`` (the first stored
  session in that week, month, or quarter, matching
  ``tickers/luongo.py``), ``open``, ``high``, ``low``, ``close``, and
  ``complete``. Finished bars are ``complete: true``. The current
  unfinished bar, when one exists, is appended with
  ``complete: false`` and does not count against ``limit``.
  ``break_levels`` are the last finished bar's ``high`` and ``low``.
  ``break_probabilities`` are ``upside``, ``downside``, ``inside``,
  ``sample_count``, and ``available``, taken from
  ``tickers.break_note.range_reading``. The ``{symbol}`` path accepts
  dotted tickers such as ``BRK.B``, and lookup is case-insensitive.
  Unknown symbols are 404. Invalid ``period`` or ``limit`` is 400. A
  ticker with no stored daily bars returns 200 with empty ``bars``
  and unavailable probabilities. An Elasticsearch read failure is
  503. Repeat reads reuse a cached payload until
  ``refresh_daily_bars`` invalidates that ticker. Pattern id
  ``candle-read-cache``.

Holdings, from ``holdings/api.py``:

* ``holding_accounts`` — list, retrieve, create, update. Detail ``POST``:
  ``parse_positions`` (enqueues ``parse_and_sync_positions``) and
  ``update_tickers``.
* ``holding_account_documents`` — list, retrieve, create, update.
* ``holding_account_cash`` — list, retrieve, create, update.
* ``holding_account_positions`` — list and retrieve. Filter list with
  ``holding_account`` (UUID), ``portfolio`` (UUID on the account's
  portfolio), ``ticker`` (case-insensitive ``ticker_symbol``), and
  ``open=true`` (``quantity`` greater than zero). Nested ``GET`` routes:
  ``.../actions/``, ``.../sales/``, ``.../generations/``, and
  ``.../available_lots/`` (all paginated). ``actions`` returns buy/sell
  rows; ``sales`` returns FIFO lots; ``generations`` returns cash events;
  ``available_lots`` returns open buys with ``remaining_quantity``
  greater than zero. Each list orders by its date field, then ``id``.
  Another owner's position
  returns 404. ``cost_basis`` on retrieve is the value
  ``sync_positions`` stored on the position. As-of remaining cost is
  ``holdings.account.cost_basis_as_of``, which FIFO-replays stored
  actions and resolves a renamed ticker through
  ``HoldingAccountSymbolRename``. Serializers and views read Postgres.
  They do not reopen uploaded statement or activity files on the
  request.

Serializers are not a complete view of the models.
``FundSerializer`` includes ``portfolio_shares``, ``shares``,
``remaining_shares``, ``position_value``, ``budget``, and
``budget_delta``. Those are properties on ``Fund`` that read the active
``FundVersion`` (``remaining_shares`` is ``shares`` minus the sum of
allocation ``shares`` on that version, same as
``FundVersionSerializer``). They are not columns on ``Fund``.
Pattern id ``fund-serializer-version-properties``. Computed decimals
that can raise use ``safe_decimal`` (``SafeDecimalField``) in
``funds/serializers.py``. ``FundSerializer`` declares ``DecimalField``
for those four properties. Related ids in request bodies use
``RelatedIdField`` in ``api/fields.py``.

Purpose and assumptions
-----------------------

These are the claims the HTTP API relies on. Challenge them here if
the UI or the product meaning changes.

Candles and break probabilities
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

``GET /api/v1/tickers/{symbol}/candles/`` exists so the confidence UI
can draw the same finished range the admin already shows beside each
confidence field, without opening Django admin. It reuses
``load_daily_bars``, ``aggregate_bars``, ``completed_bars``, and
``range_reading``. It does not invent a second aggregation or a second
probability count.

* Tickers are global. Any authenticated user can read any stored
  symbol. The endpoint does not filter by portfolio ownership.
* ``period`` defaults to ``weekly`` because that is the cadence the
  Monday note treats as the actionable look. ``limit`` defaults to 26
  finished bars, about half a year of weeks, and refuses values above
  120 so one request cannot dump the full aggregated history.
* A bar's ``date`` is the first stored session in that period, the
  same date ``aggregate_bars`` writes. The unfinished period that
  contains today is included and marked ``complete: false``. Break
  levels and probabilities still come from the last finished bar.
* Probabilities are the ``range_reading`` shares as counted: how often
  the next finished bar closed above the range, below it, or inside
  it after the same setup. They are not conditioned on where the
  unfinished bar currently sits inside or outside that range. The
  open bar can still change high, low, and close, so it is not the
  setup.
* Quarterly samples are often thin. The payload still returns
  ``sample_count`` and the three shares when the setup has been seen
  at least once. ``available`` is false when history is too short or
  the setup has not been seen. The admin Monday note hides quarterly
  rates; this read path does not, so the UI can show the count.
* Missing Elasticsearch bars are an empty chart, not a missing
  ticker. An unknown symbol is 404. A store error is 503 so the
  client does not treat a failed read as a missing ticker or as a
  zero-probability range.
* Symbol lookup on the candles path, and the allocation ``ticker``
  filter, match without regard to case. Dotted symbols such as
  ``BRK.B`` are valid path segments.

Fund-version reads
^^^^^^^^^^^^^^^^^^

``GET /api/v1/fund_versions/{id}/`` and the matching list exist so the
confidence UI can draw one fund version, including live position
value, portfolio percentage, budget, and suggested portfolio shares.
Those figures walk sibling funds. The queryset therefore prefetches
them.

* ``position_value`` needs this version's allocations and the
  portfolio holding-account positions.
* ``position_percentage`` needs the live portfolio total:
  ``fund.portfolio.total_value``, which walks every fund's
  ``active_version``. ``PortfolioValue`` stays on the queryset for
  that walk. Dropping it without another prefetch of those live
  funds makes retrieve slower, because the serializer still reads
  the same properties.
* ``suggested_portfolio_shares`` and the other suggested-share
  fields walk ``portfolio_version.fund_versions``, each sibling's
  allocations, and each sibling's positions. Prefetching only the
  retrieved version leaves that walk as an N+1. The list and
  retrieve querysets prefetch those sibling versions with the same
  position paths the admin fund-version page already uses.
* A closed fund version still uses live portfolio totals for
  ``position_percentage`` and the linked portfolio version's fund
  versions for suggested shares. Both walks are prefetched.
* ``Portfolio.Prefetch.AvailableCash`` is included because
  ``total_value`` adds available cash. The response shape is
  unchanged.
* List uses the same queryset. Query count stays bounded as the
  page grows, instead of multiplying the N+1 by the number of
  versions.

Candle cache and invalidation
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

``cached_candle_chart`` is the candles read path. Pattern id
``candle-read-cache``.

* Daily bars are cached per ticker. Weekly, monthly, and quarterly
  reads for the same symbol share that load.
* The finished payload is cached per ticker, period, limit, and
  as-of date. The API as-of date is today, so a new calendar day
  misses yesterday's unfinished bar.
* ``refresh_daily_bars`` bumps a generation key after a successful
  store write, including the force rewrite after a split. The next
  candles read misses the old keys. ``query_daily`` and
  ``python manage.py refresh_daily_bars`` both use that path.
* Cached payloads expire after one hour even if invalidation is
  missed. Generation keys themselves do not expire.
* A cache read or write failure falls through to Elasticsearch and
  the same aggregation as before. A store error is still 503 and is
  not cached.
* The JSON shape is unchanged: ``symbol``, ``period``, ``limit``,
  ``bars``, ``break_levels``, and ``break_probabilities``.
* Tests use a locmem ``candles`` cache alias. Compose and deploy
  store that alias in Redis. The default cache stays the RQ Redis
  cache.

Confidence writes
^^^^^^^^^^^^^^^^^

* ``weekly_confidence``, ``monthly_confidence``, and
  ``quarterly_confidence`` are percentages. The serializer rejects
  values below 0 or above 100 with 400. The columns stay
  ``PositiveIntegerField``; this change does not add a database
  check constraint or a migration.
* A closed fund version (``active=False``) is a historical snapshot.
  ``PATCH`` and ``PUT`` on its allocations return 400. ``DELETE`` on
  its allocations also returns 400. Reads still work, including
  confidence history.

Removing a position
^^^^^^^^^^^^^^^^^^^

``DELETE /api/v1/fund_version_allocations/{id}/`` exists so the UI can
drop a ticker from an active fund version without opening Django
admin. The row is the allocation. The brokerage holding stays on the
holding account.

* The queryset already filters ``version__fund__owner=request.user``.
  Another user's allocation is 404, the same as ``PATCH``.
* A closed fund version is a historical snapshot. ``DELETE`` returns
  400 with ``Cannot delete an allocation on a closed fund version.``
  The closed-version guard is ``version.active``, matching ``PATCH``
  and ``PUT``.
* Deleting the allocation does not change ``FundVersion.shares`` or
  ``portfolio_shares``. It does not place a brokerage order, and it
  does not rewrite the remaining allocations' ``shares``.
* ``remaining_shares`` is ``fund_version.shares`` minus the sum of
  allocation ``shares``. Removing the row takes that row's ``shares``
  out of the sum, so those shares return to the unallocated pool
  and stay there until a later apply or allocate rewrite.
* ``apply_version_actions`` hands the unallocated pool to remaining
  ``FLOAT`` rows, in proportion to position value. If every remaining
  allocation is an explicit action, the pool stays unallocated until
  a later apply or an ``allocate_from_positions`` rewrite.
* ``create_new_versions`` copies the allocations that still exist.
  A ticker removed from the active version is absent from the next
  version.
* Fund ``position_value``, cost basis, and confidence walk the
  remaining allocations. The removed ticker drops out of those live
  figures even while the brokerage account still holds it.

Version-action preview
^^^^^^^^^^^^^^^^^^^^^^

``POST /api/v1/fund_versions/{id}/preview_version_actions/`` exists so
the version page can show the budget and budget gap that
``apply_version_actions`` would write, including the knock-on change
to every ``FLOAT`` row, without copying that math into the client.

* Preview calls ``apply_version_actions`` inside a savepoint and
  always rolls that savepoint back. The projected figures are read
  from the same model properties apply would leave behind:
  ``FundVersion.budget``, ``FundVersion.budget_delta``,
  ``FundVersionAllocation.budget``,
  ``FundVersionAllocation.budget_delta``, and
  ``FundVersionAllocation.budget_delta_shares``.
* Apply does not place the brokerage order. Projected
  ``budget_delta`` is the new budget minus live ``position_value``.
  Position size stays the current book.
* Preview runs ``apply_version_actions`` only. It does not run
  ``apply_portfolio_share_action``, so a saved fund-level ``ADD`` or
  ``REMOVE`` is not part of this projection.
* An omitted ``allocations`` list, or an empty body, previews the
  saved plan. A listed row overlays ``version_action`` and/or
  ``modify_shares`` for that request only. Those proposed values are
  not written.
* A closed fund version is a historical snapshot. Preview returns
  400 with ``Cannot preview version actions on a closed fund
  version.`` Allocation updates, fund version PATCH, and the apply
  detail ``POST`` actions return 400 with the same ``active`` guard.
* Owner scoping matches the rest of ``fund_versions``. Another
  owner's id is 404.
* The same apply failures are 400: a missing portfolio version, or a
  portfolio share value of zero.
* Allocation ``id`` values must belong to this fund version, be
  unique in the body, and name a real allocation action. An unknown
  id, a duplicate id, or a row with neither ``version_action`` nor
  ``modify_shares`` is 400.

Shopping list
^^^^^^^^^^^^^

``GET /api/v1/portfolios/{id}/shopping_list/`` exists so the UI can
show the whole-share buys and sells that would move current holdings
toward the active allocation budgets, without opening Django admin
and without placing the brokerage orders.
``PUT /api/v1/portfolios/{id}/shopping_list/checks/`` exists so the
UI can save which of those rows the owner has marked done.

* The queryset is owner-scoped. Another user's portfolio is 404.
  The view sets ``IsAuthenticated``.
* ``threshold`` defaults to 200. The value must be a finite
  non-negative decimal. A blank query uses the default. A negative
  or non-numeric value is 400.
* The calculation reads the portfolio's active version and each
  fund's active version. A fund version is used only when its
  ``portfolio_version`` is that current portfolio version. A null
  or older ``portfolio_version`` is left out. No active portfolio
  version, or no in-scope active fund versions, returns 200 with
  empty ``items``, empty ``skipped_no_price``, and zero totals.
* Only tickers on an active ``FundVersionAllocation`` are listed.
  Held brokerage tickers with no active allocation stay off the
  list.
* Budgets for the same ticker are summed across funds because those
  funds share one portfolio holding. ``held_quantity`` is the raw
  quantity sum, not ``int``-truncated ``position_shares``.
* A missing or non-positive ``current_price`` skips the ticker into
  ``skipped_no_price`` with ``reason`` ``missing_price``.
* Sells come before buys so sale proceeds are listed before the
  purchases that spend them. Within a side, larger
  ``estimated_amount`` comes first, then ticker ascending.
* Whole shares round toward zero. A sell is clamped to
  ``int(held_quantity)`` so the position cannot go negative.
  Fractional dust below one share is omitted.
* A gap smaller than ``threshold`` is omitted, except a close-out:
  every active allocation for that ticker is at zero budget and
  shares are still held. Close-out bypasses the threshold and sells
  the whole-share holding.
* ``checked`` is joined from ``ShoppingListCheck`` rows on the
  active portfolio version. Matching ``(ticker, side)`` rows with
  ``checked=True`` are ``true``. Other items are ``false``. The
  join is one query for that version.
* Money strings use two decimal places. ``held_quantity`` uses eight
  decimal places. The loader prefetches active allocations, tickers,
  and holding-account positions so the walk does not N+1.

Saved checks
^^^^^^^^^^^^

``PUT /api/v1/portfolios/{id}/shopping_list/checks/`` writes one
``ShoppingListCheck``. The body is ``portfolio_version``, ``ticker``,
``side``, and ``checked``. A successful write returns 200 with those
fields and ``checked_at``.

* The queryset is owner-scoped. Another user's portfolio is 404.
  The view sets ``IsAuthenticated``.
* ``portfolio_version`` must be the portfolio's current
  ``active_version``. A missing, invalid, or non-active version is
  400. Checks are for the live list. A closed version is a
  historical snapshot, and a new active version starts unchecked
  because rows are keyed on ``portfolio_version``.
* ``side`` must be ``SELL`` or ``BUY``. Any other value is 400.
* ``ticker`` must name a known ``Ticker``, matched
  case-insensitively. A missing or unknown ticker is 400.
* ``checked`` must be a JSON boolean. A missing or non-boolean
  value is 400.
* The write uses ``update_or_create`` on
  ``(portfolio_version, ticker, side)``. ``checked=True`` sets
  ``checked_at`` to now. ``checked=False`` returns
  ``checked_at: null``.
* Keying on ticker and side, not share count, keeps a check while
  price or quantity drift leaves the ticker on the same side. A
  flip from SELL to BUY, or the reverse, does not carry the check.

Confidence history
^^^^^^^^^^^^^^^^^^

* ``GET /api/v1/fund_version_allocations/?fund=&ticker=`` exists so
  the UI can plot how confidence moved across versions without
  listing ``fund_versions``. That list walks holding-account
  ``PositionValue`` prefetch and is the slow path.
* History rows omit live position, budget, and suggested-share
  fields. They add ``version_active``, ``portfolio_version``,
  ``started_at``, and ``ended_at`` from the linked portfolio version.
* Ordering is chronological by portfolio-version ``started_at``, then
  fund-version ``created_at``, then allocation ``created_at``.
* ``?version=`` without ``fund`` or ``ticker`` keeps the previous
  serializer, prefetch, and ``-shares`` order.
* History listing stays owner-scoped. A second user querying
  ``?fund=`` for another owner's fund receives an empty list.
