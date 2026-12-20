# Scalability Audit — 2 years → 46 years / large delisted universe

**Date:** 2026-12-19
**Scope:** data fetching/preparation, strategy runner, accounting simulator/ledger, portfolio/
optimize paths, run persistence/exports, research/live paths, MCP/API, and large frontend tables.
**Driver:** current data is ~2 years; the next data set is ~46 years with many more delisted
names. Avoid O(N²)/O(D×S) work and unbounded per-day Python objects.

## Fixed in this pass (low-risk, high-impact)

| Area | Fix | File |
|---|---|---|
| Membership fetch | Hoisted `set(roster)` out of the per-symbol comprehension (was O(S²)); replaced `pd.concat` + `iterrows()` matrix build with a dict→DataFrame bool matrix and vectorized row extraction | `backend/app/data/norgate_live_source.py` |
| Strategy cadence | `run_strategy_code` accepts `rebalance_frequency`; weekly/monthly strategies now invoke `on_rebalance` only on decision days instead of every session (monthly ~21× fewer strategy calls/allocations at 46y) while the simulator still carries targets forward and executes T+1 close | `backend/app/engine/runner.py`, `backend/app/accounting/service.py` |
| Full trading calendar | Multi-sleeve/optimize now carries weights on the union of all sleeves' trading days (not only signal days), so monthly-only portfolios have daily NAV and true next-trading-day T+1 fills | `backend/app/accounting/service.py` |
| T+1 mapping | `_map_execute_targets` uses `bisect_left` (O(R log D)) instead of linear scan + `list.index` (O(R×D)); duplicate `_combine_sleeves` copies reduced on the simulator path | `backend/app/accounting/simulator.py` |
| Ledger queries | Maintained per-account local-balance cache (`account_local_balances` O(1)) and running `net_assets` total (O(1)); removed O(accounts) scans/copies from the daily hot path | `backend/app/accounting/ledger.py` |
| Daily simulator scans | Precomputed day→split events map; cached `_currencies()`; precomputed FX/policy daily `Decimal` lookup maps instead of per-call `.loc[ts]` | `backend/app/accounting/simulator.py` |
| Signal feed slicing | `InMemorySignalFeed` precomputes normalized indexes and slices with `searchsorted`, returning the existing frame when the requested range covers it | `backend/app/accounting/service.py` |
| Runner fixed universe | Fixed-symbol universe list hoisted out of the per-day loop | `backend/app/engine/runner.py` |
| Membership rejections | Accounting index-universe snapshots expose only current PIT constituents; simulator skips increases for PIT-departed names on execution day and residual holdings are exited/logged as `index_removal_exit` (eliminates hundreds of repeated `not_index_member` rejections/year; static-membership direct `execute_orders` calls still reject-and-record) | `backend/app/accounting/service.py`, `backend/app/accounting/simulator.py` |

## Remaining highest-priority findings (larger follow-ups)

### P0 — Accounting memory / time at 46y × thousands of names

1. **`simulator.py::_prepare_bars` builds per-symbol × per-day Python dicts**
   (`_bars_by_day` `_BarRow` objects + `_adv_metrics` dicts) and `raw.copy()` duplicates every
   frame. At 3k symbols × 11.6k days this is tens of millions of Python objects (multiple GB).
   Move to per-symbol NumPy arrays + `searchsorted`/day-position lookups; compute ADV lazily for
   touched symbols or as one trailing vector per symbol; normalize frames once without copy.
2. **Daily mark-to-market / short-borrow / short-collateral posting granularity**:
   `_mark_to_market` runs 3–4× per day and posts a journal entry per position per day;
   `_sync_short_collateral` and short-borrow accrual similarly loop/post per symbol. Millions of
   retained ledger entries/postings at scale. Post aggregate daily mark/short-borrow entries (or
   keep unrealized P&L in vectorized state and post only on trade/report); make per-position
   ledger detail optional.
3. **`run_store.save_run` / `export_frames` / reporting**: persists every ledger entry/posting and
   every fill, builds giant Python lists, duplicates full `result_json`, `DELETE`s but never
   compacts SQLite, and Excel export loops every cell in Python. Stream/batch SQLite inserts,
   keep compact artifacts, cap/paginate full ledger detail, use `constant_memory` xlsxwriter /
   streamed CSV, and run heavy persistence off the response path.
4. **`_serialize_result`**: fills are unbounded (only rejected/events capped at 500), and
   `iterrows()` builds exposure/cash dicts. Cap/paginate response fills while persisting full
   detail to run storage; use vectorized records. `run_store.get_holdings` and API existence
   checks currently parse full `result_json`; add `run_exists` and indexed exposure/margin data.
5. **`nav_history_store.record_snapshot`, `blotter_store`, `pending_actions_store`** each
   load/validate/rewrite the whole JSON file on every append/poll (live UI polls every 15s).
   Move to append-only JSONL/SQLite with bounded caches (classic O(N²) append growth).
6. **Research/live fetch paths** re-fetch per symbol/window without shared cache: live target
   weights prepares each sleeve's universe separately and bypasses `NorgateLiveFeed`; ex-ante
   risk fetches 4 different windows → 4 full refetches; `NorgateLiveFeed` cache is only 64
   entries keyed by exact range and copies on every get; `CompositeFeed` fallback fetches one
   symbol at a time. Share one process-level TTL/source cache, bulk fallback fetch, and cache
   full symbol histories sliced by date.
7. **Legacy vector engine / share accounting / tax lots** build multiple dense D×S DataFrames
   and unbounded realized-gain/tax/blotter lists; `tax_lots` uses `pop(0)` (O(k) shift) instead
   of `deque`. Use sparse weights, float32/in-place ops, sliceable/capped tax streams.

### P1 — Research, live, API, frontend

- **Research membership matrix + search**: cache one full-history membership matrix per index
  (byte-bounded), slice ranges from it; precompute lowercase catalog/prefix index instead of
  scanning all rows on each keystroke; vectorize index change detection.
- **Live execution**: sequential IBKR what-if per trade and sequential MOC submission; avoid
  recomputing preview inside submit, batch/concurrently run what-if and order placement, cache
  commission estimates.
- **Ex-ante risk**: fetch longest window once, reuse one covariance ndarray for all windows and
  all quadratic forms (`wᵀΣw`), consider pruning zero weights/factor model for 1000+ names.
- **JSON stores** (`strategy/portfolio/project/notebook/ml_model`): re-read/validate all entries
  on every list/get and linear lookup; add mtime-keyed cache/id map (not yet quadratic-bad but
  watch `ml_models.json` artifact payload growth).
- **Frontend**: Daily Holdings date `<select>` renders an `<option>` per day (11.6k at 46y),
  Events/Holdings tables render unconditionally; paginate/virtualize and cap event/holding rows.
- **Benchmarks**: no scale tests exist; add synthetic 46y×1k–3k symbol timing/peak-RSS
  regressions for simulator, monthly runner, ledger, run_store, membership and ex-ante risk.
