---
schema: 1
id: split-adjusted-daily-bars
title: Incremental daily bars miss a later split adjustment
non_obvious: true
areas:
  - tickers/tickers.py
  - tickers/management/commands/refresh_daily_bars.py
  - docs/tickers.rst
---

## Pattern

This pattern is non-obvious. `TickerDailyStore.query()` with `force=False` re-fetches from `latest.date` onward and leaves older Elasticsearch bars untouched. `yfinance` `history()` defaults to `auto_adjust=True`, so those older bars keep the prices stored before a split while bars from the overlap date onward are rewritten in post-split units. `query_daily` therefore compares the stored overlap close with the rewritten close. A completed session, dated before the New York trading date, whose close moved by more than 1% triggers `query(force=True)` so every stored bar id is overwritten. Overlap comparison does not see a split after later incremental refreshes have already moved `latest.date` past the split. Those tickers need a one-time `refresh_daily_bars --force`. The purpose and assumptions are in `docs/tickers.rst`.

## Seen in

`tickers/tickers.py` `refresh_daily_bars` and `query_daily`. `python manage.py refresh_daily_bars --force` is the production backfill. Candle charts and break readings read the stored bars. A successful refresh also invalidates the candles cache. Pattern id `candle-read-cache`.
