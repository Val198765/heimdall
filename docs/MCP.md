# MCP Server — Model Context Protocol access to Heimdall

Heimdall ships an **MCP server** (per the design in
[AUDIT_PLAN.md §6](AUDIT_PLAN.md#6-mcp-capability-scoping-design-for-later-implementation)):
a local coding assistant or agent can list your saved strategies, check data coverage, run
backtests/optimizations, pull tear sheets, and -- opt-in -- stage live paper rebalances for
human approval, through the exact same handlers the web UI uses, with the same job/poll
pattern and the same single-operator trust model.

## Status

- **Phase 1 (read-only) — implemented.** Includes project workspace reads
  (`list_projects` / `get_project`, with lifecycle status, locked Train/Validation/OOS
  splits, linked artifacts and OOS/deployment state), saved ML model artifact reads
  (`list_ml_models` / `get_ml_model`), plus the accounting tools, 5 resources
  (`heimdall://projects`, `heimdall://ml-models` included) and 1 prompt.
- **Phase 2 (write tools) — implemented.** `save_strategy` / `update_strategy` /
  `delete_strategy` (with `layer_type: alpha | beta`), project lifecycle writes
  (`create_project` / `update_project` / `freeze_project` / `deploy_project` /
  `delete_project`) and `update_settings`, gated behind `HEIMDALL_MCP_ENABLE_WRITE_TOOLS`
  (default **off**), every accepted mutation recorded to an append-only audit log
  (`backend/data/mcp_audit.jsonl`). Project dates are immutable; frozen projects reject
  artifact/project edits; OOS locking and freeze/deploy rules apply to MCP exactly as in the
  REST API/UI. `update_settings` exposes a curated subset of engine settings only (see below).
- **Phase 3 (live gating) — implemented 2026-08-08.** Behind `HEIMDALL_MCP_ENABLE_LIVE_TOOLS`
  (default **off**): the live *reads* plus `preview_rebalance` / `list_pending_actions`, and
  `cancel_all_orders` (added 2026-08-08 at the operator's request — **remove-only**: it can
  never place or modify an order, is the panic button for a bad staged submission, and is
  recorded in the MCP audit log). `preview_rebalance` computes a real trade list and
  **stages it as a pending action** — it never places an order. Only a human click in the
  web UI (`POST /api/agent/confirm`, the "Pending Confirmations" panel in the `/live` and
  `/assistant` pages) executes a staged action, recomputed fresh at confirm time. There is
  deliberately **no** `submit_rebalance` tool.

## Quick start (stdio — the default transport)

A local agent spawns the server as a subprocess; there is zero network surface.

```bash
cd backend
.venv/Scripts/python -m app.mcp
```

Because stdio is spawned by *you* (the trusted operator), it needs no token. Heavy compute
tools (`run_backtest`, `run_portfolio_backtest`, `optimize_portfolio`) follow the REST API's
job pattern: they return `{"job_id", "status": "running"}` immediately, and the matching
`*_result` tool polls. Only **one** MCP compute job runs at a time; a second submit returns
an explicit "already running" error instead of stacking jobs. The global job runner also caps
concurrent execution (`HEIMDALL_MAX_CONCURRENT_JOBS`, default 2).

### Connecting Claude Code

If this checkout has `.claude/launch.json` (it is dev-local config, gitignored — see the
repo's `.gitignore`), it already declares the server (name `heimdall-mcp`,
`backend/.venv/Scripts/python.exe -m app.mcp`, `cwd: backend`), so Claude Code can launch it
from the project's launch configurations. In a fresh clone, register it directly:

```bash
claude mcp add --transport stdio heimdall -- \
  backend/.venv/Scripts/python.exe -m app.mcp
# (run from the repo root; Claude Code sets the cwd from the project)
```

Verify with `claude mcp list` (expect `✔ Connected`) or `/mcp` inside a session. Tools
surface as `mcp__heimdall__run_backtest` etc.; the `summarize-strategy` prompt shows up as
`/mcp__heimdall__summarize-strategy`.

### Connecting Reasonix (this workspace)

`reasonix.toml` (dev-local, gitignored — recreate it in a fresh clone) declares the same
server as a `[[plugins]]` entry (`heimdall`), so Reasonix connects automatically at session
start (config precedence: `reasonix.toml` overrides `.mcp.json`). Tools surface as `mcp__heimdall__<tool>`; `/mcp` lists connection status. The
backend and frontend dev servers are plain bash launches and need no config:

```bash
backend/.venv/Scripts/python -m uvicorn app.main:app --app-dir backend --port 8010   # API
npm run dev --prefix frontend                                                        # UI
```

### Any other MCP client

Point it at `backend/.venv/Scripts/python.exe -m app.mcp` (working directory `backend`, or
`PYTHONPATH=backend` from the repo root). If the client supports `.mcp.json`, a project
`.mcp.json` entry works too:

```json
{ "mcpServers": { "heimdall": { "command": "backend/.venv/Scripts/python.exe",
                                 "args": ["-m", "app.mcp"], "env": { "PYTHONPATH": "backend" } } } }
```

## HTTP transport (optional, token-gated)

Not needed for local agents, but available for remote clients:

```bash
# backend/.env
HEIMDALL_MCP_ENABLE=true
HEIMDALL_MCP_TOKEN=<random bearer token>   # empty token = HTTP refuses to start
```

The server then mounts the streamable-HTTP transport at `/mcp` on the FastAPI app
(`app.mount("/mcp", build_http_app())` in `main.py`), protected by a bearer-token check.
With no token set, only stdio is available. The token lives in `backend/.env` only — never a
`NEXT_PUBLIC_*` variable.

## Tools (Phase 1, read-only)

| Tool | What it does |
|---|---|
| `list_strategies` / `get_strategy` | Saved strategy library (name, code, universe source, `layer_type` alpha/beta) |
| `list_portfolios` / `get_portfolio` | Saved portfolio library (sleeves, weights, layer types, benchmark), or one by id |
| `list_projects` / `get_project` | Project workspaces: immutable splits, status (`building`/`frozen`/`deployed`), linked artifacts, OOS evaluation and deployment metadata |
| `list_ml_models` / `get_ml_model` | Saved ML model artifact summaries, or one full artifact by id/name (JSON feature spec + scaler + coefficients, no pickle); created via `ml.save_model` in Research Lab notebooks |
| `get_settings` | Current global engine settings (cost model defaults, margin mode) |
| `get_data_coverage` | What price/membership/classification data is cached + date range |
| `list_universes` | Known index universes, cached or not |
| `search_symbols` | Prefix search over the cached symbol universe |
| `run_backtest` / `get_backtest_result` | Strategy backtest (job) + poll; full metrics, series, costs |
| `run_portfolio_backtest` / `get_portfolio_backtest_result` | Multi-sleeve blend from **inline sleeve dicts** (job) + poll |
| `run_saved_portfolio_backtest` | Multi-sleeve blend from a **saved library portfolio** (job) — same poll tool |
| `optimize_portfolio` / `get_optimize_result` | Sleeve-weight optimization (job) + poll |
| `run_strategy` | Fast synchronous per-rebalance-day weights (small universes) |
| `get_tear_sheet` | One-page PDF or Excel workbook, base64-encoded |
| `run_accounting_backtest` | Authoritative ledger-backed backtest (synchronous) using current settings; persists the run as the **latest run** (replacing previous artifacts). Optional `project_id` + `split_stage` (`train`/`validation`/`oos`) enforces project split windows and the OOS lock (OOS is blocked while building, one-time after freeze). Returns `{ok, run_id, summary, benchmark, diagnostics, fills_count, rejected_count, events_count}`; validation errors include a clean `error_code` (e.g. both/neither `symbols`/`universe_index`, or `project_workflow_blocked`) |
| `get_latest_accounting_run` | Metadata, summary, benchmark summary and trimmed result summary for the latest stored accounting run |
| `get_accounting_holdings` | Latest run's daily holdings, cash (operating/parked/restricted/free) and margin snapshot, optionally for a specific `date` |
| `get_accounting_ledger` | Latest run's double-entry ledger, paginated and filterable by date range and account prefix |
| `get_accounting_events` | Latest run's corporate-action/trade event timeline |
| `export_accounting_fact_sheet` | Latest run export as base64 `{base64, media_type, filename}`: `pdf` with `template=board_review` (default, 10-page Board review) / `ic_pack` (4 pages) / `fact_sheet` (1 page), `csv` zipped CSV bundle, or `excel` workbook |

These accounting tools are read-only / compute-only — they never place or stage orders. Only
the latest accounting run is retained (`backend/data/accounting_runs.sqlite`); re-run
`run_accounting_backtest` to replace it. The read/export tools report a clear "no accounting
run yet" error until one has been saved.

To backtest a portfolio you've saved in the UI: `list_portfolios` to find its id, then
`run_saved_portfolio_backtest(portfolio_id, start, end)` and poll with
`get_portfolio_backtest_result` — the sleeves come from the saved portfolio (its own benchmark
is used unless you override `benchmark_symbol`).

**Resources:** `heimdall://strategies`, `heimdall://projects`, `heimdall://ml-models`,
`heimdall://settings`, `heimdall://data-coverage` (subscribe instead of poll for the same data
the tools read).

**Prompt:** `summarize-strategy` — ask the model to explain a strategy's code before it runs.

Live reads (`get_live_account`, `get_live_ex_ante_risk`, `get_live_ex_post_performance`,
`get_live_blotter`) are implemented but **off by default** — enable with
`HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true` in `backend/.env`.

## Live tools (Phase 3 — off by default, staging only)

Enabled with `HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true`. The two-step rule: an agent can
*stage* a live rebalance, but **only a human can execute it** (docs/AUDIT_PLAN.md §6.1
"Phase 3" — the failure mode being prevented is a paper order storm, not a live-port
reach; the `PaperGuardError` port guard protects against misconfiguration, this handoff
protects against an LLM deciding to rebalance).

| Tool | What it does |
|---|---|
| `preview_rebalance(portfolio_id, min_cash_pct, max_gross_leverage, idempotency_key)` | Computes the exact MOC trade list + estimated cost against the account's current holdings and **writes a pending action** (`core/pending_actions_store.py`). Returns `{pending_action_id, status: "pending", expires_at, trades, estimated_cost, ...}`. **No order is placed.** A human must confirm in the `/live` or `/assistant` UI (`POST /api/agent/confirm`) for anything to reach the broker; the submission is recomputed fresh at confirm time. `idempotency_key` dedupes repeated calls |
| `list_pending_actions()` | Every staged action awaiting human confirmation, newest first — read-only, no tool can execute or cancel these |
| `cancel_all_orders()` | Cancel EVERY open order on the account — **remove-only** (can never place or modify an order), works on orders from other clients too, recorded in the MCP audit log. Best-effort before the exchange's MOC cancel cutoff (~15:45-15:50 ET); after that IBKR rejects cancels |

There is deliberately **no** `submit_rebalance` tool — placement is human-only. The only
broker-touching tool, `cancel_all_orders`, is remove-only and audited (see the table above).
The human side lives in `app/api/agent.py`: `GET /api/agent/pending`, `POST
/api/agent/confirm` (race-safe: the action is atomically *claimed* before submission, so a
retried confirm can never double-place), `POST /api/agent/pending/{id}/cancel`. Pending
actions expire after 24h (the confirm endpoint refuses expired ones; re-run the preview).

## Write tools (Phase 2 — off by default)

Enabled with `HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true`. Every **accepted** mutation appends one
line to `backend/data/mcp_audit.jsonl` (`{timestamp, tool, args, operator}`) — an append-only,
never-mutated record of what an agent changed and when.

| Tool | What it does |
|---|---|
| `save_strategy(name, code, symbols \| universe_index, layer_type="alpha")` | Add a strategy/fund to the library — **exactly one** of `symbols` / `universe_index` required; `layer_type` is `alpha` or `beta` (single market/passive core); returns the saved strategy with its new `id` |
| `create_project(name, start?, end?, splits?, universe_index?, benchmark_symbol?, notes?)` | Create a project workspace; Train/Validation/OOS dates are locked once created. Explicit `splits` must be contiguous (Train ends the day before Validation starts; Validation ends the day before OOS starts), or pass `start`/`end` for an automatic 60/20/20 split |
| `update_project(project_id, ...)` | Partial update of a building project's brief/links (dates immutable; frozen/deployed projects reject changes) |
| `freeze_project(project_id)` | Freeze a fully layered project (requires alpha fund(s), exactly one beta fund, and a layered portfolio); unlocks one-time OOS and locks all edits |
| `deploy_project(project_id)` | Mark a frozen, OOS-evaluated project deployed to IBKR paper |
| `delete_project(project_id)` | Permanently delete a project workspace |
| `update_strategy(strategy_id, ...)` | Full replace of an existing strategy (same payload rules as save; PUT semantics) |
| `delete_strategy(strategy_id)` | Remove a strategy from the library (never touches engine data or the cache) |
| `update_settings(...)` | **Partial** update of global engine defaults — only the fields you pass change. Exposes a curated subset: `rebalance_frequency`, `max_gross_leverage`, `risk_free_rate`, `aum`, `commission_bps`, `slippage_bps`, `mer_annual`, `financing_spread`, `collateral_haircut`, `short_borrow_bps`, `margin_mode`, `allow_revolver`. Reg-T margin internals and tax defaults stay UI-only (compliance-sensitive) |

## Config keys (`backend/.env`, all `HEIMDALL_` prefixed)

| Key | Default | Meaning |
|---|---|---|
| `HEIMDALL_MCP_ENABLE` | `false` | Mount the HTTP transport on the FastAPI app |
| `HEIMDALL_MCP_TOKEN` | *(empty)* | Bearer token for HTTP; empty = stdio-only |
| `HEIMDALL_MCP_ENABLE_LIVE_TOOLS` | `false` | Register the live-read tools AND the Phase 3 staging tools (`preview_rebalance`, `list_pending_actions`) |
| `HEIMDALL_MCP_ENABLE_WRITE_TOOLS` | `false` | Register the Phase 2 write tools (save/update/delete strategies with `layer_type`, project create/update/freeze/deploy/delete, update_settings) + audit log |
| `HEIMDALL_MAX_CONCURRENT_JOBS` | `2` | Global cap on concurrent background jobs |

## Design notes (from AUDIT_PLAN.md §6)

- **Thin adapters, not engine internals** — every tool calls the same API handler functions
  the REST routes use (`tools_read.py`), so MCP and the web UI can never disagree.
- **Job-based compute** — never a synchronous long run inside a tool call; the 15-minute job
  ceiling and the `max_execution_seconds` strategy deadline apply unchanged.
- **No sync tools exposed** — `scripts/sync_*`/auto-sync triggers stay out of MCP entirely;
  only `core/auto_sync.py` writes the Parquet cache.
- **One MCP compute job at a time** — a semaphore in `mcp/server.py` refuses a second
  `run_backtest` while one is running.
- **Security** — stdio by default (zero network); HTTP binds what FastAPI binds (localhost)
  and requires a bearer token; no auth bypasses the single-operator trust model.
- **Audit trail for writes** — write tools (Phase 2) are opt-in behind
  `HEIMDALL_MCP_ENABLE_WRITE_TOOLS` and every accepted mutation goes to the append-only
  `data/mcp_audit.jsonl`; `update_settings` exposes a curated field subset, and Reg-T/tax
  defaults are deliberately not reachable through MCP.
- Phase 3 (live gating) is **done 2026-08-08**: `tools_live.py` behind the flags above
  (`preview_rebalance` stages a pending action; no submit/cancel tools exist), the durable
  `core/pending_actions_store.py` (TTL, idempotency, atomic claim so confirm executes exactly
  once), `app/api/agent.py` (`/agent/pending`, `/agent/confirm`, `/agent/pending/{id}/cancel`,
  plus the `/agent/chat` loop for the /assistant panel), the Pending Confirmations panel in
  `/live` and `/assistant`, and tests.

## Docker

The MCP server is part of the backend image (`python -m app.mcp` works inside the container
because the `app` package and `mcp==1.9.4` are installed there), so a local agent can keep
using it when the stack runs under `docker compose` — the only thing that changes is *how the
client spawns it*:

**stdio via `docker compose exec` (recommended — keeps the zero-network stdio posture):**

```bash
# backend service must exist (docker compose up -d backend); the uvicorn process itself
# does not need to be running for stdio -- the agent spawns the server on demand.
docker compose exec -T backend python -m app.mcp
```

Register that as the client command instead of `backend/.venv/Scripts/python.exe -m app.mcp`:

```json
{ "mcpServers": { "heimdall": { "command": "docker",
                                 "args": ["compose", "exec", "-T", "backend", "python", "-m", "app.mcp"] } } }
```

(`-T` disables the pseudo-TTY so stdin/stdout stay clean pipes for the stdio protocol.) The
server reads the same `/app/data` (a native Docker volume, not a host directory — see the
README's Docker section) every other in-container process uses.

**HTTP transport (remote/container-to-container access):** the token-gated mount works
unchanged — set `HEIMDALL_MCP_ENABLE=true` and `HEIMDALL_MCP_TOKEN=<token>` in `backend/.env`
(compose passes it via `env_file`), then point any client at `http://localhost:8000/mcp`
with that bearer token. Prefer this only when you actually need remote access — it is a
network surface.

The host-venv registration (`backend/.venv/Scripts/python.exe -m app.mcp`) keeps working for
non-Docker development; the two are interchangeable since both run the same code.

## Testing

```bash
cd backend && .venv/Scripts/python -m pytest tests/test_mcp_tools.py tests/test_mcp_accounting_tools.py -q
```

The tests drive tools directly through `FastMCP.call_tool` against the same `FakeFeed`
fixtures the API tests use, and the accounting tools against a synthetic in-memory source with
an isolated run store, so they're hermetic and fast (no real Norgate/DuckDB dependency).
