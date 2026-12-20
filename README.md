# Heimdall

A quant portfolio management terminal: build strategies with an alpha layer on top of a
beta (broad market index) layer, backtest them fast on real Norgate data, mix multiple
strategies together, optimize allocations under risk constraints, and see the same code
path run live.

Named for the Norse watchman who sees across all realms — the goal is full visibility into
a strategy, both **ex ante** (forecasted risk/exposures before the fact) and **ex post**
(realized performance attribution after the fact).

## Status

Functional. Backend engine, data pipeline, and all five frontend sections (Overview,
Strategy Console, Portfolio Builder, Risk & Optimization, Live Trading) are wired up and
verified against real Norgate data. Live Trading connects to Interactive Brokers paper
accounts only — see [Roadmap](#roadmap) for what's still open.

**Ledger-backed accounting engine** (`backend/app/accounting/`) powers the Strategy Console,
Portfolio Builder and Risk & Optimization pages. Every run always uses whole shares /
integer futures contracts, real dividends and splits, end-of-day auction fills
(spread/slippage/impact), point-in-time index/liquidity filters, ADV participation caps,
multi-currency cash, FX and futures margin, posted to a double-entry ledger. All knobs
(execution, cash floor, leverage, policy rates, delisting handling, etc.) live on the single
**Settings** page. Market data is fetched per run in memory from the host NDU — there is **no
local market-data database/cache**; only our own strategy code, settings, notebooks and
accounting ledger are stored locally. Default policy keeps a **2% free-cash buffer**, with margin/revolver debt and per-short collateral / per-contract futures-margin subaccounts tracked in the ledger. See [docs/ACCOUNTING.md](docs/ACCOUNTING.md).

## Quickstart

Prerequisites: Python 3.12+, Node 22+, and the [Norgate Data Updater](https://norgatedata.com/)
running locally (Windows only — see [Data & Norgate](#data--norgate-no-local-market-data-cache)). A
Norgate Data subscription is required for real price/index data — see that section for what
runs without one.

```bash
# Backend
cd backend
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"     # .venv/bin/pip on macOS/Linux
cp .env.example .env                       # optional — only needed for live trading
.venv/Scripts/python -m uvicorn app.main:app --port 8000

# Frontend (separate terminal)
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`. The frontend expects the backend at `http://localhost:8000/api`
by default — override with `NEXT_PUBLIC_API_URL` if needed.

**Or run the whole stack in Docker** (backend + frontend + the IB Gateway in paper mode; Linux
containers, no host venv/node/Gateway needed):

```bash
cp .env.example .env        # optional: IBKR credentials for the containerized Gateway
docker compose up --build -d   # backend :8000, UI :3000, IB Gateway (paper), noVNC :6080
# Windows shortcut (no rebuild by default; see options below):
#   powershell -ExecutionPolicy Bypass -File scripts\setup\docker_up.ps1
```

`scripts/setup/docker_up.ps1` automates the Windows stack start. It locates the Docker CLI,
starts Docker Desktop if the engine is not responding and waits for it (bounded by
`-TimeoutSec`, default 240s), starts the Windows host NDU supervisor
(`scripts/setup/ndu_supervisor.py`, `:38890`) unless `-SkipNduSupervisor` is passed, runs
`docker compose up -d`, then polls backend/frontend/noVNC health and prints a concise status
summary (URLs, container status, NDU connection, IBKR paper Gateway connection/account). It
does **not** rebuild images by default — pass `-Build` to rebuild images. The **Start NDU**
button can launch the Windows-only Norgate Data Updater from inside the containers via that
host supervisor. To copy existing app-owned state from a native `backend/data` install into the
Docker volume, run `scripts/setup/migrate_native_data.ps1`.

`/app/data` (settings, saved strategies/portfolios, the accounting SQLite ledger, the blotter)
lives in a **native Docker volume**, not a host bind mount — every read/write stays inside the
Linux VM instead of crossing the Windows↔container filesystem bridge, which measured 300-800x
slower per file access than native (see [docs/ENGINE_ISSUES.md](docs/ENGINE_ISSUES.md) §12).
Market data is fetched per run in memory from the host NDU over HTTP via
`HEIMDALL_NORGATE_API_URL` (parallel requests, nothing written to disk). There is no market-data
cache or auto-sync; only application state (strategies, settings, notebooks, ledger) is in the
Docker volume. The MCP server runs inside the container too —
see [docs/MCP.md](docs/MCP.md#docker) for how a local agent registers it. The IB Gateway now runs
**inside** the stack (paper mode) — see [Live trading in Docker](#live-trading-in-docker) below
for how login/2FA works.

Everything above gets you backtesting, strategy building, portfolio construction, and risk/
optimization. Two pieces are optional and only matter if you need them:
- **Live paper trading** needs an Interactive Brokers Gateway — either the one bundled in the
  Docker stack (see below) or TWS/Gateway running on the host — see
  [backend/README.md](backend/README.md#optional-live-paper-trading-interactive-brokers).
- **A real historical risk-free rate series** (`scripts/sync_risk_free_rates.py`) is a nice-to-
  have one-time backfill from Norgate (`%3MTCM`); everything falls back to a flat Settings value
  without it.

### Live trading in Docker (paper login)

`docker compose up` starts an `ibgateway` service: IB Gateway (paper) inside a container via
[IBC](https://github.com/IbcAlpha/IBC) (the standard automation layer). **You don't log into
the container interactively** — the pieces are:

1. **Credentials** — put `IBKR_USERNAME` / `IBKR_PASSWORD` (your IBKR paper-account login) in
   the project-root `.env` (copy `.env.example`). IBC submits them automatically at container
   start, so the Gateway logs itself in.
2. **Paper login** — typical IBKR paper accounts log in automatically with no 2FA prompt; the
   backend is connected once `/api/live/account` reports `connected: true`. If IBKR does show
   a 2FA/confirmation dialog, open **http://localhost:6080/** (the `novnc` browser console;
   password = `IBKR_VNC_PASSWORD` from `.env`) and accept it there. If the Gateway shows
   "version no longer supported", pull a current image (`docker compose pull ibgateway`) and
   recreate the service.
3. **Key store / settings persist** in `data/ibgateway` (mounted, gitignored). If your account
   uses IBKR's Secure Login System, download the `.jks` from IBKR Client Portal → Settings →
   Secure Login System and drop it into that folder before first start.

With empty credentials the container still boots — it just sits at the login screen, which you
can log into manually through the same console. The backend is pre-wired to the container
Gateway (`HEIMDALL_IBKR_HOST=ibgateway`, port 4004). Host-installed TWS/Gateway remains a
supported alternative — see [backend/README.md](backend/README.md#optional-live-paper-trading-interactive-brokers).
Details, port map, and caveats (trusted IPs, read-only 2FA) are in
[docs/FUTURE_IDEAS.md](docs/FUTURE_IDEAS.md#18-containerized-ib-gateway--done-2026-08-08-see-docker-composeyml--readme-live-trading-in-docker).

## What's here

| Section | Route | What it does |
|---|---|---|
| Project Home | `/` | Project workspace: create a project with four immutable date boundaries — beginning, two stage gates (Validation start, OOS start) and OOS end — which derive contiguous Train / Validation / OOS windows with no overlaps or gaps, plus brief (index universe, benchmark, notes), and follow the five-step workflow (Research → Strategy → Portfolio & Layers → Risk & Optimization → Live Paper). While **building**, OOS data is hidden and inaccessible everywhere (accounting, research notebooks/explorer); build one or more **alpha** funds plus exactly one **beta** fund, then layer them in Portfolio & Layers. **Freeze** (requires ≥1 linked alpha, exactly 1 linked beta, and a linked layered portfolio) makes the project and its linked notebooks/strategies/portfolios immutable/deploy-only and unlocks the one-time OOS test — which runs only on the saved layered portfolio in Portfolio & Layers. After the one-time OOS result is recorded, **deploy** to IBKR paper. Projects can be deleted with confirmation. Backed by `GET/POST/PUT/DELETE /api/projects`, `POST /api/projects/{id}/freeze` and `POST /api/projects/{id}/deploy` |
| AI / ML framework | `ml` in Research Lab / Strategy Console | Lightweight NumPy/Pandas research framework: `ml.build_panel(...)` builds leak-free cross-sectional feature panels, `ml.CrossSectionalModel` with `ml.RidgeRegressor` / `ml.LogisticClassifier` fit on Train, evaluate on Validation, and convert scores into long-only or long/short weights. Fitted models can be saved as plain-JSON artifacts via `ml.save_model(...)` in notebooks and loaded read-only via `ml.load_model(...)` in Strategy Console / OOS / live code (feature spec + scaler + coefficients, no pickle; `/api/ml-models` + MCP reads). Example ML strategies (and a Beta core fund) are seeded into the normal Strategy Library and an “ML template” notebook demonstrates the Train → Validation → frozen one-time OOS workflow (build-safe cells load only through Validation end). See [docs/ML_FRAMEWORK.md](docs/ML_FRAMEWORK.md) |
| Research Lab | `/research` | Norgate symbol/index search, manual data explorer (price chart, stats, recent bars, dividends/splits), point-in-time index inclusions with additions/removals, and a Jupyter-style Python notebook (`pd`/`np`, live `data.bars()`/`data.index_members()`/`plot()`, saved notebooks). With a building project active, data access is capped at Validation end so OOS data stays hidden; frozen projects unlock OOS data |
| Strategy Console | `/strategies` | Minimal code + universe + dates + fund role (`alpha` / `beta`); runs the ledger-backed whole-share backtest (accounting engine) and saves strategies to the library (rerun to reproduce; no run-history archive). OOS runs are disabled here — OOS is reserved for the frozen layered portfolio; frozen/deployed projects lock strategy editing. Result tabs show summary with full ex-post risk/return statistics and index-benchmark comparison, daily holdings (with explicit operating/restricted/parked/futures-margin/free/total cash definitions and per-subaccount rows), events, full debit/credit ledger and trades, with CSV-zip / Excel / PDF exports in three templates — full 10-page Board Review, 4-page IC Pack and 1-page dense Fact Sheet — each interior page with a clear section goal (executive summary dashboard, performance & risk, returns/calendar heatmaps, risk/exposure, portfolio & holdings, cash/collateral/financing, trading & costs, methodology, risks/governance and disclosures). Execution/cash/leverage/short/roll settings come from Settings. See [docs/WRITING_STRATEGIES.md](docs/WRITING_STRATEGIES.md) |
| Portfolio & Layers | `/portfolio` | Stage 2: layer the project's alpha funds and single beta fund with allocation dials; blends signals and runs one ledger-backed whole-share portfolio simulation. After the project is frozen, this is the only place the one-time OOS test can run (on the saved layered portfolio); frozen/deployed portfolios are locked |
| Risk & Optimization | `/risk` | Optimize sleeve allocations from ledger-backed sleeve returns to a target tracking error (single objective), then re-simulate the blend. Train/Validation only while building; locked once the project is frozen/deployed |
| Live Trading | `/live` | Connect to an IBKR **paper** account, see current holdings vs. target weights, and preview/submit holdings-aware rebalancing orders (frozen/deployed projects are deploy-only here). Target weights come from the same unified accounting signal path as backtests (Settings/per-strategy overrides, point-in-time membership, short weights, continuous-futures resolution with roll offset), with Norgate/IBKR symbol normalization (`.ca`, share classes, dated futures) and futures contract multipliers; equities use MOC, futures/FX use MKT |
| Settings | `/settings` | The single place for all defaults: base currency/AUM/rebalance, cash floor & leverage, execution/filters, cash/FX/financing, shorting (collateral ratio, borrow bps), cash-parking sweep, futures roll offset/days, delisting handling, NDU status/start |
| Accounting / Ledger | `/api/accounting` | Ledger-backed backtest (`POST /accounting/backtest/run`), Norgate capability probe (`GET /accounting/capabilities`), persisted books/trial balance. See [docs/ACCOUNTING.md](docs/ACCOUNTING.md) |
| MCP (agent API) | `python -m app.mcp` | Model Context Protocol server for local AI assistants: list projects/strategies/portfolios/saved ML model artifacts, check data coverage, run accounting backtests (optional `project_id` + `split_stage` with the same OOS lock), optimize, pull tear sheets — read-only by default (stdio); write tools (save/update/delete strategies with `layer_type` alpha/beta, project create/update/freeze/deploy/delete, update settings) opt-in behind `HEIMDALL_MCP_ENABLE_WRITE_TOOLS` with an append-only audit log. See [docs/MCP.md](docs/MCP.md) |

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
    accounting/ # Multi-currency double-entry ledger, SQLite store, execution model (auction
                #   fills, filters, ADV caps), futures/FX/cash-parking simulator, live run service
    data/       # NorgateLiveSource (in-memory per-run fetch, no cache); legacy DataFeed adapters
    engine/     # Strategy protocol, BacktestEngine (N -> N+1 timing + cost/NAV walk),
                #   strategy code runner, sleeves.py (multi-sleeve blending)
    analytics/  # ex_post.py (realized metrics), ex_ante.py (Ledoit-Wolf shrinkage covariance +
                #   forecasted TE/VaR/CVaR), optimizer.py (mean-variance, risk-budgeted,
                #   Michaud resampling), fundamental_law.py, attribution.py (Brinson-Fachler),
                #   crowding.py, liquidity.py, stress_testing.py, treynor_black.py,
                #   costs.py (CostModel: commission/slippage/MER/financing/collateral)
    live/       # IBKR paper-trading execution adapter (ibkr_client.py wraps ib_async),
                #   holdings-aware rebalancing, client-id pooling
    reporting/  # Tear-sheet export (PDF via reportlab/matplotlib, Excel via openpyxl)
    api/        # FastAPI routes — one module per resource, schemas.py for shared response shapes
    core/       # Settings persistence, strategy/portfolio library persistence, blotter store,
                #   app config
  scripts/      # Norgate smoke tests / capability probe (no cache sync in active use)
  tests/        # pytest suite (synthetic data, no live Norgate connection required)
frontend/
  src/app/
    page.tsx, strategies/, portfolio/, risk/, live/, settings/   # the six sections
    components/    # NavShell, PerformanceChart & MultiSeriesChart (lightweight-charts),
                   #   AllocationDial, FrontierChart, WaterfallChart, StrategyPicker, StatTile
  src/lib/api.ts   # fetch helpers, reads NEXT_PUBLIC_API_URL
docs/
  ARCHITECTURE.md      # design decisions, trust model, timing model, cost model
  API.md               # endpoint reference
  WRITING_STRATEGIES.md  # how to write on_rebalance code: contract, scope, performance, examples
```

## Data & Norgate (no local market-data cache)

The `norgatedata` Python library talks to the Norgate Data Updater (NDU), a Windows-only app
that holds Norgate's proprietary database and exposes a localhost HTTP API. The platform runs
its Linux Docker containers and reaches the host NDU via `host.docker.internal:38889`; no own
market-data database is created.

- **Accounting engine (current, no cache):** `backend/app/data/norgate_live_source.py` fetches
  per-run data in parallel into memory and discards it. Raw/unadjusted prices drive accounting;
  CAPITAL-adjusted prices drive strategy signals; split factors are inferred from their ratio;
  dividends come from the entitlement-date `Dividend` column; point-in-time membership is an
  in-memory `date -> set[symbol]` map.
- **No local market-data store:** the old Parquet/DuckDB cache, manifest and auto-sync loop are
  no longer used by the application. Even the legacy DataFeed routes now use
  `app/data/norgate_live_feed.py` (live NDU fetches with bounded in-process memory only). Only
  our own application data (saved strategies/portfolios/settings/notebooks/ledger) is persisted.
- **Probe entitlement:** `backend/scripts/probe_norgate_capabilities.py` prints which Norgate
  databases/watchlists/futures sessions the current subscription/trial exposes.
- **Auto-start NDU:** if NDU is down, Heimdall launches it on startup (native Windows/WSL:
  installed exe; Docker on Windows: run `scripts/setup/ndu_supervisor.py` on the host, compose
  points at `host.docker.internal:38890`) and the header shows a **Start NDU** button.

Windows: `scripts/setup/download_norgate_data_updater.ps1` downloads the Data Updater installer
and launches it (skips the download if it's already installed, checked via the Windows registry;
pass `-Force` to reinstall anyway). Installing needs no login — an active Norgate Data
subscription is only needed afterward, to actually pull real data through it.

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

For hands-on help see [docs/USER_GUIDE.md](docs/USER_GUIDE.md), [docs/AGENT_GUIDE.md](docs/AGENT_GUIDE.md), and the in-app `/guides` + `/guides/examples` pages; the searchable function reference and worked code examples live in [docs/FUNCTIONS_EXAMPLES.md](docs/FUNCTIONS_EXAMPLES.md).

See [docs/PLAN.md](docs/PLAN.md) for the **living status, startup checklist and current work
queue** (updated every session), [docs/ROADMAP.md](docs/ROADMAP.md) for the full history of
what's shipped, and [docs/ENGINE_ISSUES.md](docs/ENGINE_ISSUES.md) /
[docs/FUTURE_IDEAS.md](docs/FUTURE_IDEAS.md) for deeper issue/idea notes. The MCP server ships with read/write/live-gating phases and the legacy audit/performance work
is documented in [docs/ROADMAP.md](docs/ROADMAP.md). Current priorities are a hard-sandboxed
strategy execution worker, broker-vs-ledger trade reconciliation, and further accounting
realism (fuller corporate actions). Local market data caching has been removed from the
application.

- **Full process isolation for strategy code** — the execution-timeout work above bounds *slow*
  code (a wall-clock deadline between rebalance days, plus a background-job runtime limit), but
  neither can forcibly kill a single `on_rebalance` call that itself hangs (an actual infinite
  loop). That needs subprocess-based execution with a real OS-level kill signal — a bigger
  architectural change, only worth it if this is ever exposed beyond a single trusted operator
  (see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#strategy-code-execution-trust-model)).


## Disclaimer

This software is provided **as-is**, with no warranty of any kind, and no guarantee of
fitness for any purpose — see the Apache 2.0 license's warranty and liability terms below,
which govern in full. It is a research/engineering tool, not a broker, advisor, or regulated
financial product. Nothing in this repository — code, documentation, sample strategies,
backtest output, or Live Trading functionality — constitutes investment, tax, legal, or other
professional advice in any jurisdiction, and none of it should be relied on to make a real
financial decision. Backtested and simulated results do not represent actual trading and have
material limitations; past performance (real or simulated) is not indicative of future
results. Live Trading only ever connects to Interactive Brokers **paper-trading** ports (see
`app/live/ibkr_client.py`'s `PAPER_PORTS` guard) — using it against real capital is outside
its designed and tested scope and is done entirely at your own risk. The authors and
contributors accept no liability for any loss, financial or otherwise, arising from the use
of this software.

**Norgate Data** is an independent, third-party data vendor and is used here only because it
was the author's personal pick for a survivorship-bias-free EOD data source — this project is
not sponsored by, affiliated with, or endorsed by Norgate Investor Services Pty Ltd. "Norgate
Data" and "Norgate" are trademarks of their respective owner, referenced here solely to
describe interoperability. No Norgate data is bundled with or redistributed by this
repository (see [Data & Norgate](#data--norgate-no-local-market-data-cache)) — a subscription and
the Norgate Data Updater are required to pull real data yourself, subject to Norgate's own
terms of service.

## License

Apache 2.0 — see [LICENSE](LICENSE). Note that a [Norgate Data](https://norgatedata.com/)
subscription (and its Windows-only Data Updater) is required to pull real price/index data;
that's a separate paid third-party service, not covered by this repo's license.
