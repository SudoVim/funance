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

The ticker change page shows the Monday break note for the last finished
week, month, and quarter. ``tickers/break_note.py`` builds that note from
the stored daily bars. Weekly and monthly rows show the setup beside the
ticker's own base rate. A look is suggested only for a weekly setup seen
at least 30 times whose upside or downside differs from the base rate by
at least 10 percentage points. A quarterly row shows the count. The note
does not change confidence. The same note is on the fund version and
allocation change pages. See :doc:`funds`.
