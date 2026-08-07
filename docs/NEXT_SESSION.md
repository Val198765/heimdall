# Next Session — Handoff (written 2026-08-06)

Work items queued for the next session, with the details needed to pick up cold. Everything
below is verified current as of commit `665aebb` on `dev`.

## Current state (so you don't re-audit)

- **Backend suite: 421 passing, 0 failing** (`cd backend && .venv/Scripts/python -m pytest -q`).
- **Lint/typecheck clean:** `cd backend && .venv/Scripts/python -m ruff check .` (repo-wide
  baseline = 5 pre-existing errors, all in files untouched by recent work: `app/analytics/
  crowding.py` unused import, `app/engine/backtest.py:145,147` lambdas, `app/engine/
  margin_ledger.py:115` ambiguous `l`, `tests/test_costs.py:77` unused var); `cd frontend &&
  npx eslint .` and `npx tsc --noEmit` both exit 0.
- **GitHub Actions** `.github/workflows/tests.yml` runs backend pytest on `windows-latest`
  and frontend eslint+tsc. Frontend job was failing on 4 lint errors; fixed 2026-08-06
  (see commit `363418d`). Backend job runs the full suite (~75s).
- **Audit status:** Phases A–E done; Phase F #2 (job thread cap) and #5 (MCP Phase 1
  read-only) done. See `docs/AUDIT_PLAN.md` — the status block at §7 and the Phase E/F
  entries are the current source of truth.
- **Docs are current as of today:** `docs/MCP.md` (17 tools), `docs/ROADMAP.md` (two dated
  entries), `docs/ARCHITECTURE.md` (trust model + MCP), `README.md`.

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

### 1. MCP Phase 2 — write tools (highest value next)

Per `docs/AUDIT_PLAN.md` §6.1 "Phase 2" and §6.5 item 2.

**Goal:** let an agent save/update/delete strategies and update settings — behind a flag,
with audit logging.

**Details:**
- New file `backend/app/mcp/tools_write.py`, registered in `server.py::build_mcp()` **only
  when `settings.mcp_enable_write_tools` is true** (it's already defined in config.py,
  default `False`).
- Tools (thin adapters over existing stores, same style as `tools_read.py`):
  - `save_strategy(name, code, symbols | universe_index)` → `core/strategy_store.py`
    `create_strategy` (returns `SavedStrategy`; note the `_exactly_one_universe_source`
    validator — exactly one of symbols/universe_index required).
  - `update_strategy(strategy_id, ...)` → `update_strategy` (returns None if missing → map
    to `{"error": ...}`).
  - `delete_strategy(strategy_id)` → `delete_strategy`.
  - `update_settings(...)` → `core/settings_store.py` `save_settings` — **this mutates
    global defaults; deserves care per the audit.** Consider limiting which fields are
    exposed, and definitely require the flag.
- **Audit logging:** the audit calls for an audit log for write tools. `core/blotter_store.py`
  is the existing append-only store pattern to copy; or write to a simple
  `data/mcp_audit.jsonl` (timestamp, tool, args, operator). §6.1 says "write tools behind
  `HEIMDALL_MCP_ENABLE_WRITE_TOOLS` (default off) + audit logging."
- Tests: extend `tests/test_mcp_tools.py` — verify tools are **absent** when the flag is
  off, present + working when on (monkeypatch `settings.mcp_enable_write_tools = True` and
  the store paths to tmp_path), and that the audit log is appended.
- Update `docs/MCP.md` (tool table, config table) and `docs/AUDIT_PLAN.md` (mark Phase 2
  done with date).

### 2. MCP Phase 3 — live gating (only after Phase 2)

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

### 3. Close out remaining Phase F security items (cheap, ~1-2 hours total)

Per `docs/AUDIT_PLAN.md` §7 Phase F items 3 and 4.

- **Path-traversal guards on symbol/index strings** (§4.1 finding, `cache_feed.py:40,49`,
  `timeseries_db.py`): user input flows into `PRICES_DIR / f"{symbol}.parquet"` /
  `MEMBERSHIP_DIR / f"{index_symbol}.parquet"`. Add a `validate_symbol()`/`validate_index()`
  helper (reject `/`, `\`, `..`, empty, control chars; allow `[A-Z0-9._-]`-ish per Norgate
  conventions) and call it in the feed entry points + `api/symbols.py` search. Low value
  locally but cheap and closes the audit.
- **Auto-sync filesystem lock** (§4.1 finding, `core/auto_sync.py`): `status.last_attempt_date`
  is process-local; two uvicorn workers would both launch sync subprocesses against the same
  Parquet cache. Add a lockfile (`msvcrt.locking` on Windows / `fcntl` on POSIX — the repo
  already has Windows-first patterns) around the sync-launch path, or a documented
  single-worker constraint.
- Tests for both. Update `docs/AUDIT_PLAN.md` (mark items done with date).

### 4. Optional / deferred (only if time, or when you want features)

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
cd backend && .venv/Scripts/python -m pytest -q          # expect 421 + new tests, 0 failed
cd backend && .venv/Scripts/python -m ruff check .       # expect ≤5 pre-existing errors, 0 new
cd frontend && npx eslint . && npx tsc --noEmit           # expect exit 0
```

Then: update `docs/AUDIT_PLAN.md` (implementation status block + dated phase entries),
`docs/ROADMAP.md` (dated entry), and commit + push (git ops require explicit user approval
per `reasonix.toml` / `.claude/settings.json`).
