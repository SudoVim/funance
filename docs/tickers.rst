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
lives in the ``subs/SudoVim/funance-data`` submodule.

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
