# MCP Server — Model Context Protocol access to Heimdall

Heimdall ships a **read-only MCP server** (Phase 1 of the design in
[AUDIT_PLAN.md §6](AUDIT_PLAN.md#6-mcp-capability-scoping-design-for-later-implementation)):
a local coding assistant or agent can list your saved strategies, check data coverage, run
backtests/optimizations, and pull tear sheets — through the exact same handlers the web UI
uses, with the same job/poll pattern and the same single-operator trust model.

## Status

- **Phase 1 (read-only) — implemented.** 17 tools, 3 resources, 1 prompt.
- **Phase 2 (write tools) — implemented.** `save_strategy` / `update_strategy` /
  `delete_strategy` / `update_settings`, gated behind `HEIMDALL_MCP_ENABLE_WRITE_TOOLS`
  (default **off**), every accepted mutation recorded to an append-only audit log
  (`backend/data/mcp_audit.jsonl`). `update_settings` exposes a curated subset of engine
  settings only (see below).
- Phase 3 (live gating) — **not implemented**, gated behind `HEIMDALL_MCP_ENABLE_LIVE_TOOLS`
  (the live *reads* ship; the two-step rebalance *submit* path does not).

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

This repo's `.claude/launch.json` already declares the server (name `heimdall-mcp`,
`backend/.venv/Scripts/python.exe -m app.mcp`, `cwd: backend`), so Claude Code can launch it
from the project's launch configurations. You can also register it directly:

```bash
claude mcp add --transport stdio heimdall -- \
  backend/.venv/Scripts/python.exe -m app.mcp
# (run from the repo root; Claude Code sets the cwd from the project)
```

Verify with `claude mcp list` (expect `✔ Connected`) or `/mcp` inside a session. Tools
surface as `mcp__heimdall__run_backtest` etc.; the `summarize-strategy` prompt shows up as
`/mcp__heimdall__summarize-strategy`.

### Connecting Reasonix (this workspace)

`reasonix.toml` declares the same server as a `[[plugins]]` entry (`heimdall`), so Reasonix
connects automatically at session start (config precedence: `reasonix.toml` overrides
`.mcp.json`). Tools surface as `mcp__heimdall__<tool>`; `/mcp` lists connection status. The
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
| `list_strategies` / `get_strategy` | Saved strategy library (name, code, universe source) |
| `list_portfolios` / `get_portfolio` | Saved portfolio library (sleeves, weights, benchmark), or one by id |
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

To backtest a portfolio you've saved in the UI: `list_portfolios` to find its id, then
`run_saved_portfolio_backtest(portfolio_id, start, end)` and poll with
`get_portfolio_backtest_result` — the sleeves come from the saved portfolio (its own benchmark
is used unless you override `benchmark_symbol`).

**Resources:** `heimdall://strategies`, `heimdall://settings`, `heimdall://data-coverage`
(subscribe instead of poll for the same data the tools read).

**Prompt:** `summarize-strategy` — ask the model to explain a strategy's code before it runs.

Live reads (`get_live_account`, `get_live_ex_ante_risk`, `get_live_ex_post_performance`,
`get_live_blotter`) are implemented but **off by default** — enable with
`HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true` in `backend/.env`.

## Write tools (Phase 2 — off by default)

Enabled with `HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true`. Every **accepted** mutation appends one
line to `backend/data/mcp_audit.jsonl` (`{timestamp, tool, args, operator}`) — an append-only,
never-mutated record of what an agent changed and when.

| Tool | What it does |
|---|---|
| `save_strategy(name, code, symbols \| universe_index)` | Add a strategy to the library — **exactly one** of `symbols` / `universe_index` required; returns the saved strategy with its new `id` |
| `update_strategy(strategy_id, ...)` | Full replace of an existing strategy (same payload rules as save; PUT semantics) |
| `delete_strategy(strategy_id)` | Remove a strategy from the library (never touches engine data or the cache) |
| `update_settings(...)` | **Partial** update of global engine defaults — only the fields you pass change. Exposes a curated subset: `rebalance_frequency`, `max_gross_leverage`, `risk_free_rate`, `aum`, `commission_bps`, `slippage_bps`, `mer_annual`, `financing_spread`, `collateral_haircut`, `short_borrow_bps`, `margin_mode`, `allow_revolver`. Reg-T margin internals and tax defaults stay UI-only (compliance-sensitive) |

## Config keys (`backend/.env`, all `HEIMDALL_` prefixed)

| Key | Default | Meaning |
|---|---|---|
| `HEIMDALL_MCP_ENABLE` | `false` | Mount the HTTP transport on the FastAPI app |
| `HEIMDALL_MCP_TOKEN` | *(empty)* | Bearer token for HTTP; empty = stdio-only |
| `HEIMDALL_MCP_ENABLE_LIVE_TOOLS` | `false` | Register the live-read tools |
| `HEIMDALL_MCP_ENABLE_WRITE_TOOLS` | `false` | Register the Phase 2 write tools (save/update/delete strategies, update_settings) + audit log |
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
- Phase 3 (live gating) will add `tools_live.py` behind the flags above, with two-step
  confirmation for anything that places orders (see §6.3 of the audit plan).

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
server reads the same mounted `./backend/data` stores as the host server would.

**HTTP transport (remote/container-to-container access):** the token-gated mount works
unchanged — set `HEIMDALL_MCP_ENABLE=true` and `HEIMDALL_MCP_TOKEN=<token>` in `backend/.env`
(compose passes it via `env_file`), then point any client at `http://localhost:8000/mcp`
with that bearer token. Prefer this only when you actually need remote access — it is a
network surface.

The host-venv registration (`backend/.venv/Scripts/python.exe -m app.mcp`) keeps working for
non-Docker development; the two are interchangeable since both run the same code.

## Testing

```bash
cd backend && .venv/Scripts/python -m pytest tests/test_mcp_tools.py -q
```

The tests drive tools directly through `FastMCP.call_tool` against the same `FakeFeed`
fixtures the API tests use, so they're hermetic and fast (no real Norgate/DuckDB dependency).
