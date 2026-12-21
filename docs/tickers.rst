Tickers and prices
==================

``Ticker`` is one row per symbol. The primary key is ``symbol``, max 10
characters. ``HoldingAccountPosition.ticker_symbol`` and aliases allow 16.
``current_price`` on ``Ticker`` is a denormalized copy of the latest
close.

``Ticker.daily`` and ``Ticker.info`` read ``funance_data``
(``TickerDailyStore``, ``TickerInfoStore``). Those indices are created by
``./index.py``, which does not start Django. Django copies Elasticsearch
settings into ``funance_data`` only after settings load. The package
lives in the ``subs/SudoVim/funance-data`` submodule. Compose starts
Elasticsearch 8.13.0 with ``xpack.security.enabled=false`` so
``http://elastic:9200`` answers after a fresh pull. Pattern id
``elasticsearch-http``.

Jobs in ``tickers/tickers.py``:

* ``query_info`` on ``low``. Skips the info query when today's info is
  already stored.
* ``query_daily`` on ``low``. Calls ``refresh_daily_bars``, then schedules
  ``update_price`` on ``default`` about five seconds later.
* ``update_price`` on ``default``. Writes ``current_price`` from the
  latest daily close, or ``Decimal("0")`` when no daily bar exists.

``TickerAdmin.change_actions`` is ``query_latest``, which enqueues
``query_info`` and ``query_daily``. Holding-account and portfolio
``update_tickers`` enqueue the same pair. See :doc:`holdings` and
:doc:`portfolio`.

``python manage.py refresh_daily_bars`` runs that same daily refresh for
every ticker, or for ``--symbol`` values. ``--force`` rewrites each
ticker's full stored history. After this split-detection change is
deployed, run ``refresh_daily_bars --force`` once so tickers that already
split, such as DXJ after its 3-for-1 split on 2026-10-09, rewrite older
bars in current split-adjusted units.

``tickers/break_note.py`` reads the last finished week, month, and
quarter from the stored daily bars. The range is that finished bar's
high and low. Beside each confidence field the admin shows the share of
following bars that closed above the range, the top of the range and
its distance from the current price, the share that closed below the
range, the bottom of the range and its distance from the current price,
and the share that closed inside the range. Those shares are the setup
counts in ``tickers/luongo.py``. They do not change confidence. See
:doc:`funds`.

``GET /api/v1/tickers/{symbol}/candles/`` returns the same finished
range and those shares, plus recent aggregated bars, for the
confidence UI. Repeat reads reuse cached daily bars and payloads
until ``refresh_daily_bars`` invalidates that ticker. Pattern id
``candle-read-cache``. See :doc:`api`.

Purpose and assumptions
-----------------------

These are the claims the daily-bar refresh relies on. Challenge them
here if Yahoo's adjustment rules or the stored-bar contract change.

``TickerDailyStore.query()`` writes one Elasticsearch document per
session, keyed ``{symbol}-{date}``. ``force=False`` and an existing
latest bar set ``from_date`` to ``latest.date``. ``force=True`` starts
about ten years back. ``history(start=from_date, end=today)`` is
inclusive of ``from_date``. The incremental path therefore re-fetches
the latest stored session and leaves earlier bar ids unchanged.

``yfinance`` ``Ticker.history()`` defaults to ``auto_adjust=True``.
Open, high, low, and close are adjusted for splits and dividends.
Yahoo's unadjusted chart series is already split-adjusted; the default
also applies dividend adjustment. A bar stored before a split keeps
the pre-split adjusted price until that document id is overwritten.

``refresh_daily_bars`` exists so an incremental refresh can notice that
rewrite. Pattern id ``split-adjusted-daily-bars``. It reads the latest
stored bar, saves that session's close, runs the incremental query,
re-reads the same session, and compares the two closes. A relative
move greater than 1% on a completed session is treated as a split or
other full-history adjustment, and the store is queried again with
``force=True``. Older bars are then overwritten in the current units.
``query_daily`` uses this path. ``force=True`` skips detection and
rewrites history once.

Assumptions:

* The overlap session is re-fetched on every incremental query. If
  Yahoo omits that date, the stored close stays put, the comparison
  sees no move, and the refresh stays incremental.
* A 1% relative tolerance ignores ordinary dividend adjustments and
  small revisions of a completed close. A 3-for-1 split moves the
  overlap close by about 67%. A reverse split raises it. Either
  direction exceeds 1%.
* A dividend or other adjustment of 1% or less does not rewrite older
  bars. Those older bars can sit a fraction away from a later
  dividend-adjusted series until a later split or a ``--force``
  backfill.
* Comparison runs only when the overlap date is before the New York
  trading date (``America/New_York``). That session's stored close can
  still move with the market, and that move is not a split. A container
  clock in UTC is not the trading date.
* A missing, non-finite, or non-positive close is not a split. ``NaN``
  and infinities are treated as missing so the comparison does not
  raise.
* No stored bars means there is no overlap. The first query already
  writes current adjusted history.
* ``force=True`` already rewrites history, so detection does not run.
* Elasticsearch or Yahoo errors propagate. A failed force rewrite
  after the incremental write can leave the overlap bar in new units
  and older bars in old units. The next incremental refresh then sees
  a matching overlap close. Repair that ticker with
  ``refresh_daily_bars --force``.
* Overlap comparison sees a split only while ``latest.date`` is still
  a session stored before the split, or that session's close has not
  yet been rewritten. After later incremental refreshes, the latest
  stored close is already post-split and matches Yahoo. Older bars
  can still be pre-split. DXJ after 2026-10-09 is that case until the
  one-time ``--force`` backfill runs.
* ``refresh_daily_bars`` then ``update_price`` keeps ``current_price``
  on the rewritten latest close. Candle charts and break readings
  read the stored daily bars. They do not adjust for splits
  themselves.
* The management command walks tickers in symbol order, continues
  after a single ticker error, and exits non-zero if any ticker
  failed. ``--symbol`` may be repeated. An unknown symbol is an
  error.
