# Heimdall Agent & MCP Guide

A practical guide for AI/coding agents, MCP clients, and automation working against a local
Heimdall instance. It explains how to connect, what each tool/resource can and cannot do, the
project + OOS workflow rules the server enforces, and the safety boundaries you must respect.

Companion references:

- [docs/MCP.md](MCP.md) — MCP server design notes, phase history, Docker details
- [docs/API.md](API.md) — full REST reference (Swagger at `http://localhost:8000/docs`)
- [docs/USER_GUIDE.md](USER_GUIDE.md) — operator guide to the UI and concepts
- [docs/ML_FRAMEWORK.md](ML_FRAMEWORK.md) — `ml` helpers and model artifacts
- [docs/ACCOUNTING.md](ACCOUNTING.md) — ledger/accounting engine details
- [docs/WRITING_STRATEGIES.md](WRITING_STRATEGIES.md) — strategy contract

---

## 1. Safety contract (read this first)

Heimdall is a single-operator, localhost-bound research terminal. The server enforces several
guardrails, but an agent must also act conservatively:

1. **You can never place orders.** No MCP tool places or modifies orders. The only
   broker-touching tool is `cancel_all_orders`, which is **remove-only**, cancels every open
   order on the paper account (including orders from other clients), and is audited. Use it
   only when the human explicitly asks. Live rebalancing is two-step: an agent may stage a
   preview with `preview_rebalance` (writes a pending action); **only a human** can confirm it
   in `/live` or `/assistant` (`POST /api/agent/confirm`, recomputed fresh at confirm time).
   Never call confirm/cancel-pending/agent-chat endpoints on the human's behalf to bypass that
   handoff, and never call the live `/rebalance` REST endpoint directly unless the human
   explicitly asked you to submit a paper rebalance.
2. **Respect the OOS discipline.** Out-of-sample data is hidden in accounting, research
   notebooks/explorer, strategies, portfolio and optimization while a project is `building` **and**
   while it is `frozen` before its one-time OOS test is recorded (`oos_evaluated=false`). Always
   pass `project_id`/`split_stage`; never try to work around the cap by omitting `project_id`,
   using another project, or querying dates at/after OOS start. OOS is one-time through either
   (a) fixed layer weights on the saved layered portfolio in Portfolio & Layers (risk optimization
   ignored) or (b) walk-forward Risk & Optimization OOS if a Validation optimization was recorded
   before freezing. Whichever runs first records `oos_framework` and locks the project forever;
   there is no reset/unfreeze. Dates are immutable once a project is created.
3. **Respect lifecycle locks.** Frozen/deployed projects reject brief/link edits, linked
   strategy/notebook/portfolio edits and deletes, and the project itself cannot be deleted
   (409 / tool error). Notebook execution for a frozen project context is read-only (no ML model
   save/overwrite). Live Paper preview/rebalance/confirm and live risk endpoints reject portfolios
   linked to a project whose status is not `deployed` (live deployment is under construction).
   `freeze_project` and `deploy_project` are irreversible lifecycle transitions — only call them
   when the human has asked and the freeze checklist is satisfied; do not deploy while live
   deployment is under construction.
4. **Write tools are opt-in and audited.** `save_strategy`/`update_strategy`/`delete_strategy`,
   project lifecycle writes, and `update_settings` are registered only when
   `HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true`. Every accepted mutation is appended to
   `backend/data/mcp_audit.jsonl` (`/app/data/mcp_audit.jsonl` in Docker). Do not attempt to
   edit or delete that log.
5. **Paper only.** IBKR connectivity is restricted by the `PAPER_PORTS` guard (`4002`, `7497`,
   `4004`); never try to point it at live-money ports.
6. **Compute is bounded.** Heavy legacy/accounting jobs are capped (`HEIMDALL_MAX_CONCURRENT_JOBS`,
   default 2; MCP allows one compute job at a time; background jobs are marked timed out after 15
   minutes; strategy code has a wall-clock deadline checked between days). Keep universes small,
   prefer `run_accounting_backtest` for authoritative results, and don't submit redundant jobs.
7. **Do not persist vendor data externally.** Market data comes from Norgate per run in memory;
   don't dump vendor history to external services. Reports come back base64-encoded from MCP.
8. **Simulated results only.** Never present backtest output as actual performance or investment
   advice.

---

## 2. Transports and how to connect

### 2.1 stdio (default — zero network surface)

A local agent spawns the server as a subprocess. Since you the operator spawn it, no token is
needed.

Native venv:

```bash
cd backend
.venv/Scripts/python -m app.mcp          # Windows
# .venv/bin/python -m app.mcp            # macOS/Linux
```

Docker (recommended when the stack runs under Compose; the backend container need not be
serving HTTP for stdio, just exist):

```bash
docker compose exec -T backend python -m app.mcp
```

Generic MCP client config (`.mcp.json` style):

```json
{
  "mcpServers": {
    "heimdall": {
      "command": "backend/.venv/Scripts/python.exe",
      "args": ["-m", "app.mcp"],
      "env": { "PYTHONPATH": "backend" }
    }
  }
}
```

Docker variant:

```json
{
  "mcpServers": {
    "heimdall": {
      "command": "docker",
      "args": ["compose", "exec", "-T", "backend", "python", "-m", "app.mcp"]
    }
  }
}
```

Claude Code (from repo root):

```bash
claude mcp add --transport stdio heimdall -- \
  backend/.venv/Scripts/python.exe -m app.mcp
```

Tools surface as `mcp__heimdall__<tool>`; the `summarize-strategy` prompt surfaces as
`/mcp__heimdall__summarize-strategy`. If the checkout has `.claude/launch.json` or
`reasonix.toml` (dev-local, gitignored), they already declare the server (`heimdall-mcp` /
`heimdall`). Verify with `claude mcp list` or `/mcp` in an agent session.

### 2.2 HTTP transport (optional, token-gated)

For remote or container-to-container clients. In `backend/.env`:

```dotenv
HEIMDALL_MCP_ENABLE=true
HEIMDALL_MCP_TOKEN=<random bearer token>
```

Restart/recreate the backend container (or restart uvicorn). The streamable-HTTP transport is
mounted at `http://localhost:8000/mcp` and protected by a bearer-token middleware. **With no
token set, HTTP refuses to start; stdio remains the only transport.** Keep the token in
`backend/.env` only — never in a `NEXT_PUBLIC_*` variable. Point your client at
`http://localhost:8000/mcp` with `Authorization: Bearer <HEIMDALL_MCP_TOKEN>`. Prefer stdio when
you don't actually need a network surface.

> Docker note: Compose reads `backend/.env` via `env_file`, and backend app state lives in the
> native `backend_data` volume mounted at `/app/data`. The stdio process inside the backend
> container sees the exact same stores as the HTTP API (`settings.json`, `strategies.json`,
> `portfolios.json`, `projects.json`, `ml_models.json`, `notebooks.json`, `accounting.sqlite`,
> `accounting_runs.sqlite`, `mcp_audit.jsonl`, pending actions, blotter).

---

## 3. Tool, resource and prompt catalog

### 3.1 Always-on read/compute tools

Registered in `backend/app/mcp/tools_read.py`; thin adapters over the same handlers the REST API
uses. Errors come back as `{"error": ...}` (or, for `run_accounting_backtest`,
`{"ok": false, "error": ..., "error_code": ...}`), not raised exceptions.

**Libraries & state**

| Tool | Purpose |
|---|---|
| `list_strategies` / `get_strategy(strategy_id)` | Saved strategy library: name, code, `symbols` or `universe_index`, `layer_type` (`alpha`/`beta`) |
| `list_portfolios` / `get_portfolio(portfolio_id)` | Saved portfolios: sleeves, weights, layer types, benchmark, comparison symbols |
| `list_projects` / `get_project(project_id)` | Project workspaces: immutable `splits`, `status` (`building`/`frozen`/`deployed`), linked ids, OOS evaluation and deployment metadata |
| `list_ml_models` / `get_ml_model(identifier)` | Saved ML model artifact summaries, or one full record including its plain-JSON state (by id or name) |
| `get_settings` | Current global `EngineSettings` |
| `get_data_coverage` | Compatibility/legacy research shape (the app has no persistent market-data cache) |
| `list_universes` | Known index/universe names (legacy research helper) |
| `search_symbols(q, limit=20)` | Prefix search over the symbol catalog (legacy research helper) |

**Legacy fast-engine research tools** (explicitly approximate, not the ledger engine)

| Tool | Purpose |
|---|---|
| `run_backtest(...)` → `get_backtest_result(job_id)` | Background single-strategy backtest on the legacy `BacktestEngine` (metrics, series, costs) |
| `run_portfolio_backtest(sleeves, benchmark_symbol, start, end, ...)` → `get_portfolio_backtest_result(job_id)` | Background multi-sleeve blend from inline sleeve dicts |
| `run_saved_portfolio_backtest(portfolio_id, start, end, ...)` → `get_portfolio_backtest_result(job_id)` | Background blend from a saved portfolio (benchmark defaults to its saved benchmark). Also legacy engine; has **no** `project_id`/`split_stage` OOS enforcement |
| `optimize_portfolio(sleeves, benchmark_symbol, start, end, ...)` → `get_optimize_result(job_id)` | Background sleeve-weight optimization; `optimize_mode` is one of `risk_aversion` / `risk_budget` / `volatility_target` / `min_variance` / `custom` / `treynor_black` |
| `run_strategy(code, start, end, symbols\|universe_index, ...)` | Fast synchronous per-rebalance-day weights (small universes) |
| `get_tear_sheet(format="pdf"\|"excel", code=..., benchmark_symbol=..., start=..., end=..., ...)` | Base64-encoded one-page PDF or Excel tear sheet (recomputes the run) |

**Job pattern:** `run_backtest`, `run_portfolio_backtest`, `run_saved_portfolio_backtest` and
`optimize_portfolio` return `{"job_id", "status": "running"}` immediately; poll with the matching
`get_*_result(job_id)` until done. Only **one** MCP compute job runs at a time — a second submit
while one is running returns an "already running" error. Use this pattern; don't retry-hammer.
Prefer `run_accounting_backtest` when you need the authoritative whole-share ledger result.

**Authoritative accounting engine tools**

| Tool | Purpose |
|---|---|
| `run_accounting_backtest(code, start, end, symbols=None, universe_index=None, lookback_days=0, rebalance_frequency=None, name=None, project_id=None, split_stage=None)` | Synchronous ledger-backed single-strategy backtest using current Settings. Persists the run as the **latest run** (replacing previous artifacts). Returns `{ok, run_id, summary, benchmark, diagnostics, fills_count, rejected_count, events_count}`. Exactly one of `symbols`/`universe_index` required. No orders are placed |
| `get_latest_accounting_run()` | Metadata, summary, benchmark summary, cost totals, trial balance, accounting identity, P&L attribution, trimmed diagnostics for the latest stored run |
| `get_accounting_holdings(date=None)` | Latest run's daily positions, cash breakdown (`operating_cash`, `restricted_cash`, `parked_cash`, `futures_margin_cash`, `free_cash`, `total_cash`), cash subaccounts and margin snapshot |
| `get_accounting_ledger(date_from=None, date_to=None, account=None, page=1, page_size=100)` | Paginated double-entry journal, filterable by date and account prefix |
| `get_accounting_events()` | Latest run's corporate-action / trade event timeline |
| `export_accounting_fact_sheet(format="pdf"\|"csv"\|"excel", template="board_review"\|"ic_pack"\|"fact_sheet")` | Latest run export as `{base64, media_type, filename}`. PDF templates: board_review (default, 10 pages), ic_pack (4 pages), fact_sheet (1 page); `csv` is a zipped CSV bundle; `excel` is an xlsx workbook |

Accounting read/export tools return a clear "No accounting run found yet. Run
`run_accounting_backtest` first." error until a run exists. Only the latest run is retained.

**Validation error codes from `run_accounting_backtest`** include `invalid_date`,
`invalid_date_range`, `invalid_lookback`, `invalid_rebalance_frequency`,
`universe_source_conflict` (both given), `universe_source_missing` (neither),
`project_workflow_blocked` (OOS/lifecycle/split-window rule), and `run_failed`.

### 3.2 Write tools (Phase 2 — opt-in via `HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true`)

Every accepted mutation appends one JSON line to `backend/data/mcp_audit.jsonl`
(`{timestamp, tool, args, operator}`; long strings truncated). Registered from
`backend/app/mcp/tools_write.py`:

| Tool | Purpose |
|---|---|
| `save_strategy(name, code, symbols=None, universe_index=None, layer_type="alpha")` | Create a strategy; exactly one of `symbols` / `universe_index`; `layer_type` is `alpha` or `beta`. Returns the saved strategy with its new `id` |
| `update_strategy(strategy_id, name, code, symbols=None, universe_index=None, layer_type="alpha")` | Full replace (PUT semantics). Rejected if the strategy belongs to a frozen project |
| `delete_strategy(strategy_id)` | Delete a strategy; rejected if linked to a frozen project |
| `create_project(name, description="", start=None, end=None, splits=None, universe_index=None, benchmark_symbol="SPY", notes="")` | Create a project; pass explicit contiguous `splits` or `start`/`end` for a 60/20/20 auto-split. Dates are locked after creation |
| `update_project(project_id, name=None, description=None, universe_index=None, benchmark_symbol=None, notes=None, notebook_ids=None, strategy_ids=None, portfolio_ids=None)` | Partial update of a **building** project's brief/links. Dates are immutable; frozen/deployed reject all updates |
| `freeze_project(project_id)` | Freeze a fully layered project (≥1 linked alpha strategy, exactly 1 linked beta strategy, linked portfolio with alpha+beta sleeves and non-zero total weight). Makes project + linked artifacts immutable and unlocks one-time OOS |
| `deploy_project(project_id)` | Mark a **frozen**, **OOS-evaluated** project deployed to IBKR paper — **do not call while live deployment is pinned/under construction**; UI hides deploy and live actions are blocked for non-deployed linked portfolios |
| `delete_project(project_id)` | Permanently delete the project workspace (linked notebooks/strategies/portfolios are preserved) |
| `update_settings(...)` | Partial update of global defaults (only passed fields change). Curated subset: `rebalance_frequency`, `max_gross_leverage`, `risk_free_rate`, `aum`, `commission_bps`, `slippage_bps`, `mer_annual`, `financing_spread`, `collateral_haircut`, `short_borrow_bps`, `margin_mode`, `allow_revolver`, plus Assistant provider `agent_base_url`, `agent_model`. Reg-T internals, tax defaults and the agent API key are UI-only |

**Important gap:** there is no MCP write tool for portfolios or notebooks. To satisfy freeze you
must create/save a layered portfolio containing the project's alpha and beta sleeves (via the
Portfolio & Layers UI or `POST /api/portfolio-library`), then link it with
`update_project(project_id, portfolio_ids=[...])` if it isn't already linked. Notebooks are
created/executed via Research Lab / `/api/research/*`. Similarly, the one-time OOS portfolio run
is not an MCP tool (see §4).

### 3.3 Live tools (Phase 3 — opt-in via `HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true`)

Enabling this flag registers the live **reads** plus the staging/removal tools
(`backend/app/mcp/tools_live.py`):

| Tool | Purpose |
|---|---|
| `get_live_account()` | Current IBKR paper account snapshot (positions, NAV, buying power) — read-only |
| `get_live_ex_ante_risk(portfolio_id)` | Forecast risk for a saved portfolio's target weights from Norgate history — read-only |
| `get_live_ex_post_performance(benchmark_symbol="SPY")` | Realized account performance vs benchmark from recorded NAV history — read-only |
| `get_live_blotter(limit=100)` | Local trade blotter entries — read-only |
| `preview_rebalance(portfolio_id, min_cash_pct=None, max_gross_leverage=None, idempotency_key=None)` | Computes the exact trade list + estimated cost against current paper holdings and **stages a pending action**; returns `{pending_action_id, status, expires_at, trades, stats, net_liquidation, target_weights, estimated_cost, ...}`. **Places no orders.** `idempotency_key` dedupes a repeated staging call (reusing a key whose action is no longer pending returns an error) |
| `list_pending_actions()` | Pending staged actions awaiting human confirmation, newest first — read-only; no MCP tool can execute or cancel them |
| `cancel_all_orders()` | Cancel **every** open order on the paper account — remove-only, works on orders from other clients too, audited. Best-effort before the ~15:45–15:50 ET MOC cancel cutoff; after that IBKR rejects cancels |

Deliberately **no `submit_rebalance` tool**. The human side lives in `app/api/agent.py`:
`GET /api/agent/pending`, `POST /api/agent/confirm` (atomically claims the action before
submission so a retry cannot double-place), `POST /api/agent/pending/{id}/cancel`. Pending actions
expire after **24 hours**; expired actions cannot be confirmed — re-run the preview.

### 3.4 Resources and prompt

- **Resources** (subscribe/read instead of polling):
  - `heimdall://strategies` — saved strategies
  - `heimdall://projects` — project workspaces
  - `heimdall://ml-models` — saved ML model summaries
  - `heimdall://settings` — global engine settings
  - `heimdall://data-coverage` — compatibility data-coverage shape
- **Prompt**: `summarize-strategy(code)` — asks the model to explain a strategy's signal,
  weighting and risks before running it.

---

## 4. Project lifecycle tool workflows

Lifecycle: **`building` → `frozen` → `deployed`** (all transitions irreversible; there is no
OOS reset).

### 4.1 Create a project

```json
create_project(
  name="TSX Momentum Study",
  description="Momentum in the S&P/TSX 60",
  splits={
    "train":      {"start": "2025-06-02", "end": "2026-03-04"},
    "validation": {"start": "2026-03-05", "end": "2026-07-21"},
    "oos":        {"start": "2026-07-22", "end": "2026-12-15"}
  },
  universe_index="S&P TSX 60",
  benchmark_symbol="$SPTSX60TR.ca"
)
```

- Splits must be **contiguous**: `validation.start` is the day after `train.end`, and
  `oos.start` the day after `validation.end`; each range's start ≤ end. Alternatively pass
  `start`/`end` (auto 60/20/20 split) or neither (defaults).
- **Dates are locked at creation.** `update_project` has no date fields, and any PUT touching
  `start`/`end`/`splits` returns 409.

### 4.2 Link artifacts while building

1. `save_strategy(name, code, symbols|universe_index, layer_type="alpha"|"beta")` for each fund.
2. `update_project(project_id, strategy_ids=[...])` to link them (the UI auto-links on save; MCP
   does not auto-link, so do it explicitly).
3. Build and save a layered portfolio containing at least one alpha sleeve and the single beta
   sleeve with weights summing (abs) > 0. No MCP tool creates portfolios — use the UI or
   `POST /api/portfolio-library` (sleeve payload: `name, code, symbols|universe_index, weight,
   layer_type`; `benchmark_symbol`; at most one beta sleeve per portfolio).
4. `update_project(project_id, portfolio_ids=[portfolio_id])`.

### 4.3 Check whether a project can freeze

`get_project(project_id)` returns `status`, `splits`, `notebook_ids`, `strategy_ids`,
`portfolio_ids`, `oos_evaluated`. Inspect linked strategies (`get_strategy`) and portfolios
(`get_portfolio`). Freeze requires **all** of:

- ≥ 1 linked strategy with `layer_type == "alpha"`;
- **exactly 1** linked strategy with `layer_type == "beta"`;
- ≥ 1 linked portfolio with at least one alpha sleeve, at least one beta sleeve, and
  `sum(abs(sleeve.weight)) > 0`.

If any fails, `freeze_project` returns `{"error": "..."}` explaining what is missing. Fix it
(while still building) before retrying.

### 4.4 Freeze (irreversible)

`freeze_project(project_id)` sets `status="frozen"` and `frozen_at`. Effects enforced by the
server:

- Project brief/links and linked notebooks, strategies, portfolios become immutable — edits/deletes
  return 409 / tool errors. Notebook execution in a frozen project context cannot save/overwrite
  ML model artifacts (`ml.save_model` disabled; `load_model`/`list_models` remain read-only).
- All normal runs with this `project_id` are rejected (`project_workflow_blocked` / "Project is
  frozen and deploy-only; only the one-time OOS test on the full layered portfolio is available
  before deployment.").
- The **one-time OOS choice** unlocks on the saved linked layered portfolio only (see §4.5/§5.3):
  fixed-layer portfolio OOS (optimization ignored), or—if a Validation optimization run was
  recorded while building—the walk-forward Risk & Optimization OOS.

### 4.5 Run the one-time OOS (not via MCP)

There is no MCP portfolio-accounting tool, so the frozen OOS run is done by the human in
Portfolio & Layers or Risk & Optimization. `run_accounting_backtest` is a single-strategy path and
always rejects OOS (`allow_oos=false`). Fixed-layer OOS uses
`POST /api/accounting/portfolio/run` (or `/portfolio/start`) with `project_id`,
`split_stage="oos"` and the saved linked portfolio's sleeves. Optimized OOS uses
`POST /api/accounting/optimize` (or `/optimize/start`) with `project_id`, `split_stage="oos"`,
`optimize_mode="target_te"`, a `target_tracking_error` matching the recorded validation
optimization, and the saved linked portfolio's sleeves. Requirements enforced:

- Request `start`/`end` must exactly equal `project.splits.oos` (validated against the project
  split window).
- Project must be `frozen` and not yet `oos_evaluated`.
- Request sleeves must match a linked saved portfolio's sleeve signature that has both alpha and
  beta layers.
- For optimized OOS (`oos_kind="optimize"`), `project.validation_optimization_run_id` must be
  present (a Validation optimization must have been run while building) and the request's
  `optimize_mode`, `target_tracking_error` and `allocation_rebalance_frequency` must match the
  recorded Validation optimization settings. Fixed-layer portfolio OOS requires no validation
  optimization — risk optimization is treated as ignored/skipped.
- On success the API records `oos_evaluated=true`, `oos_evaluated_at`, run id/kind/name,
  `oos_framework` (`fixed_layers` or `risk_optimization`) and a compact summary. Repeat OOS runs
  through either path return "Out-of-sample test has already been evaluated …".
- If the OOS run fails (`ok: false`), nothing is recorded and the test remains available.

### 4.6 Deploy (pinned — live deployment under construction)

The deploy endpoint still sets `status="deployed"`, `deployed_at`, and `deployment` metadata
(`mode: "ibkr_paper"`, linked `portfolio_id`, `oos_evaluation_run_id`) after OOS, but the Project
Home UI intentionally replaces the deploy button with a disabled “Live deployment under
construction” notice. Do not deploy or submit IBKR orders while live deployment is pinned. Live
Paper preview/rebalance/confirm and live risk endpoints reject portfolios linked to projects
whose status is not `deployed` (the frozen project’s portfolio cannot reach IBKR). Live Paper
pre-selects the deployed/linked portfolio only for deployed projects; order placement still
requires human confirmation in the UI when live is re-enabled.

### 4.7 Delete

`delete_project(project_id)` is allowed only while the project is `building`; it removes the
project workspace only — linked notebooks, strategies and portfolios remain in their libraries.
Frozen/deployed projects are locked forever and return an error/409. The UI asks the human to
type the project name; as an agent, only call this when explicitly instructed.

---

## 5. Accounting backtests and OOS constraints

### 5.1 `run_accounting_backtest` with `project_id` + `split_stage`

- `split_stage` is `"train"`, `"validation"`, or `"oos"`; it **requires** `project_id`.
- When `split_stage` is set, `start`/`end` must **exactly match** that project's split window;
  otherwise `project_workflow_blocked` with a message like "Requested dates … do not match
  project validation window …".
- With `project_id` but no `split_stage` (custom dates):
  - While `building`, dates are accepted as long as `end < splits.oos.start` (i.e. on or before
    Validation end). Any request ending on/after OOS start is rejected with "OOS data is locked
    until the project is frozen…".
  - Once `frozen`/`deployed`, any request with `project_id` and a stage other than `oos` is
    rejected (deploy-only).
- **While building**:
  - `split_stage="train"` and `split_stage="validation"` are allowed.
  - `split_stage="oos"` is rejected (`project_workflow_blocked`, "OOS data is locked…").
- **After freeze**:
  - `run_accounting_backtest` with `project_id` is always rejected for train/validation/custom
    (`allow_oos=false`), and even `split_stage="oos"` is rejected because single-strategy OOS is
    not permitted — OOS only runs on the full layered portfolio via the portfolio accounting
    path. Don't try to use it as an OOS shortcut.
- Runs with `project_id` + stage records `diagnostics.research_window = {project_id, split_stage}`.
- Successful runs replace the latest accounting run entirely (persisted artifacts, exports).

Example (building project, validation stage):

```json
run_accounting_backtest(
  code="def on_rebalance(snapshot): ...",
  symbols=None,
  universe_index="S&P TSX 60",
  start="2026-03-05",
  end="2026-07-21",
  project_id="<id>",
  split_stage="validation"
)
```

Then read results with `get_latest_accounting_run()`, `get_accounting_holdings(date=...)`,
`get_accounting_ledger(...)`, `get_accounting_events()`, and
`export_accounting_fact_sheet(format="pdf", template="fact_sheet")`.

### 5.2 OOS data hiding beyond accounting

OOS data is hidden in Research Lab too while a project is `building` **and** while it is `frozen`
before its one-time OOS test is recorded: notebook execution and explorer requests with
`project_id` are capped at Validation end via `data_access_limit`. Clients calling
`/api/research/*` with `project_id` get 403/errors past Validation end. Don't pass a different/no
`project_id` to look at OOS data for a project that hasn't completed its one-time OOS test — that
defeats the research integrity gate. After `oos_evaluated=true`, normal data access is allowed
for read-only inspection, but the project is frozen forever and linked notebooks/strategies/
portfolios remain immutable.

### 5.3 Frozen one-time OOS paths (for human / REST callers)

**Fixed-layer OOS (risk optimization ignored/skipped):**
`POST /api/accounting/portfolio/run` (or `/portfolio/start` + job poll) with:

```json
{
  "sleeves": [{"name": "...", "code": "...", "symbols": null, "universe_index": "...", "weight": 0.7}, "..."],
  "start": "<splits.oos.start>",
  "end": "<splits.oos.end>",
  "project_id": "<id>",
  "split_stage": "oos"
}
```

**Optimized walk-forward OOS (requires a recorded Validation optimization):**
`POST /api/accounting/optimize` (or `/optimize/start` + job poll) with the same linked sleeves,
`start`/`end` = OOS window, `project_id`, `split_stage="oos"`, `optimize_mode="target_te"` and the
validation target TE. The request is rejected if `project.validation_optimization_run_id` is
missing. The response’s `diagnostics.optimization` contains `weight_history` (decision date,
T+1 execution date, estimation window strictly before the decision, per-decision weights,
ex-ante TE, expected return/vol, basis), `initial/final/average_sleeve_weights`,
`ex_ante_tracking_error` (latest + avg/max), `ex_post_tracking_error` vs benchmark, and
`sleeve_metrics` (return, vol, Sharpe, realized IR, active return/risk, approximate IC, breadth,
effective breadth, implied IR) explaining time-varying sleeve weights.

The sleeves must match the linked saved layered portfolio (alpha + beta sleeves). A successful
response records the one-time OOS evaluation (`oos_framework="fixed_layers"` or
`"risk_optimization"`) on the project; export the resulting run from the UI or
`/api/accounting/runs/{run_id}/export`.

---

## 6. Saved ML model reads

- Agents can inspect model artifacts with `list_ml_models()` (summaries: `id`, `name`,
  `description`, `model_type`, `label_column`, `feature_columns`, `n_features`, `metrics`,
  timestamps) and `get_ml_model(identifier)` (full record including the plain-JSON `artifact`:
  label column, feature columns, scaler mean/scale, coefficients, intercept, estimator
  hyperparameters — **no pickle or executable code**).
- Artifacts are created only by a human in Research Lab notebooks via
  `ml.save_model(name, model, description=..., metrics=..., overwrite=False)` (not exposed to the
  strategy sandbox or MCP). MCP has no model-write tool.
- Strategy Console / OOS / live strategy code can load them read-only via `ml.load_model(name)`
  (`.fit()` raises) and `ml.list_models()`; the strategy sandbox deliberately omits
  `ml.save_model`.
- REST reads/deletes: `GET /api/ml-models`, `GET /api/ml-models/{id_or_name}`,
  `DELETE /api/ml-models/{id_or_name}`. Resource: `heimdall://ml-models`.
- Read-only workflow rule: a saved model is a frozen feature spec + coefficients. Loading it in
  OOS/live code must not retrain it; create a fresh `ml.CrossSectionalModel` in a notebook if you
  need a new model.

---

## 7. Recommended agent workflows

### 7.1 Orientation

1. `list_projects()` and `get_project(id)` if working in a project context.
2. `get_settings()` for current defaults (base currency, AUM, leverage/cash floor, costs).
3. `list_strategies()` / `get_strategy(id)`, `list_portfolios()` / `get_portfolio(id)`,
   `list_ml_models()`.
4. `summarize-strategy(code=...)` (prompt) before running unfamiliar code.

### 7.2 Build + research within a project

1. `create_project(...)` with explicit contiguous splits (or `start`/`end`).
2. `save_strategy(..., layer_type="alpha"|"beta")` for each fund; `update_project(project_id,
   strategy_ids=[...])`.
3. Run train/validation accounting backtests with `run_accounting_backtest(project_id=...,
   split_stage="train"|"validation", start=<exact window start>, end=<exact window end>)`.
4. Inspect with `get_latest_accounting_run()` and the holdings/ledger/events/export tools.
5. Tell the human to layer/save the portfolio in Portfolio & Layers (or use the REST
   `/api/portfolio-library`), then link via `update_project(portfolio_ids=[...])`.
6. Only on explicit instruction and once the checklist passes: `freeze_project(project_id)`.
7. The human runs one one-time OOS route (fixed layers in Portfolio & Layers or walk-forward
   Risk & Optimization if a Validation optimization was recorded). Live deployment is under
   construction and pinned: do not call `deploy_project` or stage live orders while pinned.

### 7.3 Live paper staging

1. Confirm `HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true` and a saved portfolio id.
2. Optional reads: `get_live_account()`, `get_live_ex_ante_risk(portfolio_id)`,
   `get_live_ex_post_performance(...)`, `get_live_blotter()`.
3. `preview_rebalance(portfolio_id=..., idempotency_key="<unique key>")` — review the returned
   trades/cost with the human. **Do not** call confirm endpoints.
4. The human confirms or dismisses in `/live` or `/assistant` → Pending Confirmations. After
   confirmation, check `get_live_account()` / `get_live_blotter()` to verify.
5. `cancel_all_orders()` only if the human explicitly requests the panic cancel.

### 7.4 Settings changes

`update_settings(...)` partially updates only the fields passed. Prefer minimal changes, state
exactly what you changed, and mention the audit log. Avoid changing leverage/cost defaults
without explicit instruction; Reg-T/tax fields are not reachable via MCP.

---

## 8. Configuration reference (`backend/.env`, all `HEIMDALL_` prefixed)

Backend configuration uses `pydantic-settings` with env prefix `HEIMDALL_` and file
`backend/.env` (gitignored). Compose also passes `backend/.env` via `env_file`.

### MCP & agent

| Key | Default | Meaning |
|---|---|---|
| `HEIMDALL_MCP_ENABLE` | `false` | Mount the token-gated streamable-HTTP MCP transport at `/mcp` |
| `HEIMDALL_MCP_TOKEN` | *(empty)* | Bearer token for HTTP; empty = HTTP refuses to start (stdio still available) |
| `HEIMDALL_MCP_ENABLE_WRITE_TOOLS` | `false` | Register write tools + audit log |
| `HEIMDALL_MCP_ENABLE_LIVE_TOOLS` | `false` | Register live reads + `preview_rebalance`, `list_pending_actions`, `cancel_all_orders` |
| `HEIMDALL_MAX_CONCURRENT_JOBS` | `2` | Global cap on concurrent background jobs |
| `HEIMDALL_AGENT_API_KEY` | *(empty)* | API key for the in-app `/assistant` OpenAI-compatible chat loop; empty disables `/api/agent/chat` |
| `HEIMDALL_AGENT_BASE_URL` | `https://api.openai.com/v1` | Chat-completions base URL (any OpenAI-compatible provider, e.g. local ollama) |
| `HEIMDALL_AGENT_MODEL` | `gpt-4o-mini` | Model name for the assistant |
| `NEXT_PUBLIC_AGENT_ENABLED` *(frontend build-time)* | unset | Shows the Assistant nav link at `/assistant` (the API independently requires a key) |

### Broker (IBKR paper)

| Key | Default | Meaning |
|---|---|---|
| `HEIMDALL_IBKR_HOST` | `127.0.0.1` (Compose sets `ibgateway`) | Gateway/TWS host socket |
| `HEIMDALL_IBKR_PORT` | `4002` (Compose sets `4004`) | Must be in `PAPER_PORTS = {4002, 7497, 4004}`; live ports refused |
| `HEIMDALL_IBKR_CLIENT_ID_BASE` | `1000` | Start of client-id pool |
| `HEIMDALL_IBKR_CLIENT_ID_POOL_SIZE` | `8` | Pool size; raise only if concurrent usage exhausts it |

### Data / NDU

| Key | Default | Meaning |
|---|---|---|
| `HEIMDALL_NORGATE_API_URL` | package default (`http://localhost:38889/api/v1/`) | NDU HTTP base; Compose sets `http://host.docker.internal:38889/api/v1/` |
| `HEIMDALL_NORGATE_MAX_WORKERS` | settings/12 | Parallel Norgate fetches per in-memory run |
| `HEIMDALL_NDU_AUTO_START` | `true` | Try to launch NDU in background at startup / on demand |
| `HEIMDALL_NDU_EXE_PATH` | `C:\Program Files\Norgate Data Updater\bin\dataupdater.norgate.exe` | Native Windows/WSL launch path |
| `HEIMDALL_NDU_SUPERVISOR_URL` | *(empty; Compose sets `http://host.docker.internal:38890`)* | Host helper URL for Docker auto-start |
| `HEIMDALL_NDU_SUPERVISOR_TOKEN` | *(empty)* | Optional shared token for the supervisor |
| `HEIMDALL_NDU_START_TIMEOUT_SECONDS` | `60` | Poll timeout waiting for NDU to answer |
| `HEIMDALL_AUTO_SYNC_ENABLED` | `false` | Legacy cache auto-sync (obsolete; no market-data cache exists) |

### Other backend settings

| Key | Default | Meaning |
|---|---|---|
| `HEIMDALL_NAV_SNAPSHOT_ENABLED` | `true` | Weekday EOD NAV snapshot daemon thread |
| `HEIMDALL_NAV_SNAPSHOT_TIME_UTC` | `21:05` | UTC HH:MM capture time (after US close) |
| `HEIMDALL_NAV_SNAPSHOT_CHECK_INTERVAL_SECONDS` | `60` | How often the daemon checks |
| `HEIMDALL_CORS_ORIGINS` | `["http://localhost:3000","http://127.0.0.1:3000"]` | JSON list of allowed browser origins |

Frontend build-time env: `NEXT_PUBLIC_API_URL` (default `http://localhost:8000/api`) and
`NEXT_PUBLIC_AGENT_ENABLED`. Never put secrets (MCP token, agent API key, IBKR credentials) in
`NEXT_PUBLIC_*`.

---

## 9. Error handling & REST fallbacks

- MCP tools never raise for expected failures; check for an `"error"` key (and for
  `run_accounting_backtest`, `ok: false` with `error_code`). Don't loop blindly on errors —
  inspect the message (e.g., missing alpha/beta for freeze, locked OOS, unknown id, no accounting
  run yet, conflicting universe source).
- Reports/exports are base64 in MCP responses; decode before writing to a file.
- For operations without an MCP tool — creating/editing saved portfolios, saving/executing
  notebooks, the frozen one-time OOS portfolio run, live preview/rebalance submission — use the
  UI (human) or the matching REST endpoint in [docs/API.md](API.md). Remember the human-approval
  boundary for anything broker-touching.
- Local API base for scripts: `http://localhost:8000/api`. Accounting runs accept background
  variants `/accounting/{backtest,portfolio,optimize}/start` → poll
  `/accounting/jobs/{job_id}` with the same request bodies and OOS enforcement as the synchronous
  endpoints.
- When in doubt, run only read-only calls and hand the human exact next steps.
