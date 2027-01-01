Funds and versions
==================

A ``Fund`` belongs to a ``Portfolio`` and points at an ``active_version``.
Versions form a parent chain. ``Fund``, ``FundVersion``, and
``FundVersionAllocation`` live in ``funds/models.py``. Portfolio models
are re-exported from that module with ``import *`` out of
``funds/portfolio/models.py``. ``funds/portfolio/`` is not its own Django
app.

Shares
------

These fields are allocation units. Brokerage size is
``HoldingAccountPosition.quantity``. Pattern id
``shares-are-allocation-units``.

* ``FundVersion.shares`` is the pool available to allocate. Default 1000.
* ``FundVersion.portfolio_shares`` is how many portfolio shares this fund
  version holds. Default 1000.
* ``FundVersionAllocation.shares`` is the portion of the fund assigned to
  one ticker. Default 0.
* ``Portfolio.shares`` and ``PortfolioVersion.shares`` default to 10000.
  See :doc:`portfolio`.

``FundSerializer`` exposes ``shares``, ``remaining_shares``,
``portfolio_shares``, and related figures through properties on ``Fund``
that read the active version. They are not columns on ``Fund``.
Pattern id ``fund-serializer-version-properties``. See :doc:`api`.

On ``GET /api/v1/portfolio_versions``, nested allocations use
``PortfolioAllocationValueSerializer``, which includes
``FundVersionAllocation.shares`` (fund allocation units) and
``position_shares`` (brokerage held quantity) so dashboards can show
allocation and held counts without loading full ``fund_versions``
payloads. Retrieve a ``fund_version`` when confidence, actions, or
other allocation fields are needed.

Confidence
----------

Confidence is live. Each allocation has ``weekly_confidence``,
``monthly_confidence``, and ``quarterly_confidence``. ``funds/confidence.py``
rolls those into suggested portfolio-share changes
(``confidence_shift_percentage``). Do not treat that figure as interest.
Interest from sales is written by performance sync. See :doc:`portfolio`.

On the fund version change page, each allocation shows a range reading
beside weekly, monthly, and quarterly confidence. The cell lists the
chance of closing above the finished range, the top of the range with
its dollar and percent distance from the current price, the chance of
closing below the range, the bottom of the range with the same
distance, and the chance of closing inside the range. The allocation
change page shows the same readings next to those confidence fields.
The reading does not write the confidence integers. See :doc:`tickers`.
The API write path accepts those three integers only from 0 through
100, and rejects updates and deletes on a closed fund version.
``DELETE /api/v1/fund_version_allocations/{id}/`` removes the
allocation and returns that row's fund ``shares`` to the unallocated
pool. History across versions is
``GET /api/v1/fund_version_allocations/?fund=&ticker=``.
See :doc:`api`.

Version actions
---------------

``funds/version_actions.py`` applies the chosen action.
``apply_portfolio_share_action`` changes ``portfolio_shares`` on the fund
version and does not apply allocation actions. ``FundVersion.VersionAction``
is ``FLOAT``, ``HOLD``, ``ADD``, ``HOLD_AND_ADD``, ``REMOVE``, or
``HOLD_AND_REMOVE``. ``HOLD`` and the ``HOLD_AND_*`` cases call
``reset_portfolio_to_value`` first. ``FLOAT`` and an empty
``version_action`` return without changing ``portfolio_shares``.

``apply_version_actions`` then applies each allocation.
``FundVersionAllocation.VersionAction`` is ``FLOAT``, ``HOLD``,
``SELL_REALLOCATE_SHARES``, ``SELL_REMOVE_SHARES``, or ``BUY``.
Those names are not the fund names ``HOLD_AND_ADD`` and
``HOLD_AND_REMOVE``. Fund ``modify_shares`` counts portfolio
allocation units. Allocation ``modify_shares`` counts brokerage
shares.

Its first loop also changes ``portfolio_shares`` for
``SELL_REMOVE_SHARES`` and ``BUY``, including when the fund action
is ``HOLD``. ``SELL_REALLOCATE_SHARES`` is the planned sale that
keeps the proceeds in the fund. Apply rewrites that allocation's
``shares`` and does not change ``portfolio_shares``. Apply does
not place the brokerage order. Pattern id
``sell-remove-changes-portfolio-shares``. See :doc:`sale-review`.

The React version page reads a fund ``HOLD`` plus a position
``BUY`` or ``SELL_REMOVE_SHARES`` as a remaining portfolio-share
change. That page is in ``~/projects/funance-ui``. The living note
is ``docs/portfolio-version-view.md`` in that repo.

Call sites:

* Admin, on ``FundVersionAdmin``: ``allocate_from_positions``,
  ``reset_portfolio_to_value``, ``apply_portfolio_share_action``,
  ``apply_version_actions``.
* API, on ``FundVersionViewSet``: the same four names as ``POST`` detail
  actions, plus ``preview_version_actions``. Preview runs
  ``apply_version_actions`` in a rolled-back savepoint and returns the
  projected fund and allocation budget figures. See :doc:`api`.
  ``allocate_from_positions`` calls
  ``funds.funds.allocate_from_position``.

``funds.funds.activate`` marks one ``FundVersion`` active. New fund
versions are created from ``create_new_versions`` on the portfolio, which
calls ``create_new_version`` for each fund that already has an active
version. See :doc:`portfolio`.

Prefetch classes are ``FundPrefetch``, ``FundVersionPrefetch``, and
``FuncVersionAllocationPrefetch``. The last name is the misspelling
described in :doc:`conventions`.

Portfolio version figures
-------------------------

``funds/portfolio/version_figures.py`` computes
``sale_revenue``, ``dividend_revenue``, ``start_cost_basis``,
``current_cost_basis``, ``cost_basis_change``, and
``value_change_ex_basis`` for one ``PortfolioVersion``. The portfolio
version serializer and ``portfolio_version_report`` return those
fields. Pattern id ``version-cost-basis-as-of``. Challenge the claims
below if the product meaning changes.

Purpose
^^^^^^^

These figures describe cash that left or arrived during the version,
and how remaining purchase cost of the version's allocated tickers
moved, so a reader can separate market-value change from money put in
or taken out.

* ``sale_revenue`` is closed-sale proceeds: ``quantity * sale_price``
  of ``HoldingAccountSale`` rows in the version window.
* ``dividend_revenue`` is ``HoldingAccountGeneration`` amounts whose
  event is ``dividend`` in that window. Interest, cap gains, fees, and
  the other generation events are not this figure.
* ``start_cost_basis`` is remaining FIFO purchase cost of the
  version's allocated tickers on the day before ``started_at``.
* ``current_cost_basis`` is that same remaining cost at the version's
  current end.
* ``cost_basis_change`` is ``current_cost_basis`` minus
  ``start_cost_basis``.
* ``value_change_ex_basis`` is market-value change
  (``current_value - start_value``) minus ``cost_basis_change``.

Assumptions
^^^^^^^^^^^

Scope:

* Sale revenue and dividend revenue are account-wide. They sum every
  matching sale or dividend on the portfolio's holding accounts in
  the window, including tickers that this version does not allocate.
* Cost basis is limited to tickers allocated on this version's fund
  versions. A ticker held in the account and not allocated is left
  out. If two funds allocate the same ticker, that ticker's remaining
  cost is counted once for each of those funds, matching
  ``FundVersion.cost_basis``.
* Positions are matched by ``HoldingAccountPosition.ticker_symbol``
  and the allocation ticker. A row whose ``ticker`` foreign key is
  still null still counts. Live ``FundVersion.cost_basis`` skips that
  row. Open-version ``current_cost_basis`` uses the same
  ``ticker_symbol`` match as ``start_cost_basis``.
* An older version can still allocate a ticker that a later reverse
  split or merger renamed. Cost then follows
  ``HoldingAccountSymbolRename`` to the live position. A chain such
  as ``A`` to ``B`` to ``C`` is followed, and a cycle stops. If the
  version allocates both the old and new ticker, the live position is
  counted once. Pattern id ``symbol-rename-mapping``.

Rollover-day boundaries:

* The version window is inclusive of the ``started_at`` date and the
  ``ended_at`` date.
* ``create_new_versions`` writes one timestamp onto the previous
  version's ``ended_at`` and the new version's ``started_at``. A sale
  or dividend on that calendar day is inside both versions' windows.
* ``start_cost_basis`` uses the day before ``started_at``, so trades
  on the start day are not in start cost. A closed version's
  ``current_cost_basis`` includes trades on the ``ended_at`` day.
  The previous version's end cost and the next version's start cost
  can therefore differ by start-day trades.
* An open version (``active=True``) uses the stored book for
  ``current_cost_basis``, including actions after ``started_at``. A
  closed version (``active=False``) uses ``ended_at``.

Postgres rows:

* Remaining cost FIFO-replays synced ``HoldingAccountAction`` rows.
  It is the same dollars as ``holdings.account.cost_basis_as_of`` for
  those allocated symbols. Serializers and views do not open
  ``HoldingAccountDocument`` files on the request.
* Those figures can trust Postgres only after
  ``parse_and_sync_positions`` has written the latest documents.
  After a split or distribution, stored quantities are current-unit
  quantities. Remaining dollar cost is what a split leaves unchanged.
  After a rename, that same one-time ``parse_positions`` resync also
  writes the ``HoldingAccountSymbolRename`` rows those older
  allocations need.
* ``GET /api/v1/portfolio_versions`` loads one cost book per
  portfolio for the page, so listing several versions does not
  rebuild that book per row.
* A statement filename that does not match
  ``statement-MMDDYYYY-...`` does not 500 the portfolio version
  payload. As-of cost still FIFO-replays stored actions.
* A statement opening buy is dated on the statement day and stands
  for shares already held then. An as-of date before the statement
  still includes those opening buys.
* ``start_cost_basis`` is null when ``started_at`` is null.
  ``cost_basis_change`` and ``value_change_ex_basis`` are null when
  start cost or ``start_value`` is missing.

Shopping list
-------------

``funds/shopping_list.py`` builds the brokerage shopping list for one
portfolio. ``GET /api/v1/portfolios/{id}/shopping_list/`` returns that
payload. ``PUT /api/v1/portfolios/{id}/shopping_list/checks/`` stores
whether a ticker and side are checked. The list is a read of live
budgets and holdings. It does not place orders, and it does not write
version actions. Challenge the claims below if the product meaning
changes.

Purpose
^^^^^^^

The owner rebalances brokerage holdings toward the dollar budgets on
the active fund versions. Each row is one ticker: sell first when the
holding is worth more than the summed target, buy when it is worth
less. Whole shares keep the list tradable. A close-out sells a name
whose active allocations are all at zero budget even when the leftover
value is small.

Assumptions
^^^^^^^^^^^

Scope:

* The list reads ``Portfolio.active_version`` and each fund's
  ``Fund.active_version``. A missing portfolio version, or no active
  fund versions, is an empty list with zero totals.
* A fund's ``active_version`` is in scope only when its
  ``portfolio_version`` is the portfolio's current
  ``active_version``. A fund version whose ``portfolio_version`` is
  null, or that still points at an older portfolio version, is left
  out. Including it would treat a missing link as a zero budget and
  could emit a close-out or a stale-budget trade.
* Only tickers that appear on at least one active
  ``FundVersionAllocation`` are candidates. A brokerage holding with
  no active allocation is left out, including a leftover name the
  owner still holds.
* ``target_budget`` is the sum of ``FundVersionAllocation.budget``
  across those active allocations for the ticker. Two funds that
  both allocate AAPL share one brokerage position, so their budgets
  add and the held shares are counted once. The ``funds`` array
  names each contributing fund and that fund's own budget, sorted
  by fund name.
* ``held_quantity`` is the raw ``Decimal`` sum of
  ``HoldingAccountPosition.quantity`` across the portfolio's holding
  accounts. A position with a ``ticker`` foreign key is matched by
  ``Ticker.symbol``, the same key as the allocation. The brokerage
  ``ticker_symbol`` can be a different string, as with ``PBRA`` linked
  to ``PBR-A`` and ``BTC`` linked to ``BTC-USD``. A position whose
  ``ticker`` foreign key is still null is matched by ``ticker_symbol``.
  The quantity is the raw sum, including fractions. ``position_shares``
  truncates that quantity to an integer.
* ``current_price`` is ``Ticker.current_price``. A missing price, or
  a price less than or equal to zero, skips the ticker and records
  ``missing_price``. The list does not invent a price.

Trade size:

* ``current_value`` is ``held_quantity * current_price``.
  ``budget_delta`` is ``target_budget - current_value``. A positive
  gap is a buy. A negative gap is a sell.
* Whole shares round toward zero: ``int(...)`` of the share count.
  A buy of 2.9 shares becomes 2, so the estimated spend stays at or
  under the gap. A sell uses the same truncation, then clamps to
  ``int(held_quantity)`` so the suggested sale cannot exceed the
  shares held and cannot drive the position negative. Fractional
  dust below one whole share produces no row.
* A normal rebalance is omitted when ``abs(budget_delta)`` is below
  the request ``threshold`` (default 200). The default keeps small
  drift off the list.
* Close-out is ``target_budget == 0`` and ``held_quantity > 0``:
  every active allocation for that ticker is at zero budget, and
  shares are still held. Close-out bypasses the threshold so a
  leftover stub still appears. It sells ``int(held_quantity)`` whole
  shares. A close-out of fractional dust below one share is omitted.
* Sells are listed before buys so cash from sales is visible before
  the buys that spend it. Within each side, rows sort by
  ``estimated_amount`` descending, then by ticker ascending.
* ``checked`` is joined from ``ShoppingListCheck`` rows on the
  active portfolio version. A matching ``(ticker, side)`` with
  ``checked=True`` is ``true``. Every other row is ``false``.
* ``trade_window_days`` is 30. Each item includes ``last_buy_on`` and
  ``last_sell_on`` (``YYYY-MM-DD`` or null) from ``holdings.trade_window``
  for linked brokerage accounts. The backward window anchor
  ``trade_window_as_of`` is the request ``as_of`` (default
  ``timezone.localdate()``) on buy rows and the Monday sale session
  derived from that anchor on sell rows, matching fund-version planned
  sell wash hints. At most two ``PortfolioTradeWindowIndex`` loads run
  per request (buy and sell anchors); when ``as_of`` is already the sale
  session Monday, sell and buy rows share one index. The shopping-list
  API tests in ``funds/test_shopping_list.py`` pin measured query ceilings
  (13 with one index, 16 with two) and assert ticker count does not
  change query count within each case. Pattern id
  ``trade-window-recent-trades``.
* Money fields in the payload are quantized to two decimal places.
  ``held_quantity`` is the quantity quantized to eight decimal
  places.

Saved checks
^^^^^^^^^^^^

``ShoppingListCheck`` stores whether the owner has marked one
shopping-list row done. The write path is
``PUT /api/v1/portfolios/{id}/shopping_list/checks/``. The row is
keyed on ``(portfolio_version, ticker, side)``.

Purpose:

* The owner works the list over more than one sitting. A check
  records that a ticker's current BUY or SELL row has been handled.
* Keying on ``(portfolio_version, ticker, side)`` keeps the check
  while price or share counts drift and the ticker stays on the
  same side. The suggested share count is not part of the key.
* A ticker that flips from SELL to BUY, or from BUY to SELL, is a
  different row. The old side's check does not apply to the new
  side.
* Checks belong to one ``PortfolioVersion``. A new active version
  starts with no checks, so last week's marks do not carry into
  the next rebalance. Old rows stay on the closed version.

Assumptions:

* The write accepts only the portfolio's current
  ``active_version``. A missing, unknown, or non-active
  ``portfolio_version`` is 400. A closed version is a historical
  snapshot; the live list is the active one.
* When the active portfolio version has ``committed_at`` set,
  ``PUT .../shopping_list/checks/`` is 400. Pattern id
  ``portfolio-version-commit``.
* ``side`` is ``SELL`` or ``BUY``, matching the GET payload.
  ``ticker`` is a known ``Ticker.symbol``, matched
  case-insensitively. ``checked`` is a JSON boolean.
* ``update_or_create`` writes one row per
  ``(portfolio_version, ticker, side)``. ``checked=True`` sets
  ``checked_at`` to now. ``checked=False`` clears ``checked_at``.
* GET loads ``checked=True`` rows for the active version in one
  query and joins them onto the computed items.
