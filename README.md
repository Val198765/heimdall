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
| Overview | `/` | Dashboard: AUM/exposure/revolver header stats, gross-vs-net-vs-benchmark chart, cost waterfall, NAV/financing chart, net-of-cost analytics, saved strategies |
| Strategy Console | `/strategies` | Write an `on_rebalance` strategy in Python — against a fixed symbol list or a dynamic index universe — run it against real Norgate data, and save it to the strategy library |
| Portfolio Builder | `/portfolio` | Mix multiple strategy sleeves (pick saved strategies or write ad-hoc code) with an allocation dial each, see the blended portfolio net of costs vs. benchmark |
| Risk & Optimization | `/risk` | Bounds-constrained mean-variance optimizer across sleeves, with risk-profile presets, an efficient frontier chart, and net-of-cost performance |
| Settings | `/settings` | Universe, benchmark, rebalance timing, leverage cap, mode, and the cost/financing model defaults (AUM, commission, slippage, MER, financing rate/spread, collateral haircut) |

## Cost & financing model

Every backtest is run net of a real institutional cost model, not just gross returns:

- **Trading costs**: commission + slippage, charged in bps of turnover at each rebalance.
- **MER** (management fee): accrued daily against NAV, same convention as a mutual fund.
- **Financing**: any gross exposure beyond 1.0x NAV is treated as financed via a modeled
  revolver, collateralized at **102%** — the standard US equity securities-lending margin and
  the Canadian mutual-fund regulatory minimum for repo collateral — at a SOFR-proxy base rate
  plus a spread.
- **TER** (total expense ratio) is defined here as MER + realized trading expense ratio +
  realized financing expense ratio, annualized — deliberately explicit since the term is used
  inconsistently across the industry.

All of it is configurable in Settings (with sensible institutional defaults) and overridable
per API call. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#cost--financing-model) for the
full mechanics and the research behind the default numbers.

## Dynamic (point-in-time) universe

A strategy can target a fixed symbol list, or a Norgate index/watchlist — in which case the
engine restricts each day's snapshot to that day's *actual* point-in-time constituents
(survivorship-bias-free), not today's list. Pick this in the Strategy Console, Portfolio
Builder, or Risk & Optimization via the "Index universe" toggle.

## Strategy Library

Save a strategy once in the Strategy Console (name, code, and either fixed symbols or a
dynamic universe), then pick any number of saved strategies as sleeves in Portfolio Builder
or Risk & Optimization — no more re-pasting code per sleeve. Backed by
`GET/POST/PUT/DELETE /api/strategy-library`.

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
    engine/     # Strategy protocol, BacktestEngine (N -> N+1 timing + cost/NAV walk),
                #   strategy code runner, sleeves.py (multi-sleeve blending)
    analytics/  # ex_post.py (realized: IR, tracking error, Sharpe, drawdown),
                #   ex_ante.py (stub — forecasted risk), optimizer.py (mean-variance),
                #   costs.py (CostModel: commission/slippage/MER/financing/collateral)
    live/       # Live execution adapter interface (stub)
    api/        # FastAPI routes — one module per resource, schemas.py for shared response shapes
    core/       # Settings persistence, strategy library persistence, app config
  scripts/      # Norgate smoke tests + the cache sync ETL job
  tests/        # pytest suite (synthetic data, no live Norgate connection required)
frontend/
  src/app/
    page.tsx, strategies/, portfolio/, risk/, settings/   # the five sections
    components/    # NavShell, PerformanceChart & MultiSeriesChart (lightweight-charts),
                   #   AllocationDial, FrontierChart, WaterfallChart, StrategyPicker, StatTile
  src/lib/api.ts   # fetch helpers, reads NEXT_PUBLIC_API_URL
docs/
  ARCHITECTURE.md  # design decisions, trust model, timing model, cost model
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
- Per-security short-borrow ("hard to borrow") fees — the cost model currently treats all
  exposure beyond 1.0x NAV uniformly (long or short) for financing purposes; a real short
  desk prices individual names very differently.
- Hard execution timeout / stronger isolation for user strategy code if this is ever exposed beyond a single trusted operator (see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#strategy-code-execution-trust-model)).
