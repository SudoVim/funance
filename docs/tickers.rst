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
* ``query_daily`` on ``low``. Queries daily bars, then schedules
  ``update_price`` on ``default`` about five seconds later.
* ``update_price`` on ``default``. Writes ``current_price`` from the
  latest daily close, or ``Decimal("0")`` when no daily bar exists.

``TickerAdmin.change_actions`` is ``query_latest``, which enqueues
``query_info`` and ``query_daily``. Holding-account and portfolio
``update_tickers`` enqueue the same pair. See :doc:`holdings` and
:doc:`portfolio`.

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
confidence UI. See :doc:`api`.
