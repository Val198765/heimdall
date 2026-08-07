# Next Session — Handoff (written 2026-08-06)

Work items queued for the next session, with the details needed to pick up cold. Everything
below is verified current as of commit `665aebb` on `dev`.

## Current state (so you don't re-audit)

- **Backend suite: 480 passing, 0 failing** (`cd backend && .venv/Scripts/python -m pytest -q`).
  (421 baseline + 7 MCP Phase 2 write-tool tests + 52 validation/lock tests this session.)
- **Lint/typecheck clean:** `cd backend && .venv/Scripts/python -m ruff check .` (repo-wide
  baseline = 5 pre-existing errors, all in files untouched by recent work: `app/analytics/
  crowding.py` unused import, `app/engine/backtest.py:145,147` lambdas, `app/engine/
  margin_ledger.py:115` ambiguous `l`, `tests/test_costs.py:77` unused var); `cd frontend &&
  npx eslint .` and `npx tsc --noEmit` both exit 0.
- **GitHub Actions** `.github/workflows/tests.yml` runs backend pytest on `windows-latest`
  and frontend eslint+tsc. Frontend job was failing on 4 lint errors; fixed 2026-08-06
  (see commit `363418d`). Backend job runs the full suite (~75s).
- **Audit status:** Phases A–E done; Phase F #2 (job thread cap), #3 (path-traversal
  guards), #4 (auto-sync lock), and #5 (MCP Phase 1 read-only + Phase 2 write tools) done.
  Phase F #2's rate limiting is **deferred by operator decision**. See `docs/AUDIT_PLAN.md`
  — the status block at §7 and the Phase E/F entries are the current source of truth.
- **Docs are current as of today:** `docs/MCP.md` (17 read tools + 4 write tools),
  `docs/ROADMAP.md` (three dated entries today), `docs/ARCHITECTURE.md` (trust model + MCP),
  `README.md`, `docs/NEXT_SESSION.md` (this file).

## How the MCP server works (context for Phase 2/3)

- Package: `backend/app/mcp/` (`__init__.py`, `server.py`, `tools_read.py`, `__main__.py`).
- Run it: `cd backend && .venv/Scripts/python -m app.mcp` (stdio; `PYTHONPATH=backend` from
  repo root). Dep `mcp==1.9.4` is pinned in `backend/pyproject.toml` and installed in the
  venv.
- `tools_read.py` is thin adapters over the API handlers (`app/api/*`); `READ_TOOLS` /
  `LIVE_READ_TOOLS` dicts at the bottom are the registry. `server.py::build_mcp()` registers
  them via FastMCP, plus `heimdall://` resources and the `summarize-strategy` prompt.
- Heavy compute tools return `{job_id}` and poll via `get_*_result` — they reuse
  `core/jobs.py` (create_job/run_in_background/get_job) and a module-level
  `_active_compute_job_id` semaphore (one MCP compute job at a time, in `tools_read.py`).
- **Known FastMCP gotcha:** bare-list tool returns get split into one content block per
  element — always return `{"key": [...]}` for lists (see `list_strategies`/`list_portfolios`).
- Config keys live in `backend/app/core/config.py` Settings: `mcp_enabled`, `mcp_token`,
  `mcp_enable_write_tools` (unused so far — Phase 2), `mcp_enable_live_tools`
  (unused so far — Phase 3), all `HEIMDALL_` prefixed, read from `backend/.env`.
- Tests: `backend/tests/test_mcp_tools.py` (11 tests) — hermetic via the conftest `client`
  fixture's FakeFeed monkeypatching. Pattern: `build_mcp()` → `asyncio.run(mcp.call_tool(...))`
  → `json.loads(contents[0].text)`; note `_call` helper handles empty-content (empty list).
- Client registration already done: `.claude/launch.json` (`heimdall-mcp`) and
  `reasonix.toml` (`[[plugins]] heimdall`, `PYTHONPATH=backend`).

---

## Work queue (recommended order)

### 1. MCP Phase 2 — write tools ✅ DONE 2026-08-06
Shipped this session: `app/mcp/tools_write.py` (`save_strategy` / `update_strategy` /
`delete_strategy` / `update_settings`), registered only when `settings.mcp_enable_write_tools`
is true; append-only audit log `core/mcp_audit.py` → `backend/data/mcp_audit.jsonl`
(timestamp, tool, args, operator; every accepted mutation); `update_settings` is a partial
update over a curated 12-field subset (Reg-T margins and tax defaults NOT exposed). 7 new
tests in `tests/test_mcp_tools.py` (18 total). Docs: `docs/MCP.md`, AUDIT_PLAN §6.5 P2 +
Phase F #5, README, ROADMAP. **Gotcha that bit this session:** FastMCP's tool-signature
introspection crashes on string annotations — `tools_write.py` deliberately has **no**
`from __future__ import annotations` (tools_read.py never had it).

### 2. MCP Phase 3 — live gating (next MCP work; after docker/security)

Per `docs/AUDIT_PLAN.md` §6.1 "Phase 3" and §6.5 item 3.

**Goal:** live/paper account reads + safe two-step rebalance submission.

**Details:**
- `tools_live.py` gated on `settings.mcp_enable_live_tools` (default `False`, defined).
  Note: the four read-only live tools (`get_live_account`, `get_live_ex_ante_risk`,
  `get_live_ex_post_performance`, `get_live_blotter`) already exist in `tools_read.py` and
  are registered when the flag is on — Phase 3's new work is the *submit* path, not the reads.
- **`submit_rebalance` must be two-step, never a plain tool** (audit §6.1/§6.3):
  1. `preview_rebalance(portfolio_id)` → computes trades + estimated cost, returns
     `{pending_confirmation, trades, estimated_cost}` and writes to a new
     `core/pending_actions_store.py` (append-only, idempotency key).
  2. Only a human click in the `/live` UI executes it — a new `api/agent.py` endpoint
     (`POST /api/agent/confirm`) that the frontend `/assistant` panel calls.
- `cancel_all_orders` stays out of MCP entirely (panic button).
- The `PaperGuardError` port guard (`live/execution.py:48,133`) protects against
  misconfiguration, NOT against an LLM deciding to rebalance — the two-step confirmation is
  the real control. Failure mode being prevented: a paper order storm.
- Tests: extend `tests/test_mcp_tools.py` + `tests/test_api_live.py` with
  `FakeIBKRExecutionAdapter` (already in conftest). Verify preview writes the pending store
  and confirm executes exactly once (idempotency key).
- Update `docs/MCP.md`, `docs/AUDIT_PLAN.md`, README.

### 3. Phase F security items ✅ DONE 2026-08-06 (rate limiting deliberately deferred)
- **Path-traversal guards** (Phase F #3): `app/data/symbol_validation.py`
  (`validate_symbol` — strict ticker charset; `validate_index` — permissive for real index
  names, rejects separators/`..`/control/Windows-reserved chars), wired into `CachedFeed`
  (reads+writes), `DuckDBFeed` (bulk+membership), `CompositeFeed` (all entry points, so the
  live fallback leg is covered) and `/api/symbols` search. Tests: `tests/test_symbol_validation.py`
  + `test_api_symbols.py`.
- **Auto-sync filesystem lock** (Phase F #4): `core/auto_sync.py::sync_lock()` —
  non-blocking cross-process exclusive lock (`msvcrt.locking` / `fcntl.flock`, no-op fallback
  with warning) around `_run_sync()`; second worker skips instead of racing. Tests in
  `test_auto_sync.py`.
- **Rate limiting** (Phase F #2's remaining half): **deferred by operator decision** —
  localhost-only + edge IAM at deploy time; revisit only if that changes.

### 4. Dockerize the app ✅ DONE 2026-08-06 — build + smoke-test VERIFIED

Shipped: `backend/Dockerfile` (python:3.12-slim, **editable** install -- every store/feed
resolves `data/` from `__file__`, so the `app` package must live at /app, not in
site-packages; non-root `heimdall` user), `frontend/Dockerfile` (node:22 multi-stage with
`output: "standalone"` added to `next.config.ts`), `docker-compose.yml` (127.0.0.1-only
publishes, shared `./backend/data` volume, `/api/health` healthcheck, optional
`env_file`), `.dockerignore` files, and new `HEIMDALL_AUTO_SYNC_ENABLED` flag (default true;
compose sets false -- sync scripts are Windows/NDU-bound and not in the image). MCP-in-docker
registration (`docker compose exec -T backend python -m app.mcp`) documented in docs/MCP.md.

**Real bug found while validating the frontend image step**: `NavShell.tsx` `useState` lazy
initializer read `window.localStorage` → `next build` (static prerender) failed. Fixed with a
`typeof window === "undefined"` guard; **CI frontend job now runs `npm run build`** too
(.github/workflows/tests.yml) so it can't regress.

**Verified live** (after the operator stabilized Docker Desktop, whose engine was flapping):
`docker compose up --build` green for both images; `/api/health` 200, `/api/settings`
returns the host's saved settings (shared volume works), frontend `/` 200, and the MCP stdio
server answered the initialize handshake + listed all 17 read-only tools inside the container.
Teardown when done: `docker compose down`.

**Two browser-connectivity bugs found while the operator exercised the stack (both fixed):**
1. `frontend/.env.local` (`NEXT_PUBLIC_API_URL=http://localhost:8010/api`) leaked into the
   image build → baked bundle called :8010, compose serves :8000 → all browser fetches failed.
   Fixed: `.dockerignore` excludes `.env*`; `frontend/Dockerfile` takes
   `ARG NEXT_PUBLIC_API_URL=http://localhost:8000/api`; compose passes it explicitly.
2. Compose bound only IPv4 `127.0.0.1` (browsers resolve `localhost`→`::1` first) and CORS
   allowed only `http://localhost:3000`. Fixed: publish `[::1]` too; CORS now
   settings-driven (`HEIMDALL_CORS_ORIGINS`, both loopback spellings, `tests/test_cors.py`).
Backtest verified end-to-end through the stack: `/api/backtest/run/start` → poll → `ok:true`.

### 5. Optional / deferred (only if time, or when you want features)

- `compile_on_rebalance` code caching keyed on code hash (`engine/runner.py:138`) — Low
  from §3 audit table.
- Identical-sleeve dedup in `engine/sleeves.py` — Low from §3 audit table.
- Persistent process pool for parallel-sleeves mode (`engine/sleeves.py:112,203-207`) — Low,
  documented ~2.2x win when enabled; only if parallel sleeves become default.
- Future-ideas (NOT queued): full process isolation for strategy code, GICS fundamental
  factor model, effective breadth, deeper ex-post metrics. See `docs/FUTURE_IDEAS.md` and
  README's "What remains open" for rationale.

---

## Verification checklist for the end of next session

```bash
cd backend && .venv/Scripts/python -m pytest -q          # expect 482 + new tests, 0 failed
cd backend && .venv/Scripts/python -m ruff check .       # expect ≤5 pre-existing errors, 0 new
cd frontend && npx eslint . && npx tsc --noEmit           # expect exit 0
```

Then: update `docs/AUDIT_PLAN.md` (implementation status block + dated phase entries),
`docs/ROADMAP.md` (dated entry), and commit + push (git ops require explicit user approval
per `reasonix.toml` / `.claude/settings.json`).

## Open follow-ups (verified this session, queued)

- **Containerized IB Gateway** — deferred by operator choice (2026-08-06). Current setup:
  backend reaches the host's Gateway via `HEIMDALL_IBKR_HOST: host.docker.internal` +
  `HEIMDALL_IBKR_PORT: 4002` (docker-compose.yml; **verified live** — `/api/live/account`
  returns `connected:true`, paper account DUK083063, KO position). Full recipe + login
  story (IBC + JKS + noVNC, trusted-IPs caveat) in `docs/FUTURE_IDEAS.md` #18.
- **MCP Phase 3 — live gating** (two-step preview/confirm + `/assistant` panel) — still the
  biggest remaining feature; see Work queue item 2 above.
