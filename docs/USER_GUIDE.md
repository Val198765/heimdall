# Heimdall User Guide

Heimdall is a local quant portfolio management terminal: it layers active **alpha** funds on top
of a passive **beta** (market/index) core, backtests them on real Norgate end-of-day data through
a whole-share ledger-backed accounting engine, blends and optimizes the sleeves, and carries the
same code path into Interactive Brokers **paper** trading.

This guide is the end-to-end operator manual. It is written for a human using the web UI at
`http://localhost:3000` (with a short overview of the agent/MCP surface at the end).

> **Not investment advice.** Heimdall is a research/engineering tool. Backtests are simulated
> and hypothetical, and Live Trading only connects to IBKR **paper** accounts. See the
> [README](../README.md#disclaimer) for the full disclaimer.

Related reference docs:

| Document | What it covers |
|---|---|
| [README.md](../README.md) | Project overview, quickstart, architecture summary |
| [docs/API.md](API.md) | REST endpoint reference (Swagger UI at `http://localhost:8000/docs`) |
| [docs/ACCOUNTING.md](ACCOUNTING.md) | Ledger, execution model, cash/shorts/futures, Norgate data access |
| [docs/ML_FRAMEWORK.md](ML_FRAMEWORK.md) | `ml` research helpers and plain-JSON model artifacts |
| [docs/WRITING_STRATEGIES.md](WRITING_STRATEGIES.md) | How to write `on_rebalance` strategy code |
| [docs/MCP.md](MCP.md) | MCP server transports, flags and tool catalog |
| [docs/AGENT_GUIDE.md](AGENT_GUIDE.md) | Practical guide for AI/coding agents and MCP clients |
| [docs/ARCHITECTURE.md](ARCHITECTURE.md) | Design decisions, timing model, cost/financing model |
| [docs/PLAN.md](PLAN.md) | Current status snapshot and work queue |

---

## 1. Startup, health and URLs

### Docker-first startup (Windows)

The primary runtime is a Docker Compose stack: backend, frontend, a containerized IB Gateway in
**paper** mode, and a noVNC console for the Gateway GUI. On Windows, from PowerShell at the repo
root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup\docker_up.ps1
```

What the script does:

1. Finds the Docker CLI, starts Docker Desktop if the engine is not responding, and waits
   (bounded by `-TimeoutSec`, default 240s).
2. Starts the Windows-host NDU supervisor (`scripts/setup/ndu_supervisor.py`, listening on
   `127.0.0.1:38890`) unless `-SkipNduSupervisor` is passed. The supervisor lets the container ask
   the Windows host to launch the Norgate Data Updater.
3. Runs `docker compose up -d`. Images are **not** rebuilt by default; pass `-Build` to rebuild.
4. Polls backend, frontend, noVNC health and NDU status, then prints a concise summary.

Useful variants:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup\docker_up.ps1 -Build -TimeoutSec 300
powershell -ExecutionPolicy Bypass -File scripts\setup\docker_up.ps1 -SkipNduSupervisor
```

Manual equivalent: `docker compose up --build -d` (or `docker compose up -d` once images exist).
The project-root `.env` (copy `.env.example`) is optional and only supplies the containerized IB
Gateway's paper login (`IBKR_USERNAME`, `IBKR_PASSWORD`) and noVNC password
(`IBKR_VNC_PASSWORD`).

### Native development alternative

For development without Docker:

```bash
# Backend (new terminal)
cd backend
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"      # .venv/bin/pip on macOS/Linux
cp .env.example .env                        # optional; only needed for live/agent/MCP HTTP
.venv/Scripts/python -m uvicorn app.main:app --port 8000

# Frontend (new terminal)
cd frontend
npm install
npm run dev
```

The frontend reads `NEXT_PUBLIC_API_URL`, defaulting to `http://localhost:8000/api`. The Windows
dev helper `scripts/setup/start_heimdall.ps1` starts a native backend on port `8010` (matching a
local `frontend/.env.local`) and the Next.js dev server on `:3000`.

### Service URLs and ports

| Service | URL / port | Notes |
|---|---|---|
| Web UI | `http://localhost:3000` | All pages; open this first |
| Backend API | `http://localhost:8000/api` | Bound to loopback only |
| Swagger UI | `http://localhost:8000/docs` | Interactive REST docs |
| Health check | `http://localhost:8000/api/health` | Expect HTTP 200 `{"status":"ok"}` |
| NDU status | `GET /api/data-status/ndu` | Expect `ndu_connected: true` |
| Live paper account | `GET /api/live/account` | Expect `connected: true` and a paper account id |
| noVNC console | `http://localhost:6080/` | Gateway GUI; password = `IBKR_VNC_PASSWORD` |
| IB Gateway paper API | host `localhost:4002` | Container-internal `ibgateway:4004` (both in the paper-port guard) |
| Norgate Data Updater (NDU) | host `localhost:38889` | Windows-only HTTP API; containers reach it at `host.docker.internal:38889` |
| NDU auto-start supervisor | host `127.0.0.1:38890` | `scripts/setup/ndu_supervisor.py` |
| MCP HTTP transport | `http://localhost:8000/mcp` | Only when `HEIMDALL_MCP_ENABLE=true` and a token is set |

The app's Docker state volume (`backend_data` → `/app/data`) holds only app-owned state: settings,
saved strategies/portfolios, notebooks, saved ML model artifacts, the accounting ledger/run
artifacts, the trade blotter, pending actions and the MCP audit log. Market data is fetched from
Norgate per run into memory and discarded.

### First-run health checklist

Look at the top status bar of the UI (present on every page):

- **NDU** dot green → Norgate Data Updater is reachable. If red, the **Start NDU** button asks
  Heimdall to launch it (directly on native Windows/WSL, or through the host supervisor in
  Docker). The **Refresh** button re-checks both connections; **Auto-refresh** polls every 20s
  while the tab is visible (stored in browser localStorage).
- **IB GATEWAY** dot green, with the paper account id in parentheses. If red, see
  [Troubleshooting](#14-troubleshooting--faq).
- **Start NDU** error text appears next to the button if a launch attempt fails; launch failures
  never crash the backend.

If the Gateway shows "version no longer supported":

```powershell
docker compose pull ibgateway
docker compose up -d --force-recreate ibgateway novnc
```

If the Gateway needs a 2FA/confirmation dialog, open `http://localhost:6080/`, enter
`IBKR_VNC_PASSWORD`, and accept it there. With empty IBKR credentials the container still boots
and sits at the login screen, which you can complete through the same console.

> **Paper only.** `app/live/ibkr_client.py`'s `PAPER_PORTS` guard only allows paper ports
> (`4002` Gateway, `7497` TWS, `4004` containerized Gateway socket) and refuses the live-money
> ports (`4001`/`7496`).

---

## 2. Core concepts

### Alpha and beta fund roles

Every saved strategy has a **layer type**:

- **Alpha fund** (`layer_type="alpha"`, default) — an active return sleeve.
- **Beta fund** (`layer_type="beta"`) — the single market/passive core fund for a project.

Choose Alpha or Beta in the Strategy Console when saving. Portfolio & Layers preserves the role
when you add a strategy as a sleeve, and a saved portfolio can contain **at most one beta sleeve**.
Freeze requires at least one linked alpha fund, **exactly one** linked beta fund, and a linked
layered portfolio containing both alpha and beta sleeves.

The seeded strategy library includes **Beta Core — Index Equal Weight** alongside active examples
(Equal Weight, Top-N Momentum, 200-Day Trend Filter, Low Volatility, Long/Short Low Volatility,
Cash Parking / Sweep Demo, Liquidity-Filtered Equal Weight, Short-Term Reversal, two ES Futures
roll examples, Per-Strategy Settings Override Demo, and three ML examples).

### Ledger-backed accounting is always the backtest engine

Every accounting run (Strategy Console, Portfolio & Layers, Risk & Optimization) is a realistic
simulation:

- **Whole shares** for equities and **integer contracts** for futures.
- End-of-day auction fills with auction spread, slippage, impact, commissions, and an ADV
  participation cap (excess orders can carry forward as residuals until expiry).
- Real cash dividends, short dividends, splits, delistings/index-removal exits, futures rolls.
- Multi-currency cash with FX conversion, margin/revolver financing, cash parking/sweep, a
  default **2% free-cash floor** (`min_cash_pct`), per-short collateral subaccounts (default 102%
  of short market value), and per-contract futures margin subaccounts.
- Every posting goes to a double-entry ledger; results include a trial balance and accounting
  identity check.

Execution, cash, leverage, shorting, roll and delisting knobs all come from the single **Settings**
page (with optional per-strategy code overrides). See [docs/ACCOUNTING.md](ACCOUNTING.md).

### No lookahead by construction

Norgate supplies end-of-day data. A signal computed on day **N**'s close can only execute at day
**N+1**'s close (auction proxy), and its first realized return starts **N+1 → N+2**. The engine
hands your strategy a snapshot that only ever contains bars up to and including `snapshot.as_of`.

### Strategy contract

A strategy is one function in the Strategy Console code editor:

```python
def on_rebalance(snapshot):
    # snapshot.as_of: signal date
    # snapshot.bars: dict[str, pandas.DataFrame] with columns open/high/low/close/volume
    symbols = sorted(snapshot.bars.keys())
    if not symbols:
        return {}
    w = 1.0 / len(symbols)
    return {s: w for s in symbols}      # target weights; omitted symbols are weight 0
```

- Positive weight = long; negative weight = short. Weights do not have to sum to 1;
  `sum(abs(weights))` is gross exposure (subject to `max_gross_leverage`).
- Returning `{}` is valid: the book holds 100% cash and earns the policy/parking rate (the Cash
  Parking demo).
- Available in scope: `pd`, `np`, the restricted `ml` API (`ml.load_model`, `ml.list_models`),
  and a trimmed set of builtins. No file I/O, imports, network access, or `open()`.
- Optional module-level declarations:
  - `WARMUP_DAYS = 400` — calendar days of history to pre-fetch before the start date so the
    first rebalance already has history. If the data source does not cover the requested warmup,
    the run shifts the effective start forward to `data_coverage_start + WARMUP_DAYS` and reports
    `diagnostics.warmup` (the UI shows a **Warmup start adjusted** banner).
  - `REBALANCE_FREQUENCY = "monthly"` — `daily` / `weekly` / `monthly`; drives how often
    `on_rebalance` is actually called. Other days carry prior weights with zero turnover.
  - `STRATEGY_SETTINGS = {...}` or uppercase constants (`MAX_GROSS_LEVERAGE = 1.2`,
    `MIN_CASH_PCT = 0.05`, ...) — run-only overrides of Settings (leverage, cash floor,
    slippage, frequency, warmup, short collateral/borrow, cash sweep, futures offset/roll days).
    Multi-sleeve books use global book-level execution/cash settings while each sleeve keeps its
    own frequency/warmup.

See [docs/WRITING_STRATEGIES.md](WRITING_STRATEGIES.md) for patterns, performance tips and
examples.

---

## 3. Project Home and the five-step workflow

A **project** is the durable thread linking one research notebook → strategies → layered
portfolio → risk/optimization → paper trading. The left sidebar always shows the active project
selector (`+ New project` opens the creation dialog), then the five workflow steps, and the
System links (Assistant if enabled, Guides, Functions & Examples, API & Examples, Settings).

The five steps:

| # | Step | Route | Purpose |
|---|---|---|---|
| 01 | **Research** | `/research` | Explore Norgate data and point-in-time indices; build and save the research notebook |
| 02 | **Strategy** | `/strategies` | Turn the idea into saved alpha/beta strategies and run ledger-backed backtests |
| 03 | **Portfolio & Layers** | `/portfolio` | Layer alpha funds + the single beta fund with allocation weights; run the layered portfolio; run the one-time OOS after freeze |
| 04 | **Risk & Optimization** | `/risk` | Optimize sleeve allocations to a target tracking error and re-simulate the blend |
| 05 | **Live Paper** | `/live` | Preview, reconcile, and (after human confirmation) submit paper rebalances; monitor the paper account |

The sidebar marks a step complete (✓) when the active project has at least one linked artifact
of that type, and shows a count when there are several. Visiting a workflow page while the
project is `building` updates the project's `current_step`.

**Project Home** (`/`) shows:

- Project header with name, objective, date span, universe, benchmark, linked artifact count,
  lifecycle status badge, and a **Continue: <next step> →** button.
- **Project workflow** cards for all five steps with per-step status and a **NEXT** marker.
- **Project lifecycle & deployment** panel (checklist, Freeze control; live deployment is under construction; Delete project works at any lifecycle status and preserves linked artifacts).
- **Project brief** (editable only while `building`; read-only once frozen/deployed):
  project name, objective, index universe, benchmark symbol, the locked Train / Validation / OOS
  date cards, and notes.
- Linked **Research notebooks**, **Saved strategies** (with alpha/beta tags), and
  **Portfolios & layers** panels.
- Disabled/locked controls show a **not-allowed cursor** on hover and a tooltip explaining why
  the action is unavailable (for example project frozen, OOS already evaluated, artifact locked
  by a frozen project, or live deployment under construction).

### Creating a project: four date boundaries

Click **+ New project** (sidebar) or **Create your first project**. The dialog asks for:

- Project name and objective/description.
- Index universe dropdown (live `/universes` options; default `S&P TSX 60`) and benchmark symbol dropdown (curated common ETFs/index series such as `SPY`, `QQQ`, `IWM`, `$SPTSX60TR.ca`; default `SPY`, with a fallback option for any legacy/custom saved symbol). Both are also dropdowns in the editable Project Brief on Project Home until freeze.
- **Beginning** (Train start), **Gate 1** (Validation starts), **Gate 2** (OOS starts),
  **End of OOS** (last day). An **Auto-split 60 / 20 / 20** button fills Gate 1 and Gate 2 from
  the overall span.

From the four boundaries the platform derives three **contiguous** windows with no overlaps and
no gaps:

- **Train**: Beginning → day before Gate 1 — fit models and research features/ideas.
- **Validation**: Gate 1 → day before Gate 2 — compare variants and tune hyperparameters.
- **OOS test (one-time)**: Gate 2 → End of OOS — hidden in every step until the project is frozen and its one-time OOS test is recorded.

The dialog previews the derived windows live and rejects invalid ordering inline (dates must be
strictly increasing: Beginning < Gate 1 < Gate 2 < End of OOS). The backend enforces the same
contiguity rule.

**Dates are permanently immutable.** They are set at creation; any attempt to change `start`,
`end` or `splits` afterward returns 409. There is no OOS reset.

### OOS hiding until the one-time OOS test is recorded

OOS data is **hidden and inaccessible in every normal operation** until the project is frozen
**and** its one-time OOS test has successfully run and been recorded (`oos_evaluated=true`). This
applies while `building` **and** while `frozen` before the one-time OOS run:

- Accounting/backtest/portfolio/optimization runs with `project_id` are rejected if they touch or
  end on/after `splits.oos.start`. Train and Validation stage buttons set the exact matching
  window; custom dates are allowed only while `end` is on or before Validation end.
- Research Lab notebook execution and explorer requests with `project_id` cap data access at
  Validation end — code loading data at/after OOS start raises a permission error.
- Strategy Console and Risk & Optimization never allow normal OOS runs. The **only** OOS paths
  are the two one-time routes unlocked after freeze described below.
- Saving/editing notebooks, strategies and portfolios linked to a frozen/deployed project is
  blocked server-side and disabled in the UI (not-allowed cursor + tooltip); notebook cell
  execution and ML `save_model` are locked for a frozen project context as well.

While building, the **OOS test** stage button is disabled in the stage selector with the notice:
"OOS data is hidden until freeze. Build/layer the full portfolio, freeze the project, then run
the one-time OOS test in Portfolio & Layers." Freezing unlocks the one-time OOS choice, not
general OOS data visibility; the research/explorer caps lift only after the one-time OOS test is
recorded.

### Lifecycle: `building` → `frozen` → `deployed`

**Building** (default): project brief/links, linked notebooks/strategies/portfolios, and dates
(immutable) are editable.

**Freeze checklist** — the **Freeze project** button is enabled only when all three conditions
hold (the Project Home panel shows the live checklist):

1. **At least 1 linked alpha fund** — a saved strategy with `layer_type="alpha"` that is linked
   to the project.
2. **Exactly 1 linked beta fund** — a saved strategy with `layer_type="beta"` that is linked to
   the project.
3. **At least 1 linked layered portfolio** — a saved portfolio linked to the project containing
   at least one alpha sleeve and at least one beta sleeve, with total absolute weight > 0.

Freezing asks for confirmation and then:

- Sets project status to `frozen` (records `frozen_at`).
- Makes the project brief/links and its linked notebooks, strategies and portfolios
  **immutable** (edit/delete attempts return 409). Linked notebooks and strategies are read-only
  in the UI: title, code, cells, save/delete/new/add/remove/templates and cell execution are
  disabled with a not-allowed cursor and tooltip. The project workspace itself can still be
  deleted (linked artifacts remain in the library and stop being locked once no frozen project
  references them).
- Locks all normal runs: strategy/optimization OOS is blocked, and non-OOS runs on the frozen
  project are rejected as deploy-only. The only available run is a **one-time OOS** on the saved
  linked layered portfolio.
- Unlocks the **choice** of one-time OOS route (not general OOS data visibility). There is no
  unfreeze/reset.

**One-time OOS routes (choose one; first successful run locks the project forever):**

1. **Fixed layer weights — skip/ignore risk optimization** (Portfolio & Layers): the page opens
   on the OOS stage for the saved linked portfolio. Clicking **Run one-time OOS Portfolio** asks
   for confirmation, then runs the exact project OOS window against the saved layered portfolio
   with its saved sleeve weights. Risk optimization is simply ignored for this route, so it needs
   no Validation optimization run.
2. **Risk & Optimization OOS** (Risk & Optimization): available only for a frozen project that has
   a recorded **Validation optimization** run (`validation_optimization_run_id`) and has not yet
   been OOS-evaluated. Clicking **Run one-time OOS Optimization** runs the walk-forward dynamic
   ex-ante allocation framework through the OOS window (no lookahead), then records the result
   with `oos_framework="risk_optimization"`. The validation-optimization mode, target TE and
   allocation rebalance frequency are carried into the OOS run and locked.

A successful run permanently records `oos_evaluated=true`, `oos_evaluated_at`, the run id, kind,
name, `oos_framework` (`fixed_layers` or `risk_optimization`) and a compact summary (total return,
Sharpe, drawdown, etc.) on the project. Repeat OOS runs through either route are rejected. If the
OOS run fails, nothing is recorded and you can address the issue.

**Live deployment under construction**: live deployment is pinned for a future rework, so the
Project Home **Deploy to IBKR paper** action is intentionally not offered (a disabled “Live
deployment under construction” notice is shown). The backend deploy endpoint remains for
compatibility, but Live Paper preview/rebalance/confirm endpoints are blocked for any portfolio
linked to a frozen (or building) project that is not deployed; no IBKR orders should be placed.
After OOS is recorded the project stays frozen forever and cannot be unfrozen; its workspace
record can still be deleted (linked artifacts are preserved).

### Deleting a project

A project can be deleted in **any lifecycle status** (`building`, `frozen` or `deployed`). On
Project Home click **Delete project** and type the exact project name in the browser prompt to
confirm. Deletion removes the project workspace record only — linked notebooks, strategies and
portfolios are **not** deleted; if no other frozen project links them they become editable again.
There is no undo for the project record.

---

## 4. Settings defaults

Settings (`/settings`) is the single place for all engine defaults, persisted to
`backend/data/settings.json`. Workflow pages only ask for code, universe, fund role and dates
(+ stage window); every backtest/portfolio/optimization/live preview reads these defaults. Click
**Save settings** to apply. NDU connection status/start controls live in the top status bar, not
here.

### Data source

- **Norgate parallel fetch workers** — parallel HTTP fetches from the local NDU per run. Higher
  values speed up large index loads.

### Portfolio defaults

- **Base currency** (3-letter code, default `CAD`)
- **Initial capital (AUM)** (default `10,000,000`)
- **Rebalance frequency**: Daily / Weekly / Monthly
- **Min cash on hand (%)** — independent free-cash floor (default **2%** of NAV). Unlevered
  targets reserve it out of own capital; levered books may borrow to keep it intact.
- **Max gross leverage (x)** — default `1.0`.

A warning appears when `max gross leverage > 1` and margin borrowing and/or the revolver facility
is disabled: the accounting engine requires both permissions to fund/draw excess exposure.

### End-of-day auction execution & filters

- **Max % of ADV per day** — participation cap (default 3%); excess carries as residuals when
  enabled.
- **ADV window (trading days)** — trailing average daily volume window.
- **Auction spread (bps)**, **Slippage (bps)**, **Impact at full cap (bps)**.
- **Commission per share**, **Min commission (per order)**, **Futures commission / contract**.
- **Min stock price**, **Min ADV ($)** — liquidity/price filters applied to opening/increasing
  orders (exits/reductions remain allowed).
- **Residual order expiry (calendar days)** and **Carry unfilled orders forward** toggle.

### Cash management, FX & financing

- **Cash parking spread (%)** — parked cash earns policy rate − spread.
- **Margin spread (%)** — margin/revolver debt charges policy rate + spread.
- **FX conversion spread (bps)**, **Flat policy rate fallback (ann. %)**.
- **MER (ann. %)**.
- **Allow margin borrowing**, **Revolver facility**, **Auto-repay margin from base cash**.
- **Sweep free cash into parked cash** toggle.
- **Short collateral ratio (x)** (default 1.02 = 102% rule; proceeds + 2% own cash restricted),
  **Short borrow fee (bps / year)**.
- **Policy rate symbols** (`CAD:%CACRT, USD:%FFYE`) and **FX pair overrides**
  (`CAD:CADUSD, USD:USDCAD`) — colon/comma separated maps.

### Futures contract selection & roll

- **Contract offset** — `0` = front month, `1` = next deferred, etc., for continuous aliases
  like `&ES`.
- **Roll N days before expiry / first notice** — calendar days before first-notice date or
  third-Friday fallback.

### Delisting handling

- **Grace sessions** — consecutive missing sessions before liquidation.
- **Delisting haircut (bps)** — liquidation price haircut from the last known close.

---

## 5. Research Lab (`/research`)

Research Lab has two parts: the **Data Explorer** and the **Notebook**.

### Data Explorer

Use the search bar (`Search stocks, ETFs, futures, FX or indices…`) to query the live Norgate
catalog. Results are grouped into **Indices / Watchlists** and **Securities** (equities, delisted
names, futures/continuous futures, FX, economic series).

Selecting a **security** opens a snapshot panel:

- Asset class, exchange, currency, domicile; for futures also point value, tick size, initial
  margin; continuous futures are labelled "signals only".
- Stat tiles: Last, 1D, 30D, 252D, Vol 60D ann., Avg vol 30D, 52W range, Last dividend.
- Adjusted-close chart over live Norgate history.
- Recent daily bars table (Date, Open, High, Low, Close, Adj Close, Volume, Div).
- Dividends & splits table.
- **+ Notebook cell** inserts a `data.bars(...)` + `plot(...)` cell into the notebook.

Selecting an **index/watchlist** opens the point-in-time index explorer:

- Constituents as of an **As-of (point-in-time)** date, with symbol/name and an "open data" link.
- **Changes start** / **Changes end** dates and **Apply** — shows membership **Added** and
  **Removed** lists with each name's effective session date.
- **+ Notebook cell** inserts a `data.index_members(...)` cell.

With an active project that is building **or frozen before its one-time OOS test is recorded**,
the explorer's date ranges and requests are capped at Validation end; anything beyond raises a
permission error (OOS data stays hidden).

### Notebook

A Jupyter-style Python notebook:

- Header controls: notebook title, saved-notebook selector, **New**, **ML template**, **Save**,
  **Run all**, **+ Code**, **+ Markdown**, and **Delete** (for a saved notebook).
- Cells can be code (Monaco editor) or markdown. Each code cell has **▶ Run**; errors, stdout,
  tables, charts, JSON and text values are rendered under the cell.
- Variables persist across cells in the same notebook session (an in-memory kernel keyed by a
  session id; bounded to 64 sessions and cleared on restart). A fresh session starts when you
  create/open a notebook.
- Saving a notebook with a building active project automatically links it to the project
  (`notebook_ids`). Deleting a saved notebook unlinks it if linked (edits/deletes/execution are
  blocked once the linked project or the active project is frozen/deployed; the notebook is
  read-only with disabled controls and not-allowed cursor/tooltips). Notebook execution in a
  frozen project context also removes `ml.save_model` (read-only ML loads remain available).
- **ML template** builds a pre-configured notebook using the active project's Train / Validation /
  OOS dates. Its first data cell loads only through Validation end while building; a separate
  marked **one-time OOS cell** requests through OOS end and raises `PermissionError` until the
  project's one-time OOS test is recorded.

What code cells can use:

- `pd` (pandas), `np` (numpy), restricted builtins (no file/import/process access).
- `data.bars(symbol, start=, end=, adjusted=...)` → date-indexed DataFrame with raw OHLC,
  `adj_close`, `volume`, `dividend`, `split_factor`; with `adjusted=True` the OHLC columns are
  swapped to CAPITAL-adjusted series while `close_raw` keeps raw close.
- `data.search(q)`, `data.instrument(symbol)`, `data.indices()`,
  `data.index_members(index, as_of=...)`, `data.index_details(...)`.
- `plot(series, title=...)` for charts; the last expression / `result` renders as a table,
  chart, JSON or text.
- `ml` — the full AI/ML framework (see next section). In notebooks, `ml.save_model`,
  `ml.load_model` and `ml.list_models` are all available while the active project is building;
  for a frozen/deployed project notebook execution is read-only (only `load_model`/`list_models`,
  no `save_model`/overwrite) and the UI locks cell execution entirely.

The notebook kernel is an in-process, single-operator trust model (not a hard sandbox against
infinite loops or malicious object-graph escapes). The API also exposes
`POST /api/research/notebooks/{id}/kernel/reset` to clear a session's variables.

---

## 6. AI/ML research framework and model artifacts

The `ml` helper is available in both Research Lab notebooks and Strategy Console `on_rebalance`
code (the strategy sandbox exposes only read-only `ml.load_model` / `ml.list_models`; it omits
`ml.save_model` so backtests/live runs never mutate the model library).

### Feature panel and models

```python
panel = ml.build_panel(bars, feature_windows=(5, 21, 63), label_horizon=21)
# MultiIndex(date, symbol): ret_1, mom_w, vol_w, ma_gap_21, ma_gap_63,
# volume_trend, forward_return (label), label_date
cols = ml.feature_columns(panel)

ridge = ml.RidgeRegressor(alpha=50.0)
logistic = ml.LogisticClassifier(l2=1.0, learning_rate=0.25, epochs=220)

model = ml.CrossSectionalModel(ridge)
model.fit(panel, train_start=TRAIN_START, train_end=TRAIN_END)
train_metrics = model.evaluate(panel, start=TRAIN_START, end=TRAIN_END)
val_metrics = model.evaluate(panel, start=VAL_START, end=VAL_END)
weights = model.weights(panel, as_of=VAL_END, top_n=10, gross=1.0)
```

- `fit(...)` excludes labels whose `label_date` spills past `train_end`, preventing validation
  prices from leaking into training labels.
- `evaluate(...)` returns `n_dates`, `n_obs`, average Pearson `ic`, rank `rank_ic` and
  directional `hit_rate`.
- `weights(...)` / `ml.weights_from_scores(scores, top_n=5, long_short=True, dollar_neutral=True,
  gross=1.0)` convert scores into target weights (long-only top-N equal weight, or long/short
  with `gross/2` per leg and optional dollar-neutrality).

### Saving and loading model artifacts

From a Research Lab notebook:

```python
summary = ml.save_model(
    "tsx_momentum_ridge",
    model,
    description="Ridge on 5/21/63 momentum + volatility, trained through Train window",
    metrics=val_metrics,
)
loaded = ml.load_model("tsx_momentum_ridge")   # read-only CrossSectionalModel
scores = loaded.predict_scores(panel, as_of=VAL_END)
```

- Artifacts are stored as plain JSON in `backend/data/ml_models.json` (label column, ordered
  feature columns, scaler mean/scale, coefficients, intercept, hyperparameters, optional
  metrics) — **no pickle or executable code**.
- Saving again under the same name raises `ValueError` unless `overwrite=True`.
- Loaded models are read-only: `.fit(...)` raises `RuntimeError`.
- Typical OOS/live strategy pattern: load the model by name inside `on_rebalance`, rebuild the
  panel with the same feature windows, and call `model.weights(panel, as_of=snapshot.as_of, ...)`.
- Management: `GET /api/ml-models` (summaries), `GET /api/ml-models/{id_or_name}` (full state),
  `DELETE /api/ml-models/{id_or_name}`; MCP `list_ml_models` / `get_ml_model` and the
  `heimdall://ml-models` resource also read them.

The library seeds three ML example strategies — **ML Ridge Cross-Sectional (Long Top-N)**,
**ML Logistic Direction Classifier**, and **ML Ridge Long/Short (Dollar-Neutral)** — plus the
**ML template** notebook in Research Lab. See [docs/ML_FRAMEWORK.md](ML_FRAMEWORK.md).

---

## 7. Strategy Console (`/strategies`)

The Strategy Console builds, saves and backtests one strategy/fund at a time.

### Library and editor

- **Load saved strategy…** dropdown lists all saved strategies with their role (`alpha`/`beta`).
- Toolbar: **New**, strategy name input, **Alpha fund / Beta fund** selector, **Save**, and
  **Delete** (when editing a saved strategy). With an active building project, saving
  automatically links the strategy to the project (`strategy_ids`). Deleting unlinks it if
  linked. The library ships with 15 seeded examples (including 3 ML examples and Beta Core).
- **Strategy code** Monaco editor. There is no run-history archive: each new run replaces the
  previous saved run artifacts; saved strategies are the durable library (rerun to reproduce).

### Run panel

- **Universe** selector:
  - **Point-in-time index universe (whole index + benchmark)** — default workflow. Pick an
    index/watchlist with the typeahead. Each day's snapshot contains that day's actual historical
    constituents (survivorship-bias-free), the engine attaches the index's own price/total-return
    series as benchmark, and results include index comparison metrics.
  - **Fixed symbols (advanced / custom)** — a comma-separated symbol list using the symbol
    typeahead. For custom cases only.
- **Evaluation window** (when an active project exists): Train / Validation / OOS buttons with
  their exact date ranges. **OOS is disabled here** — individual strategy OOS is not allowed; OOS
  is reserved for the one-time layered-portfolio test. Editing the Start/End date fields switches
  to **Custom dates** (allowed only if the end is on/before Validation end while building).
- **Run Backtest** starts a background job with a progress bar and phases (fetching price
  history, instrument metadata, index membership, running strategy, simulating ledger). When a
  run finishes, the accounting result panel appears below.

### Project lock

If the active project is `frozen` or `deployed` — or the loaded strategy belongs to any
frozen/deployed project — the Strategy Console shows a read-only banner: editor, name, role,
universe/picker, dates, save/delete, stage selector and **Run Backtest** are disabled with a
not-allowed cursor and lock tooltip. Frozen strategies are immutable server-side as well (409).

---

## 8. Portfolio & Layers (`/portfolio`)

Stage 2 layers the project's funds with allocation dials and runs one ledger-backed simulation
of the blend.

- Header controls: **Load saved portfolio…**, **New**, portfolio name, **Save**, **Delete** (all
  disabled when the project is frozen/deployed). Saving links the portfolio to the active project
  (`portfolio_ids`).
- **Sleeves** panel:
  - **+ Add project strategies (N)** adds every strategy linked to the active project not
    already present as a sleeve.
  - **+ Add fund from library…** adds any saved strategy.
  - Each sleeve row shows name, role badge (`alpha` in blue / `beta` in orange), universe or
    symbols, an **Allocation** slider (0 to 2x, step 0.05) plus a numeric input, and **Remove**.
    Total allocation is displayed as `N.NNx`; weights are capital-allocation weights and do not
    need to sum to 1. A portfolio can have at most one beta sleeve.
- **Running**:
  - While building: **Evaluation window** shows Train and Validation buttons (OOS disabled) and
    Start/End date inputs; **Run Portfolio Backtest** blends the sleeve target weights and runs
    one ledger simulation.
  - After freeze: editing is locked, the page defaults to the **OOS test (one-time)** window for
    the linked portfolio, and the primary button reads **Run one-time OOS Portfolio**. Clicking
    it asks for confirmation and runs the one-time OOS using the saved fixed layer weights
    (risk optimization is ignored/skipped for this route). If you prefer the walk-forward
    optimized OOS route and a Validation optimization exists, use Risk & Optimization instead.
    Whichever one-time OOS route runs first locks the project forever.
  - If frozen and already OOS-evaluated, runs are disabled ("Frozen — no runs available"); live
    deployment is under construction and live actions for undeployed portfolios are blocked.
- Results render in the same accounting result panel as Strategy Console (current run replaces
  previous artifacts).

---

## 9. Risk & Optimization (`/risk`)

Risk & Optimization re-weights sleeve allocations using ledger-backed sleeve return histories and
then re-simulates the optimized blend through the same accounting engine.

- **Saved portfolio** dropdown (portfolio linked to the active project is tagged and selected by
  default when available).
- **Start** / **End** date inputs and the **Evaluation window** selector (Train / Validation while
  building). OOS is disabled while building; after freeze the page focuses on the one-time OOS
  Optimization if eligible.
- **Target tracking error (%) — ex-ante** numeric input (default 10%) — the single optimization
  objective (`optimize_mode: "target_te"`). The optimizer limits **expected ex-ante tracking
  error versus the common index total-return benchmark** using daily Ledoit-Wolf shrinkage
  covariance; if no common index benchmark exists it falls back to a total-volatility budget.
- **Walk-forward dynamic sleeve weights (no lookahead):** sleeve allocations are **not** one
  static set of weights for the whole run. Sleeve return histories come from standalone
  ledger-backed sleeve simulations on the full trading-day calendar (monthly/weekly sleeves also
  execute T+1 close). At each allocation rebalance (monthly by default,
  `allocation_rebalance_frequency`), the page re-estimates the ex-ante allocation using **only
  ex-post sleeve returns strictly before that decision date** (the first decision seeds from the
  saved sleeve weights; later decisions solve from the expanding prior return history). The new
  target weights are applied on signal day T and execute at **T+1 close**, so future returns never
  influence an allocation. The report records the full decision history with estimation windows
  and weights that change over time.
- **Optimize & Run** starts a background job: fetch data, simulate each sleeve, solve the
  walk-forward allocation decisions, combine with carried sleeve targets, then simulate the
  blended portfolio ex-post.
- **Report in the Summary tab:**
  - **Optimized Sleeve Allocation — walk-forward** table: latest weight, average weight with
    walk-forward, min–max range, sleeve annualized return/volatility, realized IR, active risk,
    rebalance/trading days; for `target_te` also target TE, expected ex-ante TE (latest; plus
    average/max), te_basis, estimation metadata, and realized ex-post TE vs benchmark.
  - **Sleeve Weight History — ex-ante walk-forward allocation** chart (weight trajectories over
    time) plus scrollable decision table: decision date (T), execution date (T+1 close), prior
    estimation window/observations, weights per sleeve, ex-ante TE, expected return/volatility,
    basis and reason.
  - **Sleeve signal / risk diagnostics:** realized return, vol, Sharpe, active return, active
    risk (TE), realized information ratio, approximate IC, breadth (BR), effective BR and implied
    IR — these are the expected drivers explaining why alpha sleeves can receive separate
    weights (higher expected IC/BR/effective IR and active risk lead to different allocations).
  - All the standard result tabs/exports remain available.
- **Validation → OOS Optimization:** running a **Validation** optimization records
  `validation_optimization_run_id`, mode, target TE and allocation rebalance frequency on the
  project (visible as a banner). When you are happy with it, freeze the project in Project Home;
  Risk & Optimization then offers **Run one-time OOS Optimization** (using the recorded
  validation settings and walk-forward framework throughout the OOS window). This is one-time:
  after a successful OOS run the project is frozen forever, the risk-optimization framework is
  recorded as the chosen OOS route, and no further optimization/OOS runs are accepted. If you
  skip optimization, the fixed-layer one-time OOS in Portfolio & Layers remains available and
  ignores optimization for that run. If no Validation optimization was run before freezing, the
  OOS optimization path is unavailable (banner explains) and only fixed-layer OOS is offered.
- Leverage bounds and execution/cash defaults come from Settings.
- Live deployment is under construction; after OOS the project remains frozen and cannot be
  deployed from the UI.

---

## 10. Live Paper (`/live`)

The **Live Paper** page (titled "Live Trading (Paper)") reconciles against your IBKR **paper**
account and previews holdings-aware rebalancing orders. **Live deployment is under construction
and pinned:** preview/rebalance/confirm and live risk are blocked for any portfolio linked to a
project that is not `deployed` (including `building`/`frozen` projects), and the UI shows
disabled not-allowed controls and an under-construction notice. Target weights are computed
fresh from the selected saved portfolio's code through the same unified accounting signal path
as backtests (Settings/per-strategy overrides, point-in-time membership, short weights,
continuous-futures alias resolution), with Norgate/IBKR symbol normalization and futures
multipliers. Equities use **MOC** orders; futures/FX use **MKT**.

### Account and monitoring panels

- **Connection header**: status dot, "Connected to IB Gateway (Paper)" or "Disconnected", paper
  account id, open-order count, **Refresh**. Account data and orders auto-refresh periodically.
- **Account tiles**: Net Liquidation, Cash, Buying Power; Today's P&L, Unrealized P&L, Realized
  P&L (today); Excess Liquidity, Available Funds, Cushion. Excess Liquidity is IBKR's real-time
  broker figure (IBKR force-liquidates if it hits $0), distinct from the simulator's diagnostics.
- **Current Positions** table: symbol, quantity, average cost, market price, market value,
  unrealized P&L.
- **P&L Drivers — What Moved The Book**: today's per-position P&L from IBKR, and an estimated
  yesterday column (`*` marks symbols traded in the window where the estimate may not match held
  size).
- **Outstanding Orders**: open orders table (order id, symbol, action, type, qty, filled,
  remaining, status, avg fill, market value, est. cost). **Cancel All Orders** requires typing
  `cancel orders` in the confirmation box; it is disabled past NYSE's ~15:45 ET MOC cancel cutoff
  ("Cancel All (past cutoff)"). After the cutoff IBKR rejects cancels.
- **Ex-Post Performance vs <benchmark>** (realized, computed from recorded NAV history + Norgate
  benchmark prices — no broker call): **Since** date and benchmark symbol inputs, **Refresh**,
  tracking-since note, chart with blotter trade markers, and metrics (Sharpe, Sortino, max
  drawdown, information ratio, tracking error, beta, Jensen's alpha, correlation). NAV history
  starts when tracking began; the backend also captures a scheduled EOD NAV snapshot on weekdays
  at 21:05 UTC (`HEIMDALL_NAV_SNAPSHOT_*`).

### Rebalancing a saved portfolio

1. Select a **Portfolio** (the active project's linked portfolio is pre-selected and tagged
   `· project`). **Strategy Parameters** shows benchmark, rebalance frequency/signal date after
   preview, and the sleeve table. To edit sleeve weights/code, use Portfolio & Layers or Risk &
   Optimization — this page executes the saved portfolio's latest target weights.
2. **Ex-Ante Risk** panel (forecast, Norgate history only) displays windows (Obs., Forecast Vol,
   Benchmark Vol, Tracking Error, Beta, VaR 95%, CVaR 95%) with **Refresh**.
3. Click **Preview**. The server computes the exact trade list against current IBKR holdings
   without placing anything. The **Rebalance Impact** panel shows:
   - Turnover, Est. Cost (with effective bps), Gross/Net Exposure Before → After, and warnings
     for over-leverage (>1.0x gross) or large uninvested cash (<0.95x gross).
   - **Weight Change by Symbol** waterfall chart.
   - Trade table: Symbol, Side (BUY/SELL), Qty, Qty Before → After, Weight Before → After, Price,
     Market Value, Est. Cost (marked `IBKR` when from an IBKR what-if quote, otherwise `est.`),
     and Order type (`MOC` equity / `MKT` futures/FX). If already at target, it says "already at
     target".
4. To submit: type **`confirm trades`** in the confirmation field (case-insensitive) to enable
   **Submit Rebalance (Paper)**, then click it. The page reports the number of MOC/MKT orders
   submitted and estimated cost; orders appear under **Outstanding Orders**.
5. **Trade Blotter (audit trail)**: persistent record of submissions/fills with **Download CSV**
   and **Refresh**.
6. **Broker vs Blotter Reconciliation (read-only)**: click **Run reconciliation** to compare the
   current IBKR account, session executions/open orders and commissions against the local
   blotter. Shows cash summary, checks (warnings/errors), commission estimate vs actual and
   variance, broker executions, per-symbol broker vs blotter quantities, and explicit limitations
   (e.g., session-scoped execution history, pre-existing external positions informational). It
   never places, modifies or cancels orders.

### Pending confirmations (agent/MCP staging)

At the bottom of Live Paper (and the Assistant page) is **Pending Confirmations (from agent)**.
An agent or MCP client can only *stage* a rebalance preview (`preview_rebalance`); the staged
action appears here with trades, cost, exposures, NAV and an expiry (24h). A human must click
**Confirm & Submit (Paper)** — the submission is recomputed fresh at that moment, and confirm is
race-safe (claimed atomically once). **Dismiss** cancels the staged action; expired previews
cannot be executed. No MCP/agent tool can place orders; `cancel_all_orders` is remove-only and
audited.

---

## 11. Accounting results, ledger tabs and exports

After any accounting run, the result panel has a toolbar with tabs and export links.

### Result tabs

| Tab | Contents |
|---|---|
| **Summary** | KPI tiles (Final NAV, Total Return, Annualized Return/Vol, Sharpe, Sortino, Max Drawdown, Calmar, Trading Days, Fills, Rejected/Residual, Ledger Balanced); warmup-adjusted and liquidity/capacity banners when applicable; **Ex-post risk & return statistics** table (annualized return/vol, Sharpe, Sortino, Calmar, Omega, max drawdown/duration, ulcer index, positive day rate, VaR/CVaR 95%, skewness/kurtosis, best/worst day); sleeve allocation table (or optimized allocation); NAV chart with benchmark overlay; **Benchmark comparison** tables (portfolio vs benchmark vs active: returns, volatility, Sharpe/Sortino/Calmar/Omega, drawdown, ulcer, VaR/CVaR, positive-day rate, best day; relative metrics: IR, tracking error, active return, hit rate, beta, Jensen's alpha, appraisal ratio, capture ratios, Treynor, M², correlation, R², etc.); **P&L Attribution & Balance-Sheet Reconciliation** (income/expense components summing to net P&L; assets − liabilities = NAV; equity reconciliation and balance-sheet check); **Rejections & Execution Exceptions** (reasons with friendly labels/descriptions, counts, share, representative samples, ADV-capped/residual-expired/min-ADV counters). |
| **Daily Holdings** | Date selector; NAV / Total cash / Operating / Restricted collateral / Parked (swept) / Free-available / Margin loan / Futures margin chips; positions table (symbol, side, qty, price, currency, value base, weight); **Cash by currency** table with Operating, Restricted collateral, Parked, Futures margin, Free/available, Total cash, Base value; **cash_subaccounts** table (short collateral / futures margin per symbol); cash definitions box. |
| **Events / Corporate Actions** | Timeline of dividends (long/short), splits, short sales/covers, short borrow accruals, futures rolls/skips, delisting liquidations, index-removal forced exits and **consolidated daily financing events**. When any margin/revolver activity exists, a **Margin borrowing summary** panel shows total borrowed, total repaid, peak/ending margin loan and margin interest expense; intraday draws are combined into one `margin_borrow` row per day with amount, draw count, loan balance before → after, annualized revolver rate and reason breakdown (trade settlement, cash-buffer top-up, FX, collateral, margin, fees); auto-repayments are shown as `repaid` in that row or as one `margin_repayment` row on repayment-only days. |
| **Ledger** | Paginated double-entry journal with From/To date filters, Account prefix selector, description, account, debit/credit (base), currency, and page navigation. |
| **Trades** | **Fills** table (date, symbol, side, qty, close, fill, bps, participation, commission, asset class) and **Rejected Orders** table (date, symbol, side, requested qty, reason). |

**Cash definitions (consistent across UI, API, CSV/Excel and PDF):**

- **Operating** = unrestricted `asset:cash` outside subaccounts.
- **Restricted collateral** = per-short `asset:short_collateral:<SYMBOL>` subaccounts at
  `short_collateral_ratio` (default 102%) × short market value, marked daily.
- **Parked (swept)** = `asset:parked_cash`, swept daily from free operating cash (liquid,
  disinvested first before borrowing/FX).
- **Futures margin** = per-contract `asset:futures_margin:<SYMBOL>` initial margin subaccounts
  (separate; not included in total cash).
- **Free / available** = operating + parked.
- **Total cash** = operating + parked + restricted collateral. Base value is that total converted
  at the day's FX rate.

### Exports

Every run is persisted as a `run_id`; the toolbar links open/download from the backend (only the
most recent run is retained):

- **CSV zip** — bundle of CSV files (summary/NAV/returns/exposure/holdings/cash/events/fills/
  rejected/ledger/trial balance/benchmark).
- **Excel** — multi-sheet workbook.
- **PDF Board Review** (`template=board_review`, default) — full 10-page Board / Investment
  Committee review: Executive Summary dashboard, Performance Review, Returns & Calendar Analysis,
  Risk & Exposure Analytics, Portfolio Composition & Holdings, Cash/Collateral & Financing
  Operations, Trading Activity/Costs & Operations, Methodology & Accounting Assumptions, Key
  Risks/Governance & Implementation, Important Information.
- **PDF IC Pack** (`template=ic_pack`) — condensed 4-page pack: Executive Summary, Performance
  Review & Returns, Portfolio/Cash & Costs, Risks/Governance/Important Information.
- **PDF Fact Sheet** (`template=fact_sheet`) — dense 1-page Investor/LP fact sheet with
  performance table, charts, key facts, exposure/risk snapshots, monthly heatmap and disclosures.

Exports are also available via the API (`GET /api/accounting/runs/{run_id}/export?format=...&template=...`)
and MCP (`export_accounting_fact_sheet`).

---

## 12. MCP, Assistant and agent access

Heimdall exposes its tools to local AI/coding agents through an MCP server. As a human operator you
normally won't call MCP tools directly, but you should know the controls:

- **stdio** (default, zero network surface): local agents spawn
  `python -m app.mcp` from `backend/` (or `docker compose exec -T backend python -m app.mcp`).
- **HTTP** (optional, token-gated): set `HEIMDALL_MCP_ENABLE=true` and `HEIMDALL_MCP_TOKEN=<token>`
  in `backend/.env`; the transport mounts at `http://localhost:8000/mcp`. Empty token = stdio-only.
- **Write tools** (save/update/delete strategy, project create/update/freeze/deploy/delete,
  `update_settings`) are **off by default** (`HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true` to enable) and
  every accepted mutation is appended to `backend/data/mcp_audit.jsonl`.
- **Live tools** (live reads + `preview_rebalance`, `list_pending_actions`, remove-only
  `cancel_all_orders`) are **off by default** (`HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true`). There is
  deliberately no `submit_rebalance` tool — staged rebalances only execute via the human
  **Pending Confirmations** panel.
- The **Assistant** page (`/assistant`, sidebar link shown only when
  `NEXT_PUBLIC_AGENT_ENABLED=true`) runs the same tools server-side against an OpenAI-compatible
  chat endpoint (`HEIMDALL_AGENT_API_KEY`, `HEIMDALL_AGENT_BASE_URL`, `HEIMDALL_AGENT_MODEL`, or
  the provider override in Settings). It also cannot place orders and shows the same Pending
  Confirmations panel.

For full tool/resource/prompt catalogs, connection recipes and agent safety rules, see
[docs/MCP.md](MCP.md) and [docs/AGENT_GUIDE.md](AGENT_GUIDE.md).

---

## 13. Governance and safety constraints

- **No persistent Norgate data.** Market data is fetched per run from the host NDU into memory
  and discarded. Only app-owned state (settings, strategies/portfolios/notebooks, ML model JSON,
  accounting ledger/run artifacts, blotter, pending actions, audit log) is stored under
  `/app/data` (native Docker volume). No vendor history is written to disk or bundled.
- **Whole shares, integer futures.** All accounting runs use whole shares / integer contracts;
  there is no fractional-share mode.
- **Paper trading only.** IBKR connections are restricted to paper ports by `PAPER_PORTS`
  (`4002`, `7497`, `4004`); live-money ports (`4001`, `7496`) are refused. Using the system
  against real capital is outside its designed and tested scope.
- **Human confirmation for orders.** UI submission requires typing `confirm trades`; MCP/agent
  staging requires a human click in Pending Confirmations and recomputes the order fresh at confirm
  time. No agent tool can place orders; `cancel_all_orders` is remove-only and audited.
- **Research integrity (governance gates).** Project dates are immutable and contiguous; OOS data
  is inaccessible in accounting, notebooks/explorer, strategies/portfolio and optimization until
  the project is frozen and its one-time OOS test is recorded; OOS is single-use through either
  fixed-layer Portfolio OOS (optimization ignored) or walk-forward Risk & Optimization OOS (when a
  Validation optimization was recorded); no reset; freezing is irreversible, linked
  notebooks/strategies/portfolios are read-only while referenced by frozen/deployed projects (the
  project workspace record can still be deleted with linked artifacts preserved), and live
  actions are blocked for undeployed projects while live deployment is under construction.
- **Immutable audit trail.** The MCP write audit log (`mcp_audit.jsonl`) and trade blotter are
  append-only application records. Accounting runs persist ledger/trades/events for inspection
  and export.
- **Trust model.** Strategy and notebook code runs in-process for a single trusted local
  operator with trimmed builtins, a strategy wall-clock deadline checked between rebalance days,
  a background-job ceiling (15 minutes for polling clients) and a global concurrency cap
  (`HEIMDALL_MAX_CONCURRENT_JOBS`, default 2). This bounds slow code but is **not** a hard
  process sandbox against a single hung call or malicious code — see
  [docs/ARCHITECTURE.md](ARCHITECTURE.md#strategy-code-execution-trust-model).
- **Simulated results.** Backtests and reports are hypothetical and carry a simulated
  disclaimer; Norgate does not provide daily index constituent weights, so index comparison is
  index-level rather than weighted attribution.

---

## 13b. Functions & Examples guide

The in-app guides are split into three focused pages: **Guides — Overview** (`/guides`),
**Functions & Examples** (`/guides/examples`), and **API & Examples** (`/guides/api`). The
Functions & Examples page and [docs/FUNCTIONS_EXAMPLES.md](FUNCTIONS_EXAMPLES.md) give a
searchable reference of the Research Lab `DataAPI`, notebook/ML helpers, Strategy Console
snapshot contract, accounting optimization operations, best practices for fast bounded code,
and worked examples for equities, futures, ML and rebalancing. The API page documents the
active REST/MCP surface with request/response examples, job flows, error semantics and an
end-to-end project workflow.
---

## 14. Troubleshooting & FAQ

**The NDU status dot is red / "Norgate Data Updater unreachable".**
Start the Norgate Data Updater on Windows (or click **Start NDU** in the header). In Docker,
make sure the host supervisor is running on `:38890` and the container can reach
`host.docker.internal:38889`; `docker_up.ps1` starts the supervisor automatically unless
`-SkipNduSupervisor` was passed. Verify with `GET /api/data-status/ndu`
(`ndu_connected: true`) and `backend/.venv/Scripts/python scripts/probe_norgate_capabilities.py`
for subscription entitlement (e.g., a trial may not include US equities).

**The IB GATEWAY dot is red or Live Paper says Disconnected.**
Check the project-root `.env` credentials and the `ibgateway` container. Open
`http://localhost:6080/` with `IBKR_VNC_PASSWORD` to accept a 2FA prompt or complete login
manually. If the Gateway reports "version no longer supported", run
`docker compose pull ibgateway` then recreate `ibgateway` and `novnc`. Verify
`GET /api/live/account` → `connected: true`. If a host-installed Gateway is also listening on
port 4002, stop it or change the host mapping.

**"Failed to fetch" / the UI can't reach the backend.**
Confirm the backend is healthy at `http://localhost:8000/api/health` and that the frontend was
built/started with the right `NEXT_PUBLIC_API_URL`. The compose stack publishes both IPv4 and
IPv6 loopback mappings for `:8000` and `:3000`. In native dev, remember `start_heimdall.ps1`
uses port `8010` to match a local `.env.local`.

**I can't select the OOS window / I get "OOS data is locked ...".**
That is enforced by design while a project is building and also while it is frozen before its
one-time OOS test is recorded. Finish research/strategy work using Train and Validation (ending
on/before Validation end), layer the portfolio, then freeze in Project Home. OOS is available
once through either the fixed-layer one-time OOS in Portfolio & Layers (optimization ignored) or
the one-time OOS Optimization in Risk & Optimization if a Validation optimization run was
recorded before freezing. Whichever runs first locks the project forever. Research/notebooks and
strategies never get a general OOS path; OOS data caps lift only after the one-time OOS test is
recorded.

**The Freeze project button is disabled.**
Check the checklist in Project Home: you need at least one linked **alpha** fund, exactly one
linked **beta** fund, and a linked portfolio containing both alpha and beta sleeves with
non-zero total weight. Save strategies in Strategy Console (alpha/beta role) and the portfolio in
Portfolio & Layers; saving while the project is active links them automatically. You can also
use **+ Add project strategies** in Portfolio & Layers.

**The project is frozen and buttons are disabled everywhere.**
Frozen projects are immutable forever (the project workspace itself can still be deleted with
linked artifacts preserved). Linked notebooks and strategies are read-only
(no editing/saving/deleting/execution) with a not-allowed cursor and tooltip.
The only runnable action is one one-time OOS route (fixed-layer Portfolio OOS, or Optimized OOS
in Risk & Optimization when a Validation optimization was recorded before freezing) before
`oos_evaluated`. After OOS is recorded, no further runs are allowed; live deployment is under
construction and Live Paper actions for undeployed portfolios are blocked. There is no unfreeze
or OOS reset.

**"Out-of-sample test has already been evaluated … one-time test".**
OOS was already recorded for this project (`oos_framework` shows whether fixed layer weights or
walk-forward risk optimization was used). No further OOS or optimizing runs are accepted; live
deployment is currently under construction and the project stays frozen forever.

**My backtest starts later than I requested / "Warmup start adjusted".**
Your strategy's `WARMUP_DAYS` (or configured warmup) needed pre-start history that the data
source did not cover. The engine moves the effective start to `data_coverage_start + warmup` and
shows a banner with requested vs effective dates. Lower `WARMUP_DAYS` or request a later start if
appropriate (or extend data coverage via Norgate).

**The result says "Liquidity / capacity limited" with low gross exposure and high cash.**
Orders were clipped by the ADV participation cap, residuals expired, or names fell below the
minimum ADV filter — common for small-cap/low-vol strategies at a large AUM. Adjust AUM,
participation cap/ADV filters, residual expiry/carry, or the universe; check the Rejections &
Execution Exceptions panel for counts/samples.

**A strategy run errors with "Requested dates … do not match project … window".**
Stage buttons send the project's exact split window with `project_id` + `split_stage`. If you
edit dates manually and use a stage, choose **custom dates** (or adjust back to the exact stage
window). While building, custom dates must end on or before Validation end.

**A strategy or notebook says it cannot be edited/deleted.**
It is linked to a frozen or deployed project (409 error), or the active project is frozen. Frozen
projects lock linked artifacts against edits/deletes; the UI shows disabled controls with a
not-allowed cursor and tooltip, and notebook execution/ML saves are locked too. (The project
workspace record itself can still be deleted, preserving linked artifacts.) Intentional and
irreversible for the artifacts while the lock applies.

**Live rebalance submit button is disabled / orders not placed.**
Live deployment is under construction: preview/rebalance/confirm is blocked for any portfolio
linked to a project that is not deployed (including frozen projects) with backend rejection and
disabled controls. When live is re-enabled, type exactly `confirm trades` into the confirmation
input to enable **Submit Rebalance (Paper)**; for agent-staged actions, use **Confirm & Submit
(Paper)** in Pending
Confirmations before the 24h expiry. If an order is rejected, check market hours and the MOC
cutoff (~15:45 ET) — cancels are also refused by IBKR past the cutoff.

**Some account rows or reconciliation entries are missing/limited.**
Reconciliation is session-scoped where IBKR does not provide synchronous historical activity;
pre-existing/external positions are informational and missing commissions are reported as null,
never assumed 0. P&L "Yesterday" is an estimate, not a broker figure.

**Settings shows a leverage warning.**
`max gross leverage > 1` requires both margin borrowing and the revolver facility to be enabled
so the accounting engine can fund/draw excess exposure while preserving the 2% free-cash floor.
Enable both or reduce leverage to 1.0x.

**A live rebalance preview says 0 trades ("already at target").**
Your account holdings already match the portfolio's target weights within whole-share rounding.

**How do I get a fresh result report?**
Re-run the backtest/portfolio/optimization (only the latest run is stored — each successful run
replaces previous artifacts). Then download CSV zip / Excel / one of the three PDF templates from
the result toolbar.

**Can I keep multiple backtests or compare runs?**
There is no run-history archive; save strategies/portfolios, run one at a time, and export the
report if you need a snapshot.

**Is my market data stored on disk?**
No. Only app-owned metadata/ledger/blotter/model artifacts are persisted; prices/membership are
fetched per run in memory from NDU.

---

## 15. Where to go next

- Learn to write and tune strategies: [docs/WRITING_STRATEGIES.md](WRITING_STRATEGIES.md)
- Understand the ledger, cash/shorts/futures and Norgate specifics:
  [docs/ACCOUNTING.md](ACCOUNTING.md)
- Use the ML helpers and saved model artifacts: [docs/ML_FRAMEWORK.md](ML_FRAMEWORK.md)
- Integrate coding agents / MCP clients: [docs/AGENT_GUIDE.md](AGENT_GUIDE.md) and
  [docs/MCP.md](MCP.md)
- REST endpoint details: [docs/API.md](API.md) or `http://localhost:8000/docs`
