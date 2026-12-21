---
schema: 1
id: candle-read-cache
title: Candle reads reuse cached daily bars until refresh
non_obvious: true
areas:
  - tickers/candles.py
  - tickers/candle_cache.py
  - tickers/tickers.py
  - tickers/api.py
  - docs/api.rst
---

## Pattern

This pattern is non-obvious. `GET /api/v1/tickers/{symbol}/candles/` used to call `load_daily_bars` and recompute aggregation plus `range_reading` on every request. The confidence page asks for weekly, monthly, and quarterly candles once per position, so that cost multiplied. The API now reads through `cached_candle_chart`. Daily bars are cached per ticker, and the finished payload is cached per ticker, period, limit, and as-of date. `refresh_daily_bars` bumps a generation key so the next read misses. A cache outage falls through to a live Elasticsearch read. Store errors are not cached. The purpose and assumptions are in `docs/api.rst`.

## Seen in

`tickers/api.py` `candles`. `tickers/candles.py` `cached_candle_chart` and `load_cached_daily_bars`. `tickers/candle_cache.py` generation keys. `tickers/tickers.py` `refresh_daily_bars` invalidates after a successful store write.
