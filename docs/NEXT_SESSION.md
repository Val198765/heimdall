# Next Session — Historical Handoff (written 2026-08-08, updated 2026-08-14)

> **Superseded:** the living plan/status is now **[PLAN.md](PLAN.md)** (updated each session).
> This file is kept as a historical handoff snapshot; see also [ROADMAP.md](ROADMAP.md).

Work items queued for the next session, with the details needed to pick up cold. Supersedes
the previous version of this file, which was a completed handoff for the 2026-08-06/08-08
audit work — everything in it shipped; see `docs/ROADMAP.md` for that history instead of this
file now.

## 2026-08-14 session

Live account detail (per-position P&L, blotter CSV export), a couple of live-order correctness
fixes (`BRK.B` symbol qualification, delisted-shell-symbol filtering), an MCP broker-thread fix,
and a real production bug fix + rebuild: the daily Norgate cache auto-sync was crashing partway
through every run on a worker-thread/manifest race, which was also silently truncating the
`/live` NAV performance chart (the benchmark's cached price stopped advancing at the crash
point). Full writeup: [ROADMAP.md](ROADMAP.md) "Live account detail, P&L drivers, blotter CSV
export + sync crash fix" and [ENGINE_ISSUES.md §13](ENGINE_ISSUES.md). Backend + frontend
Docker images rebuilt and a full manual sync run to completion against the live container to
confirm the fix. **Still open, flagged to the user, deferred at their call**: NAV history is
only captured on a frontend `/live/account` poll, so a day nobody has the page open gets no
snapshot at all (or a stale pre-market one) — needs a backend-side scheduled snapshot job, same
shape as `core/auto_sync.py`, to get a guaranteed EOD mark independent of UI activity.

## Current state (so you don't re-audit)

- **Backend suite: 575 passing, 0 failing** (`cd backend && .venv/Scripts/python -m pytest -q`).
- **Lint:** `cd backend && .venv/Scripts/python -m ruff check .` — 6 pre-existing errors, all in
  files untouched by recent work (`analytics/crowding.py` unused import, `engine/backtest.py`
  two lambda-assignment style nits, `engine/margin_ledger.py` ambiguous `l`,
  `tests/test_costs.py` unused var, `tests/test_mcp_tools.py` ambiguous `l`) — not a regression,
  just never cleaned up; safe to fix opportunistically if you're already in one of those files.
- **Frontend:** `cd frontend && npx eslint . && npx tsc --noEmit` both clean.
- **This session's work** (2026-08-08, see `docs/ENGINE_ISSUES.md` §11/§12 for the full
  numbers): request validation on leverage/risk fields; tax-lot doc corrections (the L/S
  short-leg gaps `docs/ENGINE_ISSUES.md` §10 flagged were already fixed — docs were stale, not
  the code); a real performance pass end to end — fixed `engine/strategy.py`'s per-symbol
  DataFrame-slicing overhead, made multi-sleeve blends always parallelize, swapped Excel export
  to xlsxwriter with direct bulk writes, **consolidated the Parquet price cache from one file
  per symbol (16,066 files) into one file**, and **moved Docker's `/app/data` off a host bind
  mount onto a native volume** — together an ~18-20x real-world speedup (22-24s → 1.2s on a
  12-1 Momentum S&P 500 backtest against the live Docker stack); then a live-trading crash fix
  (`SystemExit` from forking a worker process alongside the IBKR connection, plus a
  `norgatedata` `sys.exit()` → normal-exception translation).
- **Docker**: `docker-compose.yml`'s backend service now mounts a native volume
  (`backend_data`), not `./backend/data`. A host-side `scripts/sync_norgate_cache.py` run no
  longer works against the Docker deployment (the container's own daily auto-sync, HTTP-based,
  covers it) — run it inside the container instead if a manual sync is ever needed. See
  README.md's Docker section and `docs/ENGINE_ISSUES.md` §12.

---

## Work queue

### 1. UX/defaults follow-up from real Docker-stack testing (docs/FUTURE_IDEAS.md §19)

Five items raised while testing against the live stack, none urgent, all need a short design
pass before building:
1. Should `whole_shares` default on when the universe is a dynamic index? Needs a "why" first
   (dividend/split accounting? tax-lot reachability? Reg T realism?) before flipping a default
   with real cost/behavior implications.
2. Clarify what "full universe, any stock" actually means beyond the existing
   `universeMode="symbols"` (already unconstrained) — might be "every cached symbol, no index
   filter," a genuinely new mode, or just documentation.
3. Proactive exposure scale-down instead of reactive forced-liquidation when there's no
   revolver — needs a concrete buffer design, not just "scale down more."
4. `max_gross_leverage` and `allow_revolver` are independent knobs today, which is confusing
   (a Reg T run can set leverage > 1.0x with no revolver and reliably self-liquidate) — add a
   UI warning for that combination, or couple the two more explicitly.
5. General "too many buttons" UI audit, best done after #1-#4 land since some redundancy may
   resolve itself (e.g. a combined toggle).

### 2. Docker volume follow-through (optional)

The bind-mount → native-volume move (§12) fixed the dominant cost. Two smaller, optional
follow-ons if more speed is ever needed:
- Check whether this Docker Desktop install could also benefit from VirtioFS/synchronized-file-
  share mode for any remaining host-touching paths (not urgent — the file-count fix removed
  most of what made the old bridge cost matter).
- The old `./backend/data` directory (507MB, includes the pre-consolidation per-symbol cache)
  is still sitting on the host, unused by the running stack. Left in place deliberately (real
  data, wasn't asked to delete it) — worth confirming with the user before cleaning it up.

### 3. Deferred from the original audit (still genuinely open, low priority)

- **Full process isolation for strategy code** — the execution-timeout work bounds *slow* code
  but can't forcibly kill a hung `on_rebalance` call. Needs subprocess-based execution with a
  real OS-level kill signal; only worth it if this is ever exposed beyond a single trusted
  operator (see `docs/ARCHITECTURE.md#strategy-code-execution-trust-model`).
- **Rate limiting** (Phase F) — deliberately deferred while localhost-only; revisit only if
  that changes.
- **A GICS fundamental factor model** as a v2 beyond the PCA statistical factor model, if PCA's
  purely statistical decomposition proves insufficient in practice (`docs/FUTURE_IDEAS.md` #5).

---

## Verification checklist for the end of next session

```bash
cd backend && .venv/Scripts/python -m pytest -q          # expect 575+ passing, 0 failed
cd backend && .venv/Scripts/python -m ruff check .        # expect 6 pre-existing errors, 0 new
cd frontend && npx eslint . && npx tsc --noEmit           # expect exit 0
```

Then: update `docs/ROADMAP.md` (dated entry) and `docs/ENGINE_ISSUES.md` if new findings came
up, and commit + push (git ops require explicit user approval per the repo's git guardrails).
