# Heimdall

A quant portfolio management terminal: build strategies with an alpha layer on top of a
beta (broad market index) layer, backtest them fast, and see the same code path run live.

Named for the Norse watchman who sees across all realms — the goal here is full visibility
into a strategy, both **ex ante** (forecasted risk/exposures before the fact) and **ex post**
(realized performance attribution after the fact).

## Why

Most backtesting tools either fake speed by ignoring realistic execution timing, or bolt
analytics on as an afterthought. Heimdall is built around a few constraints instead:

- **No lookahead by construction.** Norgate provides EOD data only. A signal computed on the
  close of day *N* can only act at the close (MOC/auction) of day *N+1*. This is enforced in
  the engine, not just documented as a convention.
- **Alpha is measured against beta, always.** Every strategy return stream is decomposed
  against its benchmark: active return, tracking error, information ratio, hit rate,
  drawdown-relative-to-benchmark — not just standalone Sharpe/CAGR.
- **One code path, backtest and live.** A strategy is a function from data → target weights.
  Backtest and live execution are swappable adapters underneath that same function, not two
  separate implementations that can drift apart.

## Architecture (initial framing)

```
backend/
  app/
    data/       # Norgate data adapter, JMTL index-series adapter, unified feed interface
    engine/     # Backtest core: rebalancing, leverage/roll logic (blended from JMTL), no-lookahead guarantees
    analytics/  # Ex ante (risk model, forecasted exposures) and ex post (realized IR, attribution) analytics
    live/       # Live execution adapters, sharing the strategy interface with the backtest engine
    api/        # FastAPI routes exposed to the frontend
    core/       # Config, settings
frontend/       # Next.js terminal UI
```

## Data & engine blend

- **Norgate Data** (`norgatedata` Python library) is the canonical EOD price/fundamentals/index
  constituent feed.
- **JMTL index series** contributes the index-construction "brains" — leverage handling, roll
  logic, rebalance mechanics — adapted to run on top of Norgate-sourced bars instead of its
  original feed.
- Rebalance timing: signal on close of day *N* → execution at the close/MOC auction of day
  *N+1*. Institutional clients only, EOD-only data is an accepted constraint, not a limitation
  to work around.

## Status

Early scaffolding. Not yet functional.
