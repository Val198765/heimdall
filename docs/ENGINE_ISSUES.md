# Engine issues: performance & correctness audit

Working log for a diagnostics pass across backtesting, weights generation, portfolio layering,
optimization, and charting -- triggered by the L/S momentum strategy feeling slow, then widened
to "why is everything still kind of slow" and "why is the Walk-Forward efficient frontier always
a straight line." This is a **findings log to act on later**, not a changelog of finished work --
see [ROADMAP.md](ROADMAP.md) for what's already shipped.

All findings below were reproduced against the running app (curl against a locally-started
backend instance), not just read from source -- numbers are real measurements, not estimates,
except where marked "not yet measured."

---

## 13. Production sync crash: manifest dict mutated from worker threads while the main thread `json.dumps`'d it (2026-08-14)

**Context**: user reported the Settings page's daily auto-sync failing and the `/live` NAV chart
looking flat. The NAV-chart half turned out to be a real but separate data-coverage gap (see
below); the sync failure was a genuine crash, reproduced against the actual Docker deployment.

**What broke**: `scripts/sync_norgate_cache.py --all-equities ...` (run by `core/auto_sync.py`'s
daily background loop and by the Settings page's "Sync now" button) died partway through
(~4,400/16,015 symbols) with:

```
RuntimeError: dictionary changed size during iteration
  File "scripts/sync_norgate_cache.py", line 365, in record
    save_manifest(manifest)
  File "scripts/sync_norgate_cache.py", line 118, in save_manifest
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2, default=str))
```

**Root cause**: `sync_symbol_price` (called from `work()`, which runs on a `ThreadPoolExecutor`
worker thread — see §12's parallel-fetch design) wrote directly into
`manifest["prices"][symbol]` from that worker thread. Meanwhile `record()`, running on the main
thread inside `sync_prices`'s `as_completed` loop, periodically calls `save_manifest(manifest)`
for a progress checkpoint, which does `json.dumps(manifest, ...)` — and serializing a dict while
another thread concurrently inserts keys into it raises exactly this error. §12's own text
("each worker thread updates only its own symbol's in-memory entry, so no lock is needed there")
was correct about `updated_by_symbol` but never covered `manifest` — that dict *was* being
touched from worker threads, just rarely enough (small syncs, or luck) that it hadn't crashed a
real run until this one. `sync_classifications`, added later in the same file, already documents
and follows the correct pattern ("results are applied ... in the main thread only — dict
mutation is not thread-safe to interleave with json dumps") — `sync_prices` predates that lesson
and didn't get the same treatment.

**Fixed**: `sync_symbol_price` no longer takes or mutates `manifest` — it returns the entry
(or `None`) instead, and only `record()` (main thread) applies it to `manifest["prices"]`. Same
fix shape as `sync_classifications` already used. Covered by
`tests/test_sync_norgate_cache.py::test_sync_prices_parallel_does_not_race_on_manifest`, which
drives 200 symbols through a real 16-worker thread pool with a thread-checking wrapper (a timing-
based repro of the original race was tried first and found unreliable — it passed even against
the buggy code often enough not to trust — so the regression test asserts *which thread* touches
`manifest` deterministically instead of hoping to win a race).

**Knock-on effect on the "flat" NAV chart**: because the crashed run stopped at ~4,400/16,015
symbols, `SPY`'s cached price never advanced past its pre-run last-synced date while the account's
real NAV kept moving — and `live/ex_post_performance.py` can only plot a day where *both* the
NAV history and the benchmark have a price, so every day after the stale cutoff silently dropped
out of the series and its metrics. The chart wasn't wrong about volatility, it was missing data
entirely. Re-running the (now-fixed) sync to completion backfilled `SPY` through the current day
and the missing dates reappeared in `/api/live/ex-post-performance`'s output immediately, no
other change needed.

**A related, still-open gap** (not fixed this session): NAV history is only ever captured
passively, on an `/live/account` poll the frontend happens to trigger (`api/live.py`'s
`record_snapshot()` call) — there is no backend-side scheduled snapshot job, so a day nobody has
the `/live` page open gets zero NAV rows, and a day where the only poll happens to land
pre-market gets that stale pre-open value standing in for the whole session (both observed in
the real log while diagnosing this). `NavSnapshot.final` exists for exactly this ("the day's
authoritative value") but nothing ever sets it `True`. Fix sketched but not built: an
`auto_sync.py`-shaped background loop that snapshots near the close each trading day regardless
of UI activity. Flagged to the user; deferred at their call, not because it's hard.

## 11. Performance at 40-year data scale (2026-08-08)

**Context**: the Norgate cache is currently ~2 years deep; the plan is to grow it to ~40 years.
Profiled the full pipeline at synthetic 40yr scale (10,080 trading days) crossed with 80- and
500-symbol universes, real `time.perf_counter`/`cProfile` measurements, not estimates. Phase E's
prior fixes (`precompute_slice_positions`, the redundant universe re-fetch,
`brinson_fachler_over_time` vectorization, the shrinkage-covariance einsum rewrite) all still
hold at this scale -- not re-litigated here.

**Fixed:**
- **`engine/strategy.py::slice_bars_up_to`** was the dominant cost of a wide-universe
  `whole_shares=True` run -- a 40yr/80-symbol daily-rebalance-of-everything backtest spent up to
  ~90% of wall time inside pandas' per-call DataFrame-slice construction (`.iloc[:n]`'s internal
  `_slice`/`_engine`/`__finalize__` machinery), not the strategy's own math. `_fast_row_slice`
  (new) bypasses `.iloc`'s generic-indexer dispatch and calls `DataFrame._mgr.get_slice` +
  `_from_mgr` directly -- confirmed identical output via `.equals()`, measured ~40% faster per
  call in isolation, ~15% faster end-to-end wall time on the worst-case scenario above (19.4s ->
  16.4s). Falls back to plain `.iloc` on `AttributeError`. See `tests/test_strategy.py`.
- **`engine/sleeves.py::compute_sleeve_returns`** now always parallelizes (own OS process per
  sleeve) for any multi-sleeve blend against the real feed -- previously opt-in only, off by
  default in Portfolio Builder/Risk & Optimization's UI (the request-level `parallel_sleeves`
  field/UI toggle are gone; the `parallel` function argument is still accepted for backward
  compatibility but no longer changes behavior). At 40yr/500-symbol scale a 3-sleeve blend
  extrapolates to ~48s sequential vs. ~2x faster parallel, and even a 2-sleeve blend's spawn cost
  is small next to a real backtest's own runtime -- not worth a conditional.
- **`analytics/attribution.py::sector_exposure_over_time`**'s final reshape used `iterrows()`
  (builds a full label-indexed `Series` per row just to discard it) -- replaced with
  `to_dict(orient="index")`. Confirmed identical output, measured ~3.6x faster at 40yr/500-symbol
  scale (267ms -> 73ms). Minor in absolute terms, cheap and safe to apply.

**Confirmed fine, no action needed:** continuous-weight `BacktestEngine.run` (genuinely
O(N x M) with a small constant, 500 symbols x 40yr in ~14s), `run_share_based`'s own day-loop,
`margin_ledger.compute_margin_ledger`, the optimizer/shrinkage-covariance/Michaud-resampling path
(all operate over sleeve count, not day count), `live/target_weights.py`'s fixed 45-day lookback
(structurally independent of total cache depth), `reporting/tear_sheet.py::render_pdf` (bounded
chart/table sizes regardless of series length), `analytics/crowding.py`/`liquidity.py`/
`stress_testing.py`, `core/jobs.py`'s progress callback, both walk-forward engines (linear in
window count, no redundant re-fetch found), and API-layer response serialization (Pydantic/JSON
overhead is single-digit milliseconds even at a 10,080-point series). `data/timeseries_db.py::
DuckDBFeed`'s bulk scan was also called fine here, based on a synthetic-Parquet benchmark --
**that call was wrong, see §12: the real bottleneck was never the query, it was the filesystem
underneath it, which a synthetic same-process benchmark can't reproduce.**

**Fixed since, no longer open:** `reporting/tear_sheet.py::render_excel`'s N x M-cell scaling --
see §12's "Also fixed" for what shipped (xlsxwriter swap + bypassing `to_excel` for the two wide
sheets, ~2.6x faster: 140s -> 53s at the worst-case 40yr/500-symbol scale).

---

## 12. The real bottleneck the synthetic benchmarks above never saw: Docker bind-mount + one-file-per-symbol cache (2026-08-08)

**Context**: §11's synthetic-data profiling said the engine and the data-read path were both
fine. Then a real 12-1 Momentum (S&P 500) backtest, run against the actual Docker Compose stack
(`docker compose up`) with real cached data (543 symbols, ~2 years, already synced -- not a cold
cache), took **22-24 seconds** for a run the engine alone should do in under a second. Reproduced
with `docker compose exec backend python -c "..."` + `cProfile` directly inside the running
`backend` container, isolating the actual cause:

```
2811693 function calls (2731494 primitive calls) in 27.545 seconds
   ncalls  tottime  cumtime  filename:lineno(function)
        1   22.166   22.471  app/data/timeseries_db.py:48(get_eod_bars_bulk)
      625    3.692    3.724  {built-in method posix.stat}
```

**Root cause, confirmed by isolating the two pieces separately:** `backend/data` (the Norgate
Parquet cache) is a **host bind mount** into the Linux container (`docker-compose.yml`'s comment
explains why: the cache-sync ETL is Windows-only/NDU-bound and has to run on the host, writing
into the same directory the container reads). Docker Desktop's Windows<->Linux bind-mount bridge
has real per-syscall overhead -- measured **`Path.exists()` at 6.5ms/call and `Path.stat()` at
6.3ms/call** inside the container (a native filesystem does this in low *microseconds*, a
300-800x difference). The cache itself is **one Parquet file per symbol** (confirmed: 16,066
files, ~337MB total, ~21KB average file size) -- `get_eod_bars_bulk`'s single DuckDB
`read_parquet([...paths])` query still has to open every one of those small files individually,
so its cost is dominated by *file count*, not query complexity or row count. 600 individual
`.exists()` calls alone cost ~3.9s; the DuckDB scan across those same 600 files cost ~20.4s.
Neither the row count (543 symbols x ~500 days is tiny) nor DuckDB's own scan logic is the
problem -- it's hundreds of small cross-VM file opens, each individually slow.

**Why §11 missed this**: that pass benchmarked `DuckDBFeed` against synthetic Parquet files
written and read in the *same host process* (no Docker, no bind mount) -- a fair test of the
query/merge logic, but it silently assumed native-filesystem file-open costs, which don't hold
once the app is actually deployed the way it's actually run (Docker Compose, per README/
docker-compose.yml). This is now the single largest measured bottleneck in the whole app --
worse than everything found in §11 combined, and specific to the deployment now in use.

**Fixed (2026-08-08): consolidated the per-symbol Parquet files into one file.**
`cache_feed.py` adds `PRICES_CONSOLIDATED_PATH` (`prices_all.parquet`, every symbol, one
`symbol` column, written atomically via temp-file + `os.replace`, same pattern
`core/atomic_store.py` uses for the JSON stores). `DuckDBFeed.get_eod_bars_bulk` prefers it,
falling back to the old one-file-per-symbol layout when the consolidated file doesn't exist yet
(an unmigrated cache still works, just at the old speed). `sync_norgate_cache.py`'s `sync_prices`
now loads the whole existing consolidated cache into memory once up front (each worker thread
updates only its own symbol's in-memory entry, so no lock is needed there), and writes the
complete result back in one batched call at the end -- replacing what used to be ~16,000
individual small-file reads *and* ~16,000 individual small-file writes with one read and one
write. A one-time `scripts/migrate_price_cache.py` consolidates an already-synced cache
immediately (no Norgate calls -- pure local file consolidation) rather than waiting for the next
scheduled sync to touch every symbol.

Measured on the real cache (16,066 symbols, run inside the actual `backend` container): the
migration itself took **316s** (304s reading all 16,066 old files once -- the exact bind-mount
tax this fix exists to stop paying repeatedly -- plus 13s to write the new consolidated file).
After migrating, the same 12-1 Momentum (S&P 500) backtest that took **22-24s** at the top of
this section now takes **3.7s end to end** (engine-reported compute time: 2.0s) -- a **~6x**
real-world improvement, confirmed by re-profiling: `get_eod_bars_bulk` no longer appears in the
profile's top functions at all; the remaining cost is entirely the strategy's own `.iloc`/column
access (see §"the L/S 12-1 momentum" discussion below for that separate, smaller finding).
Covered by `tests/test_cache_feed.py`, `tests/test_timeseries_db.py`,
`tests/test_sync_norgate_cache.py`.

**Fixed (2026-08-08): moved `/app/data` off the bind mount entirely.** Once the file-count fix
above was in, the user pointed out the sharper version of the same idea: sync happens once a
day but backtests run hundreds of times, so the bridge should only ever be crossed for the
sync, not for every read. `docker-compose.yml`'s `backend` service now mounts a **native Docker
volume** (`backend_data`) instead of `./backend/data`, for all of `/app/data` -- not just the
price cache, but settings, saved strategies/portfolios, and the blotter too, none of which ever
needed host visibility in the first place (they're written by the backend itself, not by the
NDU-dependent host-side sync). The trade-off: a host-side `scripts/sync_norgate_cache.py` run
can no longer write into the same place the container reads (a named volume isn't a host
directory) -- the container's own daily auto-sync (already fetching from NDU over HTTP, not
filesystem access) covers this, so nothing was lost; run the script inside the container
instead if a manual sync is ever needed (`docker compose exec backend python
scripts/sync_norgate_cache.py ...`).

Existing data was migrated with a one-off `docker run` copying the old bind-mounted directory
into the new volume (verified: settings, strategy/portfolio libraries, MCP audit log, and the
already-consolidated price cache all present and correct afterward).

Measured on top of the file-consolidation fix above: the same 12-1 Momentum (S&P 500) backtest
that was at 3.7s after that fix is now **1.2s** -- another ~3x, and **~18-20x faster than the
original 22-24s** this section started with.

**Poking around further with the (now-fast) real stack surfaced two more things, both about
strategy code, not the engine:**
- **`pd.Series.pct_change()`/`.dropna()`/`.std()` chains inside `on_rebalance` are expensive**
  -- independently re-measured at **289us/call vs. 20us/call** for the numpy equivalent
  (`np.diff(arr) / arr[:-1]`, `np.std(..., ddof=1)`) on a 500-day window, ~14x, confirmed as
  the dominant cost (19.4s of 35.6s) profiling a throwaway test sleeve that used this pattern
  deliberately to check it. This is **not a new finding** -- it's the same ~15-18x cost already
  documented in [WRITING_STRATEGIES.md](WRITING_STRATEGIES.md) §4, and checking the real saved
  strategy library confirms the actual shipped strategies already avoid it: both
  `Low-Volatility Anomaly (S&P 100)` and `L/S Low-Volatility Anomaly (S&P 500)` use the fully
  numpy-vectorized version that section's own text points to. Recorded here only as
  confirmation the number still holds and the library is still clean, not as new guidance.
- **Confirmed, not a regression: always-parallelizing multi-sleeve blends (this session's
  earlier fix) is still a real win even CPU-bound and even with only 4 cores** (the Docker
  Desktop VM's actual allocation, confirmed via `os.cpu_count()`). A 3-sleeve blend (one
  `pct_change`-heavy, one daily-rebalance, one monthly) measured **34.97s sequential vs.
  22.70s parallel** (~1.5x) against the real S&P 500 universe -- lower than the ~2x ballpark
  from the original I/O-bound measurement, since real per-worker overhead (fresh Python
  process, fresh DuckDB connection, independent data fetch) eats into a CPU-bound win more than
  an I/O-bound one, but still a genuine improvement, not a wash.

**A real (non-performance) bug found and fixed while poking around**: the "always-parallelize
multi-sleeve" fix above broke live trading. `/api/live/portfolios/{id}/preview` (2+ sleeves)
started raising a raw `SystemExit` from inside a `ProcessPoolExecutor` worker instead of
returning a normal error -- root cause: `app/live/`'s persistent `ib_async.IB()` connection
holds its own asyncio event loop + open socket, and `ProcessPoolExecutor` forks on Linux;
forking a process while that connection is alive is a known-dangerous combination (the child
inherits a half-copied, unusable copy of it). Fixed by adding `allow_parallel` to
`compute_sleeve_returns` (default `True`, preserving the auto-parallelize behavior for
backtest/portfolio/risk research flows, which don't hold a live connection) and having
`app/live/target_weights.py::compute_live_target_weights` -- the only caller that runs inside
the same process as the IBKR connection -- pass `allow_parallel=False` explicitly. See
`tests/test_sleeves.py::test_allow_parallel_false_skips_the_process_pool_path...`.
(Historical note: live target weights later moved onto the unified accounting signal path,
which has no sleeve process-pool path at all.)

Fixing that surfaced a second, independent, pre-existing bug it had been masking:
`app/data/norgate_feed.py`'s calls into the third-party `norgatedata` package can hit
`norgatedata.norgatehelper.get_api_data`'s failure path, which calls **`sys.exit()`** (not
raises an exception) when the Norgate Data Updater is unreachable after its retries -- a
`SystemExit`/`BaseException` that bypasses ordinary `except Exception` handling everywhere else
in the app, including `api/live.py::_prepare_rebalance`'s otherwise-careful
`try/except Exception: return RebalanceResponse(ok=False, error=...)` handling. Fixed with a
`_translate_hard_exit` context manager around every `norgatedata.*` call in that file, converting
the raw `SystemExit` into a normal, catchable `NorgateUnavailableError(RuntimeError)` with a
clear message -- now a live preview against an NDU-unreachable symbol returns a clean
`{"ok": false, "error": "Norgate Data Updater unreachable while ..."}` instead of a bare 500.

**Also fixed this session** (unrelated to the above, found while chasing the same "why is it
slow" thread): `reporting/tear_sheet.py::render_excel` now uses `engine="xlsxwriter"` instead of
`openpyxl`, and bypasses `pandas.DataFrame.to_excel` entirely for the two wide sheets
(`Historical_Asset_Weights`, `Daily_Return_Contributions`) in favor of direct
`worksheet.write_column` calls -- `to_excel` goes through pandas' own per-cell Python dispatch
layer regardless of which engine is underneath it, so swapping the engine alone only captured
part of the win. Measured **140s -> 53s (2.6x)** at the worst-case 40yr/500-symbol synthetic
scale from §11; confirmed byte-for-byte equivalent formatting (header styling, freeze panes,
number formats, conditional formatting, embedded chart, autofilters) via
`tests/test_reporting_tear_sheet.py` + `tests/test_api_margin_reports.py`, both passing.

---

## 10. Tax-lot tracking: open gaps found while walking through real L/S and beta-fund runs (2026-08-02)

**Context**: US federal tax-lot cost-basis tracking (`engine/tax_lots.py`, `analytics/taxes.py`)
shipped this session, wired into `BacktestEngine.run`/`/backtest/run` behind `whole_shares=True`.
Verified end to end against two real runs on cached Dow/SPY data (an L/S 20-1 Momentum sleeve and
a 70% SPY / 30% momentum-tilt blend) plus an independent audit agent -- all tax arithmetic
(cost basis, gain, wash-sale disallowance, short/long-term netting, tax owed) checked out exactly
by hand. Four gaps (A-D below) were originally found and left open; all four are now closed --
see each entry for what changed and where the regression coverage lives.

**Gap A (fixed 2026-08-03, see `engine/share_accounting.py`'s module docstring): `whole_shares=True`
mode now splits long/short properly.** `run_share_based` returns `long_exposure`/`short_exposure`
as separate series (split by the sign of each day's share count) instead of one combined
`leverage` figure with `short_exposure` hard-coded to 0 -- `engine/backtest.py` consumes both
directly. Confirmed via a dollar-neutral L/S run with `whole_shares=True` +
`tax_model.enabled=True`: `total_short_borrow` and margin-ledger `short_mv` are both real nonzero
figures, not the `$0.00` this gap originally described. Locked in by
`test_run_backtest_whole_shares_tax_mode_still_prices_the_short_leg` in
`tests/test_api_backtest.py`.

**Gap B (fixed): `TaxLotTracker` now lot-tracks short positions too.** `engine/tax_lots.py`'s
module docstring states it explicitly ("Short positions ARE lot-tracked on the short side... all
short-sale gains are short-term by law"), with `ShortLot`/`short_lots`/`_short_opens` doing the
FIFO cover-side accounting. A short's realized P&L reaches `realized_gains`/`tax_summary` same as
the long leg's -- see `tests/test_tax_lots.py`, and the same regression test as Gap A above
(`realized_short_term_gain != 0.0` on a dollar-neutral L/S run).

**Gap C (fixed): tax-lot tracking is reachable from Portfolio Builder and Risk & Optimization,
not just single-strategy `/backtest/run`.** `BlendRequest` (`api/portfolio.py`) and
`OptimizeRequest`/`WalkForwardRequest` (`api/risk.py`) both carry a `tax_model` field, threaded
through `engine/sleeves.py`'s `compute_sleeve_returns`/`_run_one_sleeve_in_process` down to each
sleeve's own `BacktestEngine.run` call, then aggregated at the blend level. A
`/portfolio/backtest/report/pdf` or `/risk/optimize/report/pdf` export populates
`TearSheetData.tax_summary` the same way `/backtest/run`'s report does.

**Gap D (fixed): the Settings page now has a Tax Modeling panel** (enable toggle, short/long-term
rate, dividend rate, additional state/local/NIIT rate, wash-sale toggle) that persists to
`EngineSettings.tax_*` via the existing `/api/settings` round-trip. Since every endpoint above
falls back to `default_tax_model(settings)` whenever a request omits `tax_model` and
`whole_shares=True`, turning this on once in Settings makes tax modeling apply automatically to
any whole-share run across Strategy Console, Portfolio Builder, and Risk & Optimization -- no
per-page `tax_model` control needed. `BacktestResultPanel.tsx` also renders a Tax Summary block
(short/long-term gain, dividend income, wash-sale disallowance, tax owed, after-tax NAV/return)
whenever a result carries one.

---

## 0. Already fixed this session

- **Backtest progress bar**: `POST /backtest/run/start` + `GET /backtest/run/{job_id}` (backend
  job runner in `backend/app/core/jobs.py`) so the Strategy Console's "Run backtest" shows a real
  per-day progress bar instead of blocking on one long request with zero feedback. Only wired
  into the Strategy Console so far -- see §2's punch list item about extending this to Portfolio
  Builder and Risk & Optimization, which still block silently.
- **Short-lookback L/S strategy** (§1): added so the sleeve-blending/layering engine can
  actually be exercised end to end in this environment (see §1 for why the existing L/S 12-1
  strategies can't produce any weights here at all right now).
- **Redundant double-fetch in `/backtest/run` eliminated** (was §2's punch-list item #3, now
  done): `BacktestEngine.run` and `compute_sector_attribution` each independently bulk-fetched
  the full universe's price history for a `universe_index` backtest. Factored the internal
  `data_cache` key derivation into `engine/backtest.py::universe_data_key` (shared, not
  duplicated), had `api/backtest.py` pass a `data_cache` into `engine.run()` and hand the
  already-fetched `bars_by_symbol` to `compute_sector_attribution` (new optional parameter,
  falls back to fetching itself when not supplied, so it's still usable standalone). Verified
  byte-for-byte identical `sector_attribution` output before/after on a real S&P 500 run (see
  §2 for the exact numbers) -- this was a pure I/O-elimination change, not a behavior change.
  All 148 backend tests still pass.

## 1. Short-lookback L/S strategy

**Why needed**: this account's cached price history only goes back to ~2024-07-25 (see
[DATA.md](DATA.md)). The existing L/S 12-1 Momentum strategies (S&P 100/500) need `WARMUP_DAYS =
400` (~273 trading days) of lookback before they compute a single real score -- confirmed by
running them here: every rebalance day returns empty weights, and the engine raises "Strategy
returned empty weights on every rebalance day." Not a bug, a data-window limit -- but it means
those two strategies are currently useless for testing anything downstream of weights (layering,
optimization, walk-forward) in this environment.

**What was added**: `L/S 20-1 Momentum (Dow, short lookback)` in the strategy library
(`backend/data/strategies.json`, id `32919d35f298460aa35c9218561b085c`) -- same dollar-neutral
long-top-decile/short-bottom-decile construction as the 12-1 strategies, but `LOOKBACK_DAYS = 20,
SKIP_DAYS = 1, DECILE = 0.20`, `WARMUP_DAYS = 40`, over the Dow (30 names, so a decile is 6
longs/6 shorts) instead of S&P 100/500. Verified: produces real (non-empty) weights on 210 of 216
rebalance days over 2024-08-15 -> 2025-06-30, runs in 0.41s standalone, and was confirmed working
inside `/portfolio/backtest` (blended with the Low-Volatility Anomaly sleeve) too.

## 2. Backtest / weights-generation diagnostics

**Confirmed root cause of "L/S momentum feels slow"** (already fixed with the progress bar, but
worth restating precisely): `on_rebalance` for L/S 12-1 Momentum is a pure-Python
`for symbol in snapshot.bars` loop, called once per trading day under the default
`rebalance_frequency: "daily"`. This is O(days x symbols) interpreted Python and can't be
vectorized away in general, since strategy code is arbitrary user-supplied Python the engine has
no way to rewrite. The engine's own data-fetch and post-processing (turnover, leverage, returns)
are already fully vectorized pandas (`backend/app/engine/backtest.py:214-236`) -- the cost is
specifically each strategy's own loop body.

**New finding: strategy compute cost varies 15-45x by coding style, independent of universe
size.** Measured on identical inputs (216 trading days, `/backtest/run`, `elapsed_seconds` from
the engine's own diagnostics, not wall clock):

| Strategy | Universe | Per-day work | `elapsed_seconds` |
|---|---|---|---|
| Equal-weight (`.keys()` only, no bar reads) | S&P 100 (100 syms) | none | 0.16s |
| L/S 20-1 Momentum | Dow (30 syms) | 2x `.iloc[scalar]` per symbol | 0.41s |
| Low-Volatility Anomaly | S&P 100 (100 syms) | `.tail().pct_change().dropna().std()` per symbol | **7.32s** |

The Low-Volatility strategy is ~3.3x the universe size of the Dow momentum strategy but ~18x the
runtime. The difference isn't universe size -- it's that each symbol's per-day scoring chains
4-5 separate pandas method calls (`tail`, `pct_change`, `dropna`, `std`), each of which pays
fixed per-call overhead (Series construction, index alignment) regardless of how little data it's
operating on, versus the momentum strategy's two bare `.iloc[scalar]` lookups. RSI(14) and
MACD(12,26,9) (both use `.ewm(...).mean()`, chained twice) are very likely in the same expensive
tier -- not yet measured directly, but same shape of per-symbol code.
**Practical implication**: a strategy author rewriting a rolling-window calc from chained pandas
methods to raw numpy (e.g. `np.diff`/manual mean instead of `.pct_change().std()`) would very
likely see a 5-10x speedup with zero behavior change. Worth adding as guidance in the Strategy
Console UI (a tip near the code editor) rather than an engine change, since the engine can't
rewrite arbitrary user code for them.

**Fixed this session: `/backtest/run`'s response-building was re-fetching all price data a
second time.** `compute_sector_attribution` (`backend/app/api/schemas.py`, called from
`backend/app/api/backtest.py`) called `get_eod_bars_bulk(feed, symbols, start, end)`
independently of the engine's own bulk fetch inside `BacktestEngine.run` -- i.e. every
`/backtest/run` (and `/backtest/run/start`) request did the full-universe DuckDB bulk scan
**twice** for any `universe_index` backtest. Fixed by factoring the internal `data_cache` key
derivation into `engine/backtest.py::universe_data_key` and threading the already-fetched
`bars_by_symbol` into `compute_sector_attribution` (new optional param, falls back to fetching
when not supplied). Verified identical `sector_attribution` output before/after.

**Real numbers from reproducing the reported "L/S 20-1 over S&P 500 is much slower" case**
(`start=2024-08-15, end=2025-06-30`, 216 rebalance days, ~500 symbols): standalone `engine.run`
(the per-day Python loop) is the dominant cost at **~24-27s cold-cache / ~7.2-7.4s warm-cache**
(same request, second+ time it's run -- OS/DuckDB file-cache effects are large here, worth
knowing when comparing "why did this run feel slower than last time" reports). Before the fix,
`compute_sector_attribution` added **~11.4s cold / ~4.4s warm** on top of that -- of which the
redundant refetch itself was ~0.35s warm (likely much more cold, not isolated precisely), and
the rest (**~2.8s, consistent across runs**) was `brinson_fachler_over_time`'s own per-day Python
loop, a *second*, separate O(days) Python loop this codebase's other performance work never
touched -- see below.

**Fixed: `analytics/attribution.py::brinson_fachler_over_time` was its own O(days x sectors) Python
loop.** `brinson_fachler_over_time` used to iterate `for day in common_days` (216 in the
reproduction case), and for each day `brinson_fachler` did a `for sector in sectors` loop (~10
GICS sectors) with **four** separate `.loc[members]` fancy-index operations per sector -- each a
boolean/label selection over up to ~500 symbols. That's ~216 x 10 x 4 = 8,640 fancy-index calls,
measured at **~2.8s** standalone, consistent across cold/warm runs (unlike the I/O-bound redundant
fetch, this was pure CPU/pandas-overhead, so caching didn't help it). Fixed (see ROADMAP.md) by
reindexing `weights_history`/`benchmark_weights_history`/`returns_frame` to the full symbol set
once and grouping columns by sector (`groupby` on the transposed frame) -- every day's per-sector
weights/returns now come from a handful of matrix operations instead of a Python day loop, tested
to numerically match the old per-day summed output.

**Fixed: the `"Unclassified"` sector bucket could show `selection: -2594385059703064.5` /
`interaction: 2594385059703064.5`** (magnitude ~2.6 quadrillion, canceling out in `total`) -- a
near-zero-denominator division blowing up in `brinson_fachler`'s (and the vectorized
`brinson_fachler_over_time`'s) `rp_s`/`rb_s` calculation, dividing by `wp_s`/`wb_s` with only an
exact-zero guard, for whatever residual sliver of weight lands in "Unclassified" some day. Fixed
with a `_MIN_SECTOR_WEIGHT = 1e-8` floor: a sector weight below that magnitude is now treated as
zero (return contribution 0) instead of divided into, in both the single-period and vectorized
paths. Covered by `test_attribution.py`.

**Smaller finding**: `/backtest/run`'s `series` list comprehension does
`gross_cum.loc[d]`/`net_cum.loc[d]`/`benchmark_cum.loc[d]` -- three label-based lookups per day
(`backend/app/api/backtest.py:120-128`) -- the same anti-pattern `precompute_slice_positions`
was written to eliminate inside the engine itself (see `engine/strategy.py`'s docstring: "profiling
showed it as the dominant cost... at scale"). Cheap at 216 days (not measurable above noise
here), but would show up on a multi-year daily backtest. Same fix pattern as before: zip the
three series' `.to_numpy()` arrays with the shared date index instead of three per-day `.loc`
calls.

## 3. Portfolio layering / blending engine diagnostics

`engine/sleeves.py::compute_sleeve_returns` runs each sleeve **sequentially** in a plain
`for sleeve in sleeves` loop (line 59), sharing one `data_cache` for sleeves on the same
universe/window. Confirmed this is not itself a bug -- the 8.07s wall time measured for a
2-sleeve `/portfolio/backtest` (Dow L/S momentum + S&P 100 Low-Vol) decomposes almost exactly
into the sum of each sleeve's own standalone cost (0.41s + 7.32s ~= 7.73s, vs. 8.07s measured
wall time including HTTP overhead) -- i.e. the blending math itself (`blend_sleeves`, fully
vectorized pandas) adds negligible cost. **The real cost is just "however slow the slowest
sleeve's strategy code is," summed across every sleeve, run one at a time.**

**Punch-list item**: sleeves are independent (each has its own universe/benchmark/window) and
could run in parallel -- e.g. a `ThreadPoolExecutor` per sleeve. Won't help a *single*
Python-bound sleeve's own loop (GIL-bound pure-Python bytecode doesn't parallelize across
threads), but would help wall-clock time when N sleeves are blended together, since one slow
sleeve's engine.run() no longer blocks the others from starting. True parallelism would need
multiprocessing (process-per-sleeve), which adds serialization overhead for the returned
DataFrames/Series -- worth prototyping before committing, not a slam-dunk win.

**Fixed: `/portfolio/backtest` and `/risk/optimize` were both fully synchronous, single-request
endpoints with zero progress feedback**, and per the measurement above a multi-sleeve blend is
often *slower* than a single strategy backtest (it's the sum of every sleeve's cost). Applied the
same job/poll pattern `/backtest/run` already had (`backend/app/core/jobs.py`, engine-agnostic):
`compute_sleeve_returns` (`engine/sleeves.py`) now takes an optional `progress_cb(completed,
total)` called once per sleeve as it finishes; `POST /portfolio/backtest/start` +
`GET /portfolio/backtest/{job_id}` and `POST /risk/optimize/start` + `GET /risk/optimize/{job_id}`
wrap the existing sync handlers (kept as-is, now thin wrappers) the same way `/backtest/run/start`
does. Progress is "sleeve i of N" -- coarser than the per-day granularity `/backtest/run/start`
reports, since sleeves run sequentially and a single slow sleeve's own per-day loop isn't broken
down further (that's the parallel-sleeve-execution punch-list item above, still open). The
optimizer solve / stress tests / Michaud resampling that follow sleeve computation in
`/risk/optimize` are a tail after the bar hits 100%, same as `/backtest/run/start`'s post-100%
attribution tail. Both frontend pages (Portfolio Builder, Risk & Optimization) now poll and show a
progress bar identical in style to the Strategy Console's.

## 4. Optimization engine diagnostics

- `/risk/optimize` internally calls `compute_sleeve_returns` (§3's sequential-sleeve cost
  applies here too, plus this endpoint always does at least one more `mean_variance_weights`
  solve for the actual allocation and 12 more for the frontier sweep -- see §6) and, with
  `run_resampling=True`, `resampled_frontier` (`analytics/optimizer.py:169-208`) does
  `n_resamples` (default from the request, docstring says designed around ~500) **sequential**
  `scipy.optimize.minimize` (SLSQP) solves in a plain Python `for i in range(n_resamples)` loop.
  This is explicitly documented as off-by-default and "not a heavy background job... for the
  sleeve counts this terminal actually runs with" -- true for a handful of sleeves, but it's
  still synchronous inside the same request that already pays the §3 sequential-sleeve cost, so
  the two compound.
  **Measured standalone (2026-08-01)**: a real 5-sleeve S&P 100/Dow blend (388 daily
  observations, the same blend used for §8's threading/multiprocessing measurement) --
  `resampled_frontier` alone took **~1.46s at the request-default `n_resamples=300`, ~2.41s at
  `n_resamples=500`** (the count the docstring says it was designed around). Confirms the
  docstring's claim: genuinely cheap relative to the §3 sequential-sleeve cost it always runs
  after (~35-40s for the same 5-sleeve blend) -- not worth a background job or further
  optimization at the sleeve counts this terminal actually runs with. Would need revisiting only
  if `n_resamples` or the sleeve count grew by an order of magnitude.
- No redundant re-fetch equivalent to §2's `compute_sector_attribution` finding was found in the
  risk/optimize path -- `compute_benchmark_comparisons` only fetches `compare_benchmark_symbols`
  (typically 0-3 extra symbols), not the full sleeve universes again.

## 5. Frontend charting diagnostics

`buildChartSeries(result, benchmarkLabel)` (`frontend/src/app/components/BacktestResultPanel.tsx:235`)
is called **inline in JSX** (`<MultiSeriesChart series={buildChartSeries(result, benchmarkLabel)} .../>`,
line 314) on every render of `BacktestResultPanel`, building 3 brand-new arrays (mapping the full
`result.series` three times) every time, with no memoization. `MultiSeriesChart`'s data-sync
`useEffect` depends on that `series` prop by reference (`frontend/src/app/components/MultiSeriesChart.tsx:103`),
so a new array reference -- which this always is -- makes it tear down and rebuild every
`lightweight-charts` line series (`removeSeries` + `addSeries` + `setData` per series) on every
parent re-render, even ones with nothing to do with the chart (e.g. typing in the strategy-name
save field, or the new progress-bar's `setBacktestProgress` ticks while a *different* backtest is
running elsewhere on the page). Not catastrophic at hundreds of points, but pure waste, and would
compound on longer multi-year series.
**Fix**: `const chartSeries = useMemo(() => buildChartSeries(result, benchmarkLabel), [result, benchmarkLabel])`
in `BacktestResultPanel`, same treatment for the `navDollarSeries` prop passed to the second
`MultiSeriesChart` a few lines below. Small, low-risk fix.

No other charting bottleneck found -- `MultiSeriesChart` itself delegates to `lightweight-charts`
(a canvas-based library built for large financial series), and `FrontierChart.tsx` is a plain SVG
polyline over at most 12 points (see §6 for why those 12 points themselves are the actual
problem, not how they're drawn).

## 6. Walk-Forward efficient frontier: why it's always a straight line

**Root cause found and confirmed empirically -- this is a real formulation gap, not a display
bug.** `analytics/optimizer.py::mean_variance_weights` solves
`maximize mu.w - risk_aversion * w'Sigma w` subject to per-sleeve box bounds and **only an
inequality** gross-leverage cap (`sum(|w|) <= max_gross_leverage`) -- there is no full-investment
*equality* constraint (`sum(w) == 1` or similar). For this objective, whenever the box/leverage
bounds aren't actively binding, the unconstrained-interior optimum is
`w* = (1 / (2 * risk_aversion)) * Sigma^-1 * mu` -- **always a scalar multiple of the same fixed
direction vector**, for every value of `risk_aversion`. Since portfolio return and volatility are
both linear/quadratic-homogeneous in a scalar multiple of a fixed `w`
(`return(t*w) = t*return(w)`, `vol(t*w) = t*vol(w)`), sweeping `risk_aversion` in
`efficient_frontier()` (`analytics/optimizer.py:211-233`, 12 points via `np.geomspace(0.1, 50,
12)`) just traces the *same ray from the origin* at different distances from it -- a straight
line by construction, for any number of sleeves, regardless of their correlation.

**Confirmed with two independent test cases**, computing `expected_return / volatility` for
every frontier point (a constant ratio is the exact straight-line-through-origin signature):

- Default demo sleeves (`Mega-cap tech EW` = AAPL+MSFT equal-weight, `AAPL only`) -- these two
  happen to be highly correlated (AAPL is in both), which was my first hypothesis, but:
- Two genuinely different, much-less-correlated sleeves (Dow L/S momentum vs. S&P 100 Low-Vol
  Anomaly, allowing shorting on one side) -- **identical result**: ratio = 0.1391 at every one of
  the 12 frontier points, from `risk_aversion = 0.1` through `50.0`.

The first four points in both tests are also literally identical to each other (same volatility,
same return) -- that's the *leverage cap binding*: at low `risk_aversion` the objective wants
more gross exposure than `max_gross_leverage` allows in the optimal direction, so several
consecutive `risk_aversion` values all clip to the same leverage-capped point before the
unconstrained interior solution's magnitude drops back under the cap. So today's frontier is, at
best, two straight segments (a flat plateau where leverage binds, then a ray through the origin
once it doesn't) -- never the smooth curve a classical Markowitz frontier is supposed to be.

**Why the classical frontier curves and this one doesn't**: the textbook efficient frontier
imposes `sum(w) == 1` (fully invested, no cash) as an *equality*, which breaks the
scale-invariance above -- reallocating between assets at a fixed total investment genuinely
changes the risk/return trade-off shape (hyperbola in `(vol, return)` space, a straight line only
in the degenerate case of perfectly correlated assets). This codebase's leverage cap is
deliberately an inequality (documented rationale: a sleeve mix need not sum to 1, supports
gross leverage/cash) but that same flexibility is exactly what collapses the frontier to a ray.

**Fix directions** (tradeoffs, not a decision made here):
1. Add a `sum(w) == max_gross_leverage` equality option to `mean_variance_weights` (mirroring
   what `min_variance_weights` already does at line 85) specifically for frontier-tracing calls,
   while leaving the inequality-only version for the actual "solve me one allocation" use case
   where cash/leverage flexibility is a real, wanted feature. This is the most faithful fix (a
   real curve) but means the frontier's own constraint set no longer exactly matches what
   `/risk/optimize` actually solves for -- worth flagging clearly in the UI if done.
2. Sweep something other than `risk_aversion` that actually breaks the scale-invariance directly
   -- e.g. trace the frontier by fixing a target volatility and maximizing return subject to that
   (closer to what `risk_budgeted_weights`/`target_volatility` mode already does) at several
   volatility levels between 0 and what the leverage cap allows, rather than sweeping
   `risk_aversion` at all. Reframes `efficient_frontier()` around the risk-budgeted objective
   instead of the legacy risk-aversion one.
3. At minimum, label the current chart honestly (e.g. "risk-aversion sweep, not a
   full-investment Markowitz frontier") so it's not read as showing curvature that isn't there
   for a fundamental, not incidental, reason.

## 7. Idea: per-strategy-parameter optimization through Walk-Forward

**What**: today Walk-Forward (`analytics/walk_forward.py`) re-solves *sleeve allocation weights*
on each rolling training window, holding each sleeve's own strategy code fixed throughout. A
natural extension: let a sleeve's strategy declare tunable parameters (e.g. the L/S momentum
strategies' `LOOKBACK_DAYS`/`SKIP_DAYS`/`DECILE`, or MACD's `FAST`/`SLOW`/`SIGNAL`) and have
Walk-Forward search over a parameter grid *within* each training window -- picking the
best-in-sample parameter set, then scoring that choice out-of-sample on the following test
window, same no-lookahead discipline the sleeve-weight walk-forward already enforces.

**Why**: this is the standard defense against overfitting a strategy's own parameters (not just
its capital allocation) -- picking `LOOKBACK_DAYS = 252` once by eyeballing the full backtest
window is exactly the kind of single-point-estimate decision walk-forward already exists to
stress-test for sleeve weights. Extending the same discipline to strategy parameters closes an
obvious gap: right now a strategy's parameters are chosen once, outside the walk-forward loop
entirely, and never re-validated as the window rolls.

**Sketch of a plan** (not scoped in detail -- this is a "worth doing later" note, not a design):
- A strategy would need to declare its tunable parameters in a structured way the engine can
  read and override per-run, rather than as hardcoded constants inside the `on_rebalance` code
  string (e.g. a `PARAMS = {"LOOKBACK_DAYS": [126, 189, 252], "SKIP_DAYS": [10, 21, 30]}` grid
  declared alongside `WARMUP_DAYS`, with the engine substituting a value into the executed code
  namespace before compiling -- similar mechanism to how `WARMUP_DAYS` is already parsed out of
  the code string today, see `engine/runner.py::compile_on_rebalance`).
- Per training window: run a small backtest per grid combination (this is the expensive part --
  a 3x3 grid is 9x the backtest cost per window, which compounds with however many walk-forward
  windows there are; needs the same job/progress-bar treatment as §3's punch-list item, probably
  more urgently, since this is a multiplicative cost increase over what's already sometimes
  slow), pick the best in-sample Sharpe (or whatever objective), lock that parameter set, then
  score it on the test window exactly as sleeve-weight walk-forward does today.
- Report both per-segment chosen parameters and per-segment out-of-sample performance, so a user
  can see whether the "best" parameters are stable across windows (a good sign) or bouncing
  around every window (a sign the strategy is overfitting its own parameter space, not just its
  allocation).

**Cost/complexity flag, stated plainly**: this is meaningfully more compute than anything else in
this document -- grid size x window count x per-window backtest cost -- and probably the
single best candidate for genuinely needing a background job with real progress reporting rather
than a "nice to have" one. Worth sequencing *after* the job/progress-bar pattern is extended to
Portfolio Builder and Risk & Optimization (§3), so this feature can reuse that infrastructure
instead of needing its own.

## 8. Strategy library performance audit (2026-08-01)

**What**: profiled every non-trivial strategy in `data/strategies.json` with a real
`BacktestEngine.run` call against cached data (S&P 100 / Dow Jones, 2025-01-01 -> 2026-07-24, the
same ~370-trading-day window used elsewhere in this doc), to find which strategies are worth the
same "vectorize across symbols" treatment Low-Volatility Anomaly already got, rather than
guessing from reading the code alone.

| Strategy | Universe | Rebalance | Wall time |
|---|---|---|---|
| 200-day Trend Rotation (Dow) | Dow (~30) | monthly | 0.11s |
| Dow Momentum (proportional conviction) | Dow (~30) | monthly | 0.06s |
| 12-1 Momentum (S&P 100) | S&P 100 | monthly | 0.16s |
| Short-Term Reversal (S&P 100) | S&P 100 | daily | 1.37s |
| Low-Volatility Anomaly (S&P 100) | S&P 100 | weekly | 0.34s |
| L/S 12-1 Momentum (S&P 100) | S&P 100 | monthly | 0.34s |
| **RSI(14) Mean Reversion (S&P 100)** | S&P 100 | **daily** | **11.6s** |
| MACD(12,26,9) Trend Rotation (S&P 100) | S&P 100 | weekly | 4.3s |
| L/S 20-1 Momentum (Dow, short lookback) | Dow (~30) | daily | 1.9s |

**Finding: RSI(14) Mean Reversion is by far the most expensive strategy in the library**, at
roughly 3x MACD and 35x the other S&P 100 strategies, despite already having had the "avoid
chained pandas, use raw numpy" treatment applied (the ~14x speedup documented in its own
docstring, from `.diff().dropna()` + `.ewm().mean()` to a raw-numpy Wilder-average loop). Its
remaining cost is that the Wilder-average recursion still runs as a **Python-level loop per
symbol** (`wilder_average`, called twice, each a `LOOKBACK_WINDOW`=60-element loop) -- with ~100
S&P 100 symbols and ~370 *daily* rebalance days, that's tens of millions of Python-level loop
iterations. MACD has an almost identical shape (a recursive EMA loop, called three times per
symbol) but costs only ~4.3s because it rebalances *weekly* (~33 times over the window, not
~370) -- **rebalance frequency, not the per-symbol loop shape, is the dominant multiplier here**,
which is why RSI and MACD (structurally the same kind of cost) land an order of magnitude apart.

**The fix, shipped same-session (2026-08-01)**: applied exactly the rewrite `Low-Volatility
Anomaly` already has to both RSI and MACD -- stack every eligible symbol's trailing price window
into one `(n_symbols, LOOKBACK_WINDOW)` numpy matrix, and run the Wilder/EMA recursion as a loop
over **time steps** (not symbols), each step operating on the whole symbol vector via a plain
array op. Verified against real data before replacing: MACD's rewrite produces byte-identical
weights to the original on every overlapping trading day. RSI's is mathematically identical for
any symbol with sufficient history; the only observed difference is a documented, minor
data-sufficiency change -- a symbol is now only scored once it has the *full* `LOOKBACK_WINDOW`
of history (matching Low-Vol Anomaly's own convention), not the bare `RSI_PERIOD+1` the original
accepted, which excludes one very-recently-listed name (27 total bars, never reaching the full
window in this backtest) that used to compete for a bottom-decile slot -- traced to a handful of
days near the end of the measured window where the decile boundary shifts by one name.

**Measured result, same profiling harness as the table above**: RSI 11.6s -> 5.3s (~2.2x). MACD
4.3s -> 1.6s (~2.7x). Smaller than the ~14-15x "avoid chained pandas" win these strategies already
had, or Low-Vol Anomaly's own documented ~15-18x further gain from this exact rewrite -- likely
because a meaningful fraction of the measured wall-clock time is fixed per-rebalance-day engine
overhead (snapshot construction, membership lookups) that doesn't shrink no matter how fast the
strategy's own scoring gets, so the *strategy-code-only* speedup is diluted once folded into a
full `BacktestEngine.run` measurement. Still a real, reproducible ~2-3x win with the code
otherwise unchanged in behavior.

**Lower-priority findings, measured but not worth acting on yet**:
- `200-day Trend Rotation (Dow)` still uses a chained-pandas call (`.tail(200).mean()`) per
  symbol -- the exact anti-pattern the Strategy Console's own UI tip warns about -- but on a
  30-symbol universe with monthly rebalancing its absolute cost is already negligible (0.11s
  over the whole window). Worth fixing for consistency with the rest of the vectorized
  strategies, not for performance.
- `10% Vol-Target Overlay (SPY)` has the same chained-pandas shape
  (`.tail(21).pct_change().dropna().std()`) but runs on exactly one symbol -- effectively zero
  measurable cost, not worth touching.
- The 12-1 Momentum family (S&P 100, S&P 500, both L/S variants, the param-tunable version) all
  share the identical two-bare-`.iloc[]`-read scoring loop -- already about as cheap as a
  Python-level per-symbol loop gets, and rebalances monthly. `L/S 12-1 Momentum (S&P 500)` (the
  largest-universe strategy in the library by design, per its own docstring) wasn't re-measured
  this session -- this environment's local Norgate/DuckDB cache didn't have live-fallback
  available for a full, fresh S&P 500 run -- but it's architecturally identical code at ~5x the
  symbol count of the already-cheap S&P 100 version, so no vectorization work is expected to beat
  RSI/MACD in priority. Worth a quick re-check next session if a full S&P 500 sync is available.

---

## Prioritized punch list

Roughly ordered by (impact so far measured) / (effort to fix), not by section order.
**Done** items are struck through in spirit (kept for context, not deleted). Three of eight
landed in the 2026-07-29 session; three more (#3/§6, #8's sleeve-parallelization half, #9)
landed 2026-07-31; #10, #11, #12, and #13 landed 2026-08-01. All items are now closed.

1. ~~**Stop double-fetching price data in `/backtest/run`'s response building**~~ -- **done**
   (§0/§2). Verified byte-identical output, 148 tests still pass.
2. ~~**Extend the job/progress-bar pattern to `/portfolio/backtest` and `/risk/optimize`**~~ --
   **done** (§3). Reused `backend/app/core/jobs.py` as-is.
3. ~~**Fix the efficient frontier's straight-line-by-construction issue**~~ (§6) -- **done**
   (2026-07-31). Went with fix direction #1: `mean_variance_weights` gained a `full_investment`
   flag (`sum(w) == max_gross_leverage` equality) used only by `efficient_frontier`, breaking the
   scale-invariance that collapsed the sweep to a ray from the origin. Verified against the same
   two test cases that diagnosed the bug (default demo sleeves, and the less-correlated Dow
   L/S-momentum-vs-Low-Vol pair) -- both now trace a non-constant return/volatility ratio. The
   Risk & Optimization frontier panel is also relabeled ("full-investment sweep") per fix
   direction #3, since it now solves a genuinely different constraint set than the single
   allocation solved above it.
4. ~~**Vectorize `brinson_fachler_over_time`'s per-day Python loop**~~ -- **done** (§2).
5. ~~**Fix the "Unclassified" sector's near-infinite `selection`/`interaction` values**~~ --
   **done** (§2), via a `_MIN_SECTOR_WEIGHT` floor.
6. ~~**Memoize `buildChartSeries`/`navDollarSeries` in `BacktestResultPanel`**~~ -- **done** (§5).
7. ~~**Add a "this strategy's per-symbol code will be slow" nudge in the Strategy Console**~~ --
   **done** (§2), a tip below the code editor.
8. ~~**Prototype parallelizing sleeve execution**~~ (§3) -- **done** (2026-07-31). Measured
   threading (`ThreadPoolExecutor`, no shared `data_cache`) vs. sequential on a real 5-sleeve
   S&P 100 blend: threading gave no reliable win (0.95x-1.31x across six repeated runs, i.e.
   noise, not signal) -- the per-day strategy loop is GIL-bound Python, and losing the shared
   `data_cache` outweighed whatever numpy-release benefit threading offered. Multiprocessing
   (`ProcessPoolExecutor`, one process per sleeve, each reconstructing its own feed since a live
   `DuckDBFeed`'s `duckdb` connection can't cross a process boundary) genuinely parallelizes that
   CPU-bound loop: ~16s wall-clock vs. ~35-40s sequential on the same 5-sleeve blend (~2.2x),
   bottlenecked by the single slowest sleeve's own compute time rather than the sum of all five.
   Shipped as an opt-in `parallel` flag on `compute_sleeve_returns` (default off, same
   "measure first" posture as Michaud resampling) -- only takes effect for the real
   `default_feed` singleton and `len(sleeves) > 1`; any other feed (tests' `FakeFeed`) silently
   stays sequential rather than raising. Wired as `parallel_sleeves` on `/portfolio/backtest`,
   `/risk/optimize`, and `/risk/walk-forward`, with a matching checkbox in Portfolio Builder and
   Risk & Optimization.
9. ~~**Per-strategy-parameter optimization in Walk-Forward**~~ (§7) -- **done** (2026-07-31). A
   strategy declares `PARAM_GRID = {"NAME": [v1, v2, ...]}` alongside a `PARAMS = {"NAME":
   default}` dict it reads at call time; `compile_on_rebalance` parses the grid and can force
   specific values onto a strategy's own `PARAMS` dict in place (no recompile needed) via a new
   `param_overrides` argument. New `analytics/param_walk_forward.py` reuses the job/progress
   infrastructure from #2 as sketched, but turned out cheaper than the original sketch assumed:
   since a strategy's per-day decision never depends on how a walk-forward loop later carves up
   the date range, one full-span `BacktestEngine.run` per grid combination is enough -- the
   rolling train/test windows are pure slicing of those already-computed daily series -- so the
   cost is `len(combinations)` backtest runs, not `len(combinations) * window_count`. New
   `/backtest/param-walk-forward` (+ job/poll variants) and a Strategy Console panel; a new demo
   strategy ("12-1 Momentum (S&P 100, param-tunable)") exercises it end-to-end.
10. ~~**Vectorize RSI(14) Mean Reversion's Wilder-average recursion across symbols**~~ (§8) --
    **done** (2026-08-01, same session as the audit). 11.6s -> 5.3s (~2.2x). Verified
    mathematically identical to the original for any symbol with sufficient history; one
    documented, minor data-sufficiency behavior change (see §8) affects a handful of days near
    the end of the measured window.
11. ~~**Same vectorization for MACD(12,26,9) Trend Rotation**~~ (§8) -- **done** (2026-08-01).
    4.3s -> 1.6s (~2.7x). Verified byte-identical to the original on every overlapping trading
    day.
12. ~~**Replace `200-day Trend Rotation`'s `.tail(200).mean()` with raw numpy**~~ (§8) -- **done**
    (2026-08-01). Same matrix-stacking rewrite as RSI/MACD/Low-Vol Anomaly -- verified
    byte-identical output on the full 2025-01-01→2026-07-24 window (max abs weight diff: 0.0,
    same empty-weight-day count). Consistency cleanup as expected, not a performance fix (0.117s
    -> 0.077s on the 30-symbol Dow universe). One implementation note worth keeping: the sandbox's
    trimmed builtins breaks the bound `ndarray.mean()` method (`KeyError: '__import__'`,
    reproduced in isolation) -- the function form `np.mean(arr, axis=1)` works fine, same as
    `np.diff`/`np.nanstd` already used elsewhere in the vectorized strategies.
13. ~~**Measure Michaud resampling's standalone cost**~~ (§4) -- **done** (2026-08-01). ~1.46s at
    the default `n_resamples=300`, ~2.41s at 500, on a real 5-sleeve blend -- genuinely cheap
    next to the ~35-40s sequential sleeve-computation cost it always runs after. No further
    action needed at current sleeve/resample counts.

All items in this punch list are now closed as of 2026-08-01.

## 9. Cash, collateral, and financing-fee audit (2026-08-01)

Audited every place `min_cash_pct`/`max_gross_leverage` (cash floor / leverage cap) and the
collateral/short-borrow cost model are supposed to be enforced, per a direct request to verify
"cash requirements are always respected" and "collateral rules" are correct. Two real gaps found
and fixed; collateral haircut math itself checked out numerically.

**Bug found and fixed: `engine/share_accounting.py`'s leverage-cap formula silently capped gross
exposure at 1.0x whenever `min_cash_pct == 0` (the default), regardless of a higher configured
`max_gross_leverage`.** The inline formula was `min(max_gross_leverage, max(0.0, 1.0 -
min_cash_pct))`, which evaluates to `min(max_gross_leverage, 1.0)` when `min_cash_pct == 0` --
i.e. whole-share mode made it **impossible to ever run a strategy above 1.0x gross exposure**,
directly contradicting the "2x Leveraged SPY (daily reset)" demo strategy's own code comment
("Try it with Whole shares + a max gross leverage of 2.0+"). `live/rebalance.py` already had the
*correct* version of this exact formula (only tightening via `min_cash_pct` when it's actually >
0), confirming this was a real divergence bug, not an intentional design difference -- two
independent copies of the same formula drifted apart with nothing to catch it (no test exercised
`max_gross_leverage` in whole-share mode at all). Fixed by extracting a single shared
`engine/exposure.py::investable_fraction`/`scale_to_investable_fraction`, used by
`share_accounting.py`, `live/rebalance.py` (refactored to delegate rather than reimplement), and
the two new call sites below -- one formula, one place it can go wrong. 8 new tests
(`test_exposure.py` + a regression test in `test_share_accounting.py` pinning the exact bug).

**Gap found and fixed: Portfolio Builder and Risk & Optimization had no cash-floor mechanism at
all, and `/risk/optimize`'s `optimize_mode="custom"` had no leverage-cap enforcement either.**
- `/portfolio/backtest` (`BlendRequest`) had neither a `min_cash_pct` nor a `max_gross_leverage`
  field -- sleeve capital-allocation weights were used exactly as given, with literally nothing
  capping total gross exposure. Added both fields (defaults `None`/`0.0` reproduce today's
  uncapped behavior exactly), enforced by scaling the blended sleeve-weight vector via
  `scale_to_investable_fraction` before `blend_sleeves` runs.
- `/risk/optimize` (`OptimizeRequest`) already had `max_gross_leverage` respected internally by
  the built-in solve modes (`risk_aversion`/`risk_budget`/`volatility_target`/`min_variance`/
  `treynor_black` all bake it into their own constrained optimization), but had no `min_cash_pct`
  concept, and `optimize_mode="custom"` receives `max_gross_leverage` as a value its own
  arbitrary script can simply ignore -- confirmed by a test where a custom script deliberately
  returns 10x gross exposure with `max_gross_leverage=1.0` set, and nothing stopped it before
  this fix. Added `min_cash_pct`, and now uniformly re-scales the *final* solved allocation
  (whichever mode produced it) after the fact -- a no-op for the built-in modes under default
  settings, the only enforcement `custom` mode gets, and the only place `min_cash_pct` is
  respected in this endpoint at all. Care was needed to keep `treynor_black_core_weight` and its
  per-sleeve diagnostics scaled consistently with the final weights (an earlier version of this
  fix scaled `weights` before recomputing the Treynor-Black diagnostics, which silently drifted
  the reported core weight out of sync with the actual, now-scaled beta-sleeve weight -- caught
  by the existing `test_optimize_treynor_black_excludes_beta_sleeve_from_active_solve` test
  failing, not a manual catch). 5 new tests across `test_api_portfolio.py`/`test_api_risk.py`.

**Verified correct, no bug found**: the collateral-haircut math in
`engine/backtest.py::apply_cost_model` (short-sale collateral funded first from unencumbered
long exposure, discounted symmetrically by `collateral_haircut`, only the residual shortfall
draws the revolver) -- checked numerically against two hand-computed scenarios (a 100%-long/50%-
short book fully collateralized by owned longs with zero revolver draw; a 50%/50% dollar-neutral
book requiring a small, exactly-predicted revolver draw for the shortfall) and matched to 1e-9.

**Confirmed, not a bug**: the flat, uniform `short_borrow_bps` rate (no per-security
differentiation) -- a documented simplification (this codebase has no per-symbol borrow-rate
data source), not an oversight. See ROADMAP.md for the per-security override feature shipped the
same session.

295 backend tests passing (was 282 before this audit).

All items in this punch list are now closed as of 2026-08-01.
