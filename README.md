# Heimdall

A quant portfolio management terminal: build strategies with an alpha layer on top of a
beta (broad market index) layer, backtest them fast on real Norgate data, mix multiple
strategies together, optimize allocations under risk constraints, and see the same code
path run live.

Named for the Norse watchman who sees across all realms — the goal is full visibility into
a strategy, both **ex ante** (forecasted risk/exposures before the fact) and **ex post**
(realized performance attribution after the fact).

## Status

Functional. Backend engine, data pipeline, and all four frontend sections (Overview,
Strategy Console, Portfolio Builder, Risk & Optimization) are wired up and verified against
real Norgate data. Not yet wired to a live broker — see [Roadmap](#roadmap).

## Quickstart

Prerequisites: Python 3.12+, Node 22+, and the [Norgate Data Updater](https://norgatedata.com/)
running locally (Windows only — see [Data & the Norgate cache](#data--the-norgate-cache)).

```bash
# Backend
cd backend
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"     # .venv/bin/pip on macOS/Linux
.venv/Scripts/python -m uvicorn app.main:app --port 8000

# Frontend (separate terminal)
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`. The frontend expects the backend at `http://localhost:8000/api`
by default — override with `NEXT_PUBLIC_API_URL` if needed.

## What's here

| Section | Route | What it does |
|---|---|---|
| Overview | `/` | Dashboard: alpha vs. beta cumulative return chart + ex post analytics for a default strategy |
| Strategy Console | `/strategies` | Write an `on_rebalance` strategy in Python, run it against real Norgate data, see the resulting weights per rebalance date |
| Portfolio Builder | `/portfolio` | Mix multiple strategy "sleeves" with an allocation dial each, see the blended portfolio vs. benchmark |
| Risk & Optimization | `/risk` | Bounds-constrained mean-variance optimizer across sleeves, with risk-profile presets and an efficient frontier chart |
| Settings | `/settings` | Universe, benchmark, rebalance timing, leverage cap, mode (backtest/paper/live) |

See [docs/API.md](docs/API.md) for the full endpoint reference and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
for the design decisions behind the engine.

## Why

Most backtesting tools either fake speed by ignoring realistic execution timing, or bolt
analytics on as an afterthought. Heimdall is built around a few constraints instead:

- **No lookahead by construction.** Norgate provides EOD data only. A signal computed on the
  close of day *N* can only act at the close (MOC/auction) of day *N+1*, and only earns a
  return starting *N+1 → N+2*. This is enforced in [`BacktestEngine.run`](backend/app/engine/backtest.py),
  not just documented as a convention.
- **Alpha is measured against beta, always.** Every strategy return stream is decomposed
  against its benchmark: active return, tracking error, information ratio, hit rate,
  drawdown — not just standalone Sharpe/CAGR. See [`ex_post.py`](backend/app/analytics/ex_post.py).
- **One code path, backtest and live.** A strategy is a function from data → target weights
  (the `Strategy` protocol in [`strategy.py`](backend/app/engine/strategy.py)). Backtest and
  live execution are swappable adapters underneath that same function, not two separate
  implementations that can drift apart.

## Project structure

```
backend/
  app/
    data/       # DataFeed protocol + adapters: NorgateFeed (live), CachedFeed (Parquet),
                #   CompositeFeed (cache-first w/ live fallback), JMTLBlendedFeed (stub)
    engine/     # Strategy protocol, BacktestEngine (N -> N+1 timing), strategy code runner,
                #   multi-sleeve return computation
    analytics/  # ex_post.py (realized: IR, tracking error, Sharpe, drawdown),
                #   ex_ante.py (stub — forecasted risk), optimizer.py (mean-variance)
    live/       # Live execution adapter interface (stub)
    api/        # FastAPI routes — one module per resource
    core/       # Settings persistence, app config
  scripts/      # Norgate smoke tests + the cache sync ETL job
  tests/        # pytest suite (synthetic data, no live Norgate connection required)
frontend/
  src/app/
    page.tsx, strategies/, portfolio/, risk/, settings/   # the five sections
    components/    # NavShell, PerformanceChart & MultiSeriesChart (lightweight-charts),
                   #   AllocationDial, FrontierChart, StatTile
  src/lib/api.ts   # fetch helpers, reads NEXT_PUBLIC_API_URL
docs/
  ARCHITECTURE.md  # design decisions, trust model, timing model
  API.md           # endpoint reference
```

## Data & the Norgate cache

The `norgatedata` Python library talks to the Norgate Data Updater over local IPC — that
updater only runs on Windows, and repeated IPC calls are too slow for a backtest loop.
Heimdall splits acquisition from consumption:

- **Acquisition (Windows-only):** `backend/scripts/sync_norgate_cache.py` pulls EOD bars and
  index membership via `norgatedata` and writes them to Parquet under `backend/data/cache/`.
  Run it once per close — matches the EOD-only rebalance timing anyway.
- **Consumption (portable):** `CachedFeed` reads that Parquet cache; `CompositeFeed` (what
  every API route actually uses) tries the cache first and falls back to live Norgate on a
  miss. This is what lets the engine/backend run on Linux — only the sync step needs Windows.

```bash
cd backend
.venv/Scripts/python scripts/sync_norgate_cache.py --symbols SPY AAPL MSFT \
  --watchlist "Dow Jones Industrial Average Current & Past" \
  --index "Dow Jones Industrial Average"
```

## Testing

```bash
cd backend
.venv/Scripts/python -m pytest -q          # unit tests, synthetic data, no Norgate required
.venv/Scripts/python -m ruff check .        # lint

cd frontend
npx eslint .                                 # lint
npx tsc --noEmit                             # typecheck
```

## Roadmap

- Blend the actual JMTL index-series engine (leverage/roll logic) into `jmtl_feed.py` — currently a pass-through stub.
- Ex ante risk model (forecasted tracking error / VaR) — `analytics/ex_ante.py` is a stub pending a model choice (factor vs. sample covariance).
- Live broker execution adapter — `live/execution.py` defines the interface, nothing implements it yet.
- Hard execution timeout / stronger isolation for user strategy code if this is ever exposed beyond a single trusted operator (see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#strategy-code-execution-trust-model)).
