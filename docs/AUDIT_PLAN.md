# Heimdall — Full-Codebase Audit & Remediation Plan

**Date:** 2026-08-04
**Scope:** entire repo (`backend/` FastAPI + `frontend/` Next.js + `docs/` + `scripts/`)
**Method:** parallel read-only audit agents, one per hat — (1) US tax accountant + FINRA compliance auditor, (2) performance engineer, (3) integrity/leaks/security engineer, (4) MCP architect, (5) report-formatting analyst. All findings carry `file:line` citations.

> **Reference-file note:** the user-requested PDF-density reference
> `github.com/Val198765/JMTL-Index-Series/blob/main/Master_Backtest.py` returns **404 (repo private/deleted)**.
> Per user decision, the density target is taken from this codebase's own documented JMTL-fact-sheet style
> (comments in `backend/app/reporting/tear_sheet.py` and `backend/app/analytics/tear_sheet_extras.py`),
> which was already modeled on that file. If a copy of `Master_Backtest.py` surfaces later, the §5 spec can be
> refined against its exact layout conventions.

---

## 1. Executive summary

The codebase is in notably good shape: the engine is vectorized and lookahead-free by construction, the
survivorship-bias-free universe handling and dividend/split math are correct, secrets hygiene is clean
(no credentials in code or tracked env files), the paper-trading port guard is real, and test coverage is
strong. The audits found **no critical, exploitable-in-current-deployment vulnerabilities** — but several
findings matter if the app ever leaves localhost, and several compliance/estimate bugs produce **materially
wrong numbers today**.

### Top issues by hat

| # | Hat | Severity | Finding | Where |
|---|-----|----------|---------|-------|
| 1 | Tax/FINRA | High | "Reg T / FINRA 4210 Compliant: Yes" ignores Reg T **initial**-margin violations (only maintenance calls checked) | `reporting/tear_sheet.py:329-333, 775-779`; `engine/margin_ledger.py:220-221` |
| 2 | Tax/FINRA | High | Wash-sale disallowance is all-or-nothing — disallows the **entire** loss regardless of replacement-share quantity; replacement test uses date-equality, not identity | `engine/tax_lots.py:168, 175-178` |
| 3 | Tax/FINRA | High | **Short side is invisible to the tax model** — an L/S book's tax summary shows only the long leg | `engine/tax_lots.py:102-105`; `analytics/taxes.py:107` |
| 4 | Tax/FINRA | High | Multi-sleeve whole-share tax dollars computed at per-sleeve $10M AUM, not each sleeve's allocated capital → ~2x overstated `tax_owed` on a 50/50 $10M fund | `engine/backtest.py:457`; `engine/sleeves.py:166-169`; `api/portfolio.py:253-268`; `api/risk.py:602-617` |
| 5 | Integrity/Security | Critical* | **Zero authentication anywhere** — docs claim "the terminal's own **authenticated** operator" but no auth is implemented; only localhost binding protects it. *Critical only if reachable beyond 127.0.0.1* | `main.py:39-44`; `docs/ARCHITECTURE.md:161` |
| 6 | Integrity/Security | High* | Arbitrary strategy/weighting code is `exec`'d in-process (trust-model-scoped; sandbox claims in `runner.py:6-8` are cosmetic — attribute access trivially reaches `os`/`subprocess`) | `api/backtest.py:148` → `engine/runner.py:138`; `engine/weighting.py:57` |
| 7 | Integrity/Security | Medium | Internal exception text (`str(exc)`) returned to clients, including absolute filesystem paths | `api/backtest.py:178-180,417-419`, `api/live.py:124,162,173,212-214,219,260-262,296,331-333`, `api/portfolio.py:187-189`, `api/risk.py:360-362,450,883-885`, `api/strategies.py:46`, `core/jobs.py:93` |
| 8 | Integrity/Security | Medium | All six JSON stores do non-atomic read-modify-write (concurrent requests can drop updates / interleave truncated JSON) | `core/*_store.py` (`portfolio_store.py:69-71`, `strategy_store.py:39-41`, `weighting_store.py:32-34`, `settings_store.py:60-62`, `blotter_store.py:70-73`, `nav_history_store.py:43-49`) |
| 9 | Integrity/Security | Medium | Engine silently accepts `NaN/Inf` weights and returns (Inf propagates through `cumprod` into every metric) | `engine/backtest.py:304, 431, 446` |
| 10 | Integrity/Security | Medium | NAV-history day-key uses server-local `date.today()` while blotter uses UTC → cross-timezone day misalignment; per-day upsert destroys intraday snapshots | `core/nav_history_store.py:35-47, 41`; `core/blotter_store.py:63`; `api/live.py:130`; `core/auto_sync.py:100` |
| 11 | Speed | Medium | `shrinkage_covariance` runs a Python loop of `np.outer` per observation — O(T·N²) with per-row numpy overhead; runs per training window + per optimize | `analytics/ex_ante.py:43-47` (→ `np.einsum` closed form, ~10-100x) |
| 12 | Speed | Medium | Excel export touches every cell 2-3× (per-cell number format loop + width scan on a 1000×500 weights sheet) | `reporting/tear_sheet.py:804, 837-840, 964-972` |
| 13 | Reporting | — | PDF spans 3-5 pages (page 2 overflows at ~9.76in of 9.2in usable; page 1 only ~58% full); monthly bar chart duplicates heatmap; 8 navy banners waste ~4in; disclosures take a full page | `reporting/tear_sheet.py` (full spec in §5) |
| 14 | Reporting | — | Excel missing detail: no `Monthly_Returns` matrix (PDF heatmap), no `Cost_Summary` sheet, `ExPost_Analytics` misformats fraction metrics as `-0.19` instead of `-19.00%`, no autofilters, `Margin_Events`/`Sector_Attribution` unformatted | `reporting/tear_sheet.py:797-951` |

\* Conditional on deployment: the documented trust model is "single operator, localhost only". These become
critical the moment the API is exposed on a network interface or multi-user. See §4.

---

## 2. Audit findings — Tax accountant + FINRA auditor

### 2.1 Findings

| Sev | Finding | Location | Fix |
|-----|---------|----------|-----|
| High | "Reg T / FINRA 4210 Compliant" verdict checks only `reg_t_maintenance_call_days == 0`; **initial-margin violations ignored**. A 3.0x-long book passes maintenance (3.0×0.25 ≤ 1.0) but trips Reg T initial every day (3.0×0.5 > 1.0) yet is reported "Compliant: Yes". | `reporting/tear_sheet.py:329-333, 775-779`; `engine/margin_ledger.py:220-221` | Fold `reg_t_initial_violation_days == 0` into the verdict, or relabel to "No maintenance-call days under this model" and drop "Compliant". |
| High | Wash-sale disallowance is **binary** — `replacement_bought = any(...)` disallows the full loss even when the repurchase is 10% of the sold quantity; candidate list counts purchases already sold (no still-held test). Overstates tax (conservative direction) but `wash_sale_disallowed_total` is materially wrong for TLH analysis. | `engine/tax_lots.py:175-178` | Track purchase quantities + still-held status; `disallowed = -gain * min(1.0, replacement_qty / sold_qty)`, FIFO-match replacements to earliest loss; add quantity-proration test. |
| High | **Shorts get no tax-lot treatment at all** — all short P&L (short-term by law, realized on cover) never enters `realized_gains`/`tax_summary`; short dividend payments clamped to 0. A dollar-neutral L/S book's tax output silently shows only the long side. (Documented as open gap `docs/ENGINE_ISSUES.md` §10 Gap B.) | `engine/tax_lots.py:102-105`; `analytics/taxes.py:107` | Track shorts as lots (sale price = basis, realized on cover); at minimum surface a "short side not tax-modeled" flag in `Tax_Summary`. |
| High | Multi-sleeve whole-share tax aggregation anchors every sleeve at `CostModel().aum` = **$10M** instead of the sleeve's allocated capital (`sleeve.weight × fund_aum`) — a 2-sleeve 50/50 $10M fund reports ~2x `tax_owed` and inflated `after_tax_return`. Fund-level re-netting method itself is correct. | `engine/backtest.py:457`; `engine/sleeves.py:166-169`; `api/portfolio.py:253-268`; `api/risk.py:602-617` | Pass each sleeve's actual capital into `run_share_based`/`BacktestEngine.run` when whole_shares+tax enabled. |
| Medium | Flat 20% dividend rate is the **qualified** rate → *understates* tax for high-turnover funds, contradicting the module's "worst case" claim. | `analytics/taxes.py:13-25, 52, 102` | Default `dividend_rate` to ordinary rate (37%) or disclose the direction-of-error. |
| Medium | **All backtest years net as one tax year** — +$1M in 2024 and −$1M in 2025 nets to $0 tax; real IRS position ≈ $370k tax + carryforward. Tax charged as one end-of-period lump, ignoring annual payment drag → overstates `after_tax_return` on multi-year runs. | `analytics/taxes.py:88-111` | Net per calendar year (no carry), sum `tax_owed` across years, apply each year's tax to that year's NAV trajectory. |
| Medium | Cross-sleeve wash sales undetected (per-tracker state) — wash rules are taxpayer-level; loss in sleeve A + repurchase in sleeve B within 30d is missed → *under*-disallow (the one non-conservative direction). | `engine/tax_lots.py:147-178`; `engine/sleeves.py:79, 238` | Run wash detection on the fund-level concatenated per-symbol stream (aggregation already concatenates `realized_gains`). |
| Medium | Tear-sheet tax disclosure is stale vs. actual model: omits the two biggest simplifications — wash losses are **permanently lost** (no basis carry/deferral), and **shorts are untracked**. | `reporting/tear_sheet.py:115-120` vs `analytics/taxes.py:30-33` | Copy both caveats from the module docstrings into `DISCLOSURES_TEXT` (the file's own "one source of truth" discipline). |
| Medium | Live blotter records **intended** orders (sizing price = EOD close), not executions: `Trade` objects (incl. `orderId`, fill status) discarded; no per-order IDs, fills, monotonic seq, or idempotency key; double-submit logs twice; order errors swallowed. Not reconstructible for an OATS-style review. | `api/live.py:340-352`; `live/execution.py:143-145`; `live/ibkr_client.py:150-155`; `core/blotter_store.py:35-43` | Persist `(orderId, status, filled, avgFillPrice)`; add monotonic `seq` + submission idempotency key; fill-reconciliation hook. |
| Medium | No **pre-trade margin gate** on live path — `generate_trade_list` enforces cash floor/leverage but not post-trade Reg T/FINRA margin; IBKR can auto-liquidate a rebalance that passes the local checks. | `live/execution.py:123-145`; `live/ibkr_client.py:103-122` | Gate on projected post-trade `excess_liquidity >= 0` via IBKR what-if margin; refuse/flag otherwise. |
| Medium | Revolver-funded books reported "Not compliant" while `analytics/costs.py:70-75` documents them account-level compliant — and conversely the "Yes" verdict (finding 1) ignores initial violations. Both halves of the compliance label unreliable. | `engine/margin_ledger.py:234-251` vs `analytics/costs.py:70-75`; `reporting/tear_sheet.py:331, 777` | Distinguish "revolver-absorbed call days" from "unfunded breach days"; include the initial-margin leg. |
| Low-Med | NAV-history upsert-by-day **destroys intraday history** (latest poll wins), and uses server-local date (blotter uses UTC) — a failed later poll leaves a stale value as "the day". | `core/nav_history_store.py:35-47`; `api/live.py:130` | Append-only rows keyed by UTC timestamp + per-day "final" flag. |
| Low-Med | Blotter/NAV JSON writes are non-atomic read-modify-write with no locking — concurrent requests can silently drop entries from a compliance log. | `core/blotter_store.py:70-73`; `core/nav_history_store.py:43-49` | temp-file + `os.replace()` (or per-file lock) around the RMW. |
| Low | Margin-ledger reporting columns use inconsistent exposure bases (`initial_margin_required_vals` = target pre-liquidation exposure vs `maintenance_margin_required_vals` = post-liquidation); `buying_power` omits the Reg T 2x multiplier. | `engine/margin_ledger.py:323-329` | Same scalar for both columns; label current buying-power as "excess equity" or add Reg T 2x definition. |
| Low | Wash-sale replacement test excludes by **date equality** (`p != rg.open_date`) instead of purchase identity — a different purchase on the same day is wrongly excluded (unreachable today: one trade/symbol/day). | `engine/tax_lots.py:175` | Key on purchase identity once quantity tracking exists. |
| Low | "Substantially identical" = same ticker only (IRC §1091 is broader) — reasonable scope, but undisclosed. | `engine/tax_lots.py:168` | One disclosure line. |

### 2.2 Correct as-is (verified)

- Holding-period classification (leap-day test, exactly-365-day boundary) — `tax_lots.py:117-118` + tests.
- Wash-sale 61-day inclusive window, excluding the sold lot's own opening — `tax_lots.py:164, 171-174`.
- FIFO matching incl. partial closes, cross-through-zero short flips, float guards — `tax_lots.py:110-137`.
- ST-with-ST / LT-with-LT netting order — `taxes.py:75-98`.
- Reg T numbers: 50% long initial / 150% short / 25% long maintenance (FINRA 4210) / 30% short maintenance — `costs.py:119-133`; short "additional margin only" fix — `margin_ledger.py:54-83`.
- Forced-liquidation bisection + revolver-fund-veto hierarchy — `margin_ledger.py:98-131`; `costs.py:135-144`.
- Paper-only port guard `PAPER_PORTS = {4002, 7497}` — genuinely prevents live orders.
- Margin/Reg T disclosure paragraph is unusually accurate; forced-liquidation blotter rows honestly labeled "PORTFOLIO (aggregate, not per-symbol)".
- Fund-level tax re-netting across sleeves (method right; only the AUM anchor is wrong, finding 4).

---

## 3. Audit findings — Engineer: speed

Engine core is already vectorized (measured 13-23x earlier via `precompute_slice_positions`/`LazyBars`; documented in `docs/ENGINE_ISSUES.md` §2-4, §8). Remaining findings, ordered by leverage:

| Sev | Finding | Location | Fix (expected win) |
|-----|---------|----------|--------------------|
| Medium | `shrinkage_covariance` Python loop over T observations with `np.outer` per row; O(T·N²) + per-row numpy overhead; runs per training window (walk-forward) and per `/risk/optimize` and Treynor-Black residual fits. | `analytics/ex_ante.py:43-47` | Closed-form `np.einsum('ij,ij->i', x, x)` per-row dot — O(T·N) memory. ~10-100x per fit, no behavior change. |
| Medium | Per-rebalance-day membership extraction iterates every symbol column (`row.items()` over 500-2000 cols) per signal day; `as_of in membership_frame.index` check per day. | `engine/backtest.py:105-111, 339-357`; `engine/runner.py:229-249` | Precompute `{rebalance_day: member_cols}` once before the loop (numpy bool matrix + positions). Removes a per-day O(symbols) pass. |
| Medium | `build_leverage_series` still does 3× `.loc[d]` label lookups per day (the codebase's own documented anti-pattern); `build_margin_ledger_series` uses `iterrows()`. Called by every `/backtest`, `/portfolio`, `/risk` response. | `api/schemas.py:122-133, 162-186` | zip `index` with `.to_numpy()` arrays (pattern already used elsewhere). |
| Medium | `whole_shares=True` path builds `close_df`/`dividend_df`/`period_returns`/`gross_vals` then **throws them away** (`run_share_based` rebuilds its own); full-universe runs pay O(symbols×days) twice. | `engine/backtest.py:288-304, 446-448` | Guard vectorized-return construction with `if not whole_shares`. |
| Medium | `blended_weights_history(...)` computed on **every** request even when `short_borrow_bps_overrides` is empty (default) — expensive combined frame of repeated `.add()` over days×symbols. | `api/portfolio.py:215-217`; `api/risk.py:567-569` | Only build when `bool(cost_model.short_borrow_bps_overrides)`. |
| Medium | `compute_metrics` recomputes internally (active return twice, independent `linregress` for alpha and appraisal, correlation/r² recompute) and is called ~3× per endpoint + per benchmark + per walk-forward segment; param walk-forward computes full metrics package just to read `"sharpe"`. | `analytics/ex_post.py:339-379`; `analytics/param_walk_forward.py:160-165` | Compute `active = portfolio - benchmark` once and thread it through; call `sharpe_ratio` directly in param grid. |
| Medium | Excel export: `weights_history.to_excel` (~500k cells) then per-cell number-format loop + full column-width scan touch every cell 2-3×. Multi-second exports on large runs. | `reporting/tear_sheet.py:804, 837-840, 964-972` | Column-level `number_format` once; skip per-cell loop for wide frames; optionally cap exported weights to held symbols. |
| Medium | `_sleeve_fundamental_law` bulk-fetches each sleeve's universe again despite `data_cache` holding `bars_by_symbol` for that sleeve — ~5 extra full-universe SQL scans on a 5-sleeve optimize. | `api/risk.py:256-273` | Read `bars_by_symbol` from `data_cache[universe_data_key(...)][0]`, fallback to fetch. |
| Medium | No caching anywhere (`grep lru_cache` → zero hits): `load_daily_risk_free_rate()` re-reads parquet 1-3×/request; `read_sector_map()` re-parses JSON per call; `get_constituents_frame`/`get_universe_symbols` re-read membership parquet per call. | `core/risk_free_rates.py:19-25`; `data/cache_feed.py:81-87`; `data/timeseries_db.py:92-107` | `@lru_cache` keyed on `(path, mtime)` or a small memo dict invalidated on file change. Removes 1-4 file reads/request. |
| Low-Med | Bulk query does `select * … order by "Date"` over the full unioned frame + per-symbol `groupby(...).sort_index()` — files are already date-sorted; `select *` pulls unused columns. | `data/timeseries_db.py:56-64` | Drop ORDER BY, project `"Date","Close","Dividend"`, positional groupby without re-sort. |
| Low-Med | Norgate fallback `get_index_constituents` does one IPC round-trip **per symbol** (500-2000 calls for S&P 500) on any cache miss. | `data/norgate_feed.py:81-95` | Fail fast / warn and direct to cache; batch membership lookups. |
| Low-Med | `compute_sector_attribution` re-reads the entire membership parquet even though the engine already loaded it into the shared `data_cache`. | `api/schemas.py:277` | Thread the cached `membership_frame` through. |
| Low | `compute_benchmark_comparisons` N+1 per-symbol fetch + per-day `.loc[d]` (only 0-3 symbols — low impact). | `api/schemas.py:217-237` | `get_eod_bars_bulk` + zip arrays. |
| Low | Report endpoints recompute blend math (`blend_sleeves` + `blended_weights_history`) that the internal run already computed and discarded. | `api/portfolio.py:388`; `api/risk.py:738` | Reuse the internal run's output in `_build_tear_sheet_data`. |
| Low | `compile_on_rebalance` re-`exec`s the code string per request/sleeve/param combo (9-combo walk-forward compiles 9×). | `engine/runner.py:138` | Cache compiled code keyed on code hash. |
| Low | `walk_forward` computes `train.cov()` and `shrinkage_covariance(train)` which recomputes sample covariance internally. | `analytics/walk_forward.py:77-79` | Refactor to accept precomputed sample covariance. |
| Low | Identical sleeves not deduplicated (only price fetch is shared). | `engine/sleeves.py` | Dedup keyed on full sleeve spec (careful with param overrides). |
| Low | Process pool created per request in parallel-sleeves mode; workers re-fetch data. | `engine/sleeves.py:112, 203-207` | Persistent pool + shared cache if this becomes default (documented ~2.2x win when enabled). |
| Low | Background jobs on unbounded daemon threads — N concurrent `/…/start` spawn N CPU-bound GIL-thrashing threads. | `core/jobs.py:100` | Thread cap/semaphore (ties to §4.6 rate limiting). |
| Low | `sync_norgate_cache.py` rewrites whole `sectors.json` every `progress_every` symbols and re-pulls per-symbol membership; offline ETL, correctness-first is sound. | `scripts/sync_norgate_cache.py:132-165, 187-189, 216-217` | Incremental JSON merge; batch membership pulls. |

**What's already fast:** vectorized continuous-weight engine core (`backtest.py:288-448`), `precompute_slice_positions`/`LazyBars` (13-23x measured), one bulk DuckDB scan per run, vectorized Brinson-Fachler over time, zip-`to_numpy()` API builders, `rebalance_frequency` gating, progress-bar + `elapsed_seconds`/`RunDiagnostics` instrumentation, `max_execution_seconds` loop deadline, and a documented measurement log (`docs/ENGINE_ISSUES.md`).

---

## 4. Audit findings — Engineer: integrity, data leaks, security

### 4.1 Findings

| Sev | Finding | Location | Fix |
|-----|---------|----------|-----|
| Critical* | **No authentication on any endpoint.** `GET /api/strategy-library` returns full strategy source; `/api/live/*` exposes positions/blotter; POST endpoints exec code and place paper orders. `docs/ARCHITECTURE.md:161` claims an "**authenticated** operator" but zero auth is implemented — the actual boundary is "server binds to localhost". | `main.py:39-44` (CORS `:3000` only); all of `api/*` | Keep API strictly 127.0.0.1, **or** add auth (reverse-proxy basic-auth/SSO) before any network exposure; update `ARCHITECTURE.md:161` to reflect reality. *Critical only if reachable beyond localhost.* |
| High* | Arbitrary code execution via every strategy/weighting endpoint: client `code` → `exec(compile(...))` in the server process. The "no file/process builtins" trim is cosmetic — attribute access reaches `os`/`subprocess` trivially. Defensible for the documented single-operator model, but the `runner.py:6-8` docstring claim is misleading. | `api/backtest.py:148` → `engine/runner.py:138`; `api/risk.py` custom optimizer → `engine/weighting.py:57` | Accept + document as "single trusted operator, no sandbox" (remove the misleading claim), or ship subprocess isolation (`docs/ARCHITECTURE.md:164-166`) before any untrusted exposure. |
| Medium | Internal exception text returned to clients (`str(exc)`), incl. absolute parquet paths; `jobs.py:93` stores it and `/backtest/run/{id}` serves it; frontend `downloadFile` shows `detail`. | `api/backtest.py:178-180,417-419`; `api/live.py:124,162,173,212-214,219,260-262,296,331-333`; `api/portfolio.py:187-189`; `api/risk.py:360-362,450,883-885`; `api/strategies.py:46`; `core/jobs.py:93` | Generic client messages; full traceback to server logs only. |
| Medium | Non-atomic read-modify-write in **all six** JSON stores; concurrent requests lose updates or interleave truncated JSON. | `core/portfolio_store.py:69-71`, `strategy_store.py:39-41`, `weighting_store.py:32-34`, `settings_store.py:60-62`, `blotter_store.py:70-73`, `nav_history_store.py:43-49` | temp-file + `os.replace()` (atomic on POSIX/Windows) and/or per-store `threading.Lock`. |
| Medium | Engine accepts non-finite weights/returns: `period_returns` divides by `close.shift(1)` (0/NaN prior close → ±Inf); `.fillna(0.0)` does **not** fill Inf; strategy-returned weights `fillna(0)`-ed but never validated finite → Inf/NaN flows into `cumprod` and every metric. | `engine/backtest.py:304, 431, 446` | `np.isfinite` validation on weights and `period_returns`; raise with clear message or zero-fill. |
| Medium | Timezone mix: NAV day-key + auto-sync attempt-day use server-local `date.today()`; blotter uses UTC. A server west of UTC mislabels days; DST boundary double-counts the per-day upsert. | `core/nav_history_store.py:41`; `core/blotter_store.py:63`; `core/auto_sync.py:100` | Single explicit UTC date for all three. |
| Medium | `jobs.py` status race: `get_job` mutates `status="error"` on timeout as a side effect of polling; the still-running worker can later overwrite it with `"done"` — a client can observe error→done. Timeout only applies on poll; hung threads never killed (documented). | `core/jobs.py:62-77` | Separate terminal "timed_out" flag the worker checks before writing final state. |
| Medium | Auto-sync overlap safe only in one process: `last_attempt_date`/`status` are process-local; two uvicorn workers would both launch sync subprocesses against the same Parquet cache. | `main.py:30`; `core/auto_sync.py` | Filesystem lockfile (`msvcrt`/`fcntl`) or single-sync constraint. |
| Medium | No rate limiting on compute-heavy endpoints; `/…/run/start` spawns an unbounded thread per call; a LAN caller can exhaust CPU/RAM. ⚠️ Half-resolved: a global background-job concurrency cap shipped (Phase F #2), but no per-endpoint rate limit — deliberately deferred while localhost-only, see README.md. | `api/backtest.py:271-293`; `api/portfolio.py:358`; `api/risk.py:708`; `core/jobs.py:100` | Semaphore/thread cap + simple rate limit on `/backtest`, `/portfolio`, `/risk`. |
| Low-Med | Silent NaN→0 for benchmark comparisons treats missing bars as 0-return days (dilutes stats). | `api/schemas.py:222-226` | Drop NaN days or interpolate; never fabricate 0-return days. |
| Low-Med | Partial-day bar capture: `--end` defaults to local `date.today()`; intraday sync may persist a partial bar as `manifest["last_date"]`, and auto-sync then skips re-syncing that day (5-day lookback limits damage). | `scripts/sync_norgate_cache.py:237` | Sync against last completed trading day; verify bar completeness. |
| Low | Path traversal in feed lookups: `PRICES_DIR / f"{symbol}.parquet"` / `MEMBERSHIP_DIR / f"{index_symbol}.parquet"` from user strings (must be a valid parquet; low impact). ✅ Resolved 2026-08-08: `validate_symbol`/`validate_index` (Phase F path-traversal guards) reject `/`, `\`, `..`, and a leading `.` before any path is constructed — see `data/symbol_validation.py`, `tests/test_symbol_validation.py`. | `data/cache_feed.py:40, 49`; `data/timeseries_db.py:51` | Reject symbols containing `/`, `\`, `..`, or leading `.`. |
| Low | `.claude/launch.json` + `.claude/settings.json` were git-tracked (editor config; no secrets found). ✅ Resolved 2026-08-08: `.claude/` (and dev-local `reasonix.toml`) added to `.gitignore`; untracking done by the operator (git rm --cached — blocked for agents by the repo's git guardrails). | `.gitignore` | — |

### 4.2 Secrets / hygiene status (verified)

- `backend/.env` is **untracked** (`.gitignore` covers `.env`, `.env.*`); contains only a comment, no values.
- `backend/.env.example` (tracked) and `frontend/.env.local` (untracked, `NEXT_PUBLIC_API_URL=http://localhost:8010/api`) contain nothing sensitive.
- **No API keys / IBKR credentials anywhere** (by design: the Gateway holds the session; Norgate updater holds the subscription).
- `NEXT_PUBLIC_*` surface: only `NEXT_PUBLIC_API_URL` (a localhost URL) — nothing internal.
- No SSRF surface (no HTTP client in `app/`); `subprocess` only runs the two known sync scripts with `sys.executable`; DuckDB queries parameterized; no `pickle`/`yaml.load`; deps pinned.
- CORS is tight (`http://localhost:3000` only). Note: `frontend/.env.local` points at `:8010` while CORS allows origin `:3000` — works because the page origin stays `:3000`; if the frontend is ever served elsewhere, browser calls get CORS-blocked (functional, not security).
- Frontend `api.ts` handles `!res.ok` cleanly (status-only messages), but `downloadFile` surfaces `detail` (ties to the error-leak finding).

### 4.3 What's already handled well

Lookahead-free N→N+1→N+2 engine; survivorship-bias-free universes with membership eligibility clamps; dividend/split correctness (CAPITAL-adjusted closes, explicit dividends, split-ratio inference); secrets hygiene; paper-port guard; no SSRF; parameterized SQL; structured `{ok,error}` responses; progress-bar job framework with honest runtime ceilings; append-only blotter; idempotent per-day NAV upsert; strong test coverage for stores/jobs/engine/margin/API.

---

## 5. Report formatting rework spec (PDF one-page + Excel all-details)

> **Status: IMPLEMENTED 2026-08-04** — the one-page PDF band layout, the new Excel sheets
> (`Monthly_Returns`, `Cost_Summary`), per-row ExPost formats, autofilters, and margin/sector
> formats below are all in `render_pdf`/`render_excel` and verified (pypdf page count = 1 across
> plain/12yr/reg_t/reg_t+tax scenarios; 19-sheet workbook). The §5.3 optional item 6 (extending
> `TearSheetData` with Leverage_Series / Sector_Exposure / Diagnostics) is still open.

### 5.1 Current PDF layout inventory (`reporting/tear_sheet.py` `render_pdf`, lines 290-678)

Usable frame on letter: margins top 0.4in / bottom 0.4in / left+right 0.5in → **7.5in wide × ~9.2in tall** (10.2in frame).

- **Page 1** (≈58% full): kicker (9pt) + title (20pt) + subtitle line; "Executive Summary" navy banner (0.50in); 6-row headline table (~0.9in); "Growth of $1" banner + chart `7.0×2.2in`; 6.5pt disclaimer; `PageBreak`.
- **Page 2** (fills to **9.76in** → overflows): "Fund Parameters" banner + table (9 rows, ~2.6in) side-by-side with "Ex-Post Analytics" stats (10 rows) in a `fund_row_table`; "Drawdown" banner + chart `7.0×1.65in`; "Trailing Performance Horizons" banner + 9-col 2-row table (~0.97in); two-up band (left: "Monthly Returns" banner + heatmap at 6.5pt/pad-3 ≈ 1.15in for 5 years; right: "Top 10 Holdings" banner + 11 rows × 17pt ≈ 2.60in → band height **3.10in**, driven by the fixed 11-row holdings table); 8 full-width navy banners total ≈ 4.0in.
- **Page 3+**: "Monthly Returns (Chart)" bar chart `7.0×1.65in` (duplicates the heatmap); Cost waterfall (KeepTogether, 6 rows); "Margin & Financing Reg T" (13 rows ≈ 3.17in); "Forced Liquidation Events" (up to 16 rows ≈ 3.65in); "Tax Summary" (10 rows ≈ 2.44in).
- **Final page**: full `DISCLOSURES_TEXT` (5 paragraphs).

Typical runs: **4 pages** (institutional) to **5 pages** (Reg T + tax).

### 5.2 One-page PDF plan

1. **Kill the 8 full-width navy banners** → 6pt bold-navy inline sub-labels (`leading 8, spaceBefore 2, spaceAfter 1`, ≈0.11in each vs 0.50in). Saves ≈0.39in × 8.
2. **Three-column stat band** in one outer table `[2.45, 2.60, 2.45]in`: Headline metrics (6 rows) | Ex-Post Net/Gross (11 rows) | Fund Parameters (10 rows), all 6pt, pad 2 (row = 0.156in; 11 rows drives the band).
3. **Charts side-by-side**: equity curve + drawdown at `3.65×1.45in` each in `[3.65, 0.20, 3.65]in` (saves ~2.4in vs stacked).
4. **Delete the monthly bar chart** (`_monthly_bar_png`, lines 249-276 + call 544-550) — duplicates the heatmap.
5. **Heatmap + holdings** stay two-up at 5.5-6pt, pad 1.5-2: heatmap `[0.40]+[0.33]×12 = 4.36in`, holdings `[1.65, 1.05] = 2.70in` in outer `[4.65, 0.15, 2.70]in`.
6. **Cost → one-line strip** (banner-free): 6 columns, one data row (`Trading x% · Financing x% · Short x% · MER x% · Total x%`), ≈0.26in.
7. **Disclosures page removed.** Full `DISCLOSURES_TEXT` already lives in Excel tab #1; PDF keeps the 7pt "CONFIDENTIAL" footer (lines 279-287) + a 5.5pt one-liner "Full disclosures & detail: see the companion Excel workbook." **Rewrite the page-1 disclaimer** (line 376) which currently says "see full Disclosures on the final page."
8. **Margin/Tax optional band** (only when `margin_mode=reg_t` or `tax_summary` present): two 5.5pt sub-tables side-by-side, `[3.85, 0.20, 3.45]in` (margin 12 rows ≈ 1.70in; tax 9 rows ≈ 1.30in).

**Space budget (target ≤ 9.0in):**

| Band | Contents | Height |
|------|----------|--------|
| A | Kicker + Title (13pt/16) + subtitle + 5.5pt disclaimer line + gaps | 0.55 |
| B | 3-column stat band (3 sub-labels + max 11 rows × 0.156) | 1.82 |
| — | gap | 0.06 |
| C | Equity + drawdown charts side-by-side 3.65×1.45 | 1.45 |
| — | gap | 0.06 |
| D | Monthly heatmap (≤12yr × 0.133) ‖ Top holdings (11 × 0.156) | 1.82 |
| — | gap | 0.06 |
| E | Trailing horizons (2 rows × 0.156 + label), `[0.83]×9` | 0.41 |
| — | gap | 0.04 |
| F | Cost strip (2 rows × 0.156) | 0.26 |
| — | gap | 0.04 |
| G | Margin/Tax band (optional, worst case 12 rows) | 1.70 |
| — | gap | 0.04 |
| H | Excel-pointer line | 0.10 |
| | **Total without G / with G** | **6.75 / 8.45** ✓ |

Cap heatmap at 12 years on the PDF ("last 12 shown"); full history stays in Excel.

**Exact widths/paddings:** stat-band inner sums must **exactly** equal outer cells (headline 1.75+0.70=2.45; ex-post 1.15+0.725+0.725=2.60; params 1.55+0.90=2.45). Fonts: 6pt default for stat tables, 5.5pt only for heatmap/margin/tax. Shorten "Reg T / FINRA 4210 Compliant (this run)" → "Reg T / FINRA 4210 Compliant" (38→29 chars fits 1.75in at 6pt).

**Matplotlib:** `_equity_curve_png`/`_drawdown_png` → `figsize=(3.95, 1.57)`, ticks 6pt, legend/ylabel 5.5pt (aspect 2.515 ≈ rendered 3.65/1.45 → no distortion). Delete `_monthly_bar_png`.

### 5.3 Excel "all details" plan (`render_excel`, lines 684-952)

Current: up to 17 sheets (Disclosures, Executive_Summary, Run_Parameters, ExPost_Analytics, Daily_Series + 12 conditional). Detail gaps:

1. **`Monthly_Returns` sheet** — the PDF heatmap (`monthly_returns_table`) exists **nowhere** in Excel; `Monthly_Attribution` is a different number (per-symbol contribution sums). Add Year × Jan..Dec matrix, freeze B2, `0.00%`, ColorScaleRule `B2:M{n}` (mirror lines 939-950).
2. **`Cost_Summary` sheet** — `data.cost_totals` appears in the PDF but **not in Excel**: 5 annualized ratios (`0.00%`), 5 dollar totals (`$#,##0`), 10 Reg T fields (`schemas.py:88-112`; days as `0`, dollars `$#,##0`).
3. **ExPost_Analytics misformat** — line 862 applies column format `"0.00"` to all Gross/Net → `max_drawdown`/`jensens_alpha`/`m2_alpha`/`r_squared` render `-0.19` not `-19.00%`. Switch to row-oriented format keyed by metric (ratios `0.00`; fractions `0.00%`; duration `0`).
4. **Autofilters** on all row-data sheets (Daily_Series, weights, contributions, monthly, holdings, sector, liquidity, factor, margin, realized gains, blotter).
5. **Number formats missing**: `Margin_Events` (`reduced_fraction` → `0.0%`; `liquidated_dollars`/`amount` → `$#,##0`), `Sector_Attribution` (all numeric → `0.00%`).
6. **Optional (true "all details")**: `Trailing_Horizons` sheet; `Leverage_Series`, `Sector_Exposure`, `Additional_Benchmarks`, `Diagnostics` (data exists in API responses but isn't carried by `TearSheetData` — requires extending the dataclass at lines 127-163 + the three `_build_tear_sheet_data` fns); `Factor_Rolling` (rolling correlations currently dropped at lines 754-763).
7. **Guard rails**: move embedded-chart anchor `I2` → `K2` or a `Charts` sheet (new Daily_Series columns would collide); per-paragraph row heights on Disclosures instead of uniform 60pt.
8. Blotter is **not** truncated today (`[:15]` cap is PDF-only, line 613) — keep it that way; Trade_Blotter already has full detail.

### 5.4 Implementation approach & risks

- **Functions**: restructure `render_pdf` (lines 290-678) into §5.2 bands; delete the disclosures `PageBreak` block (676-678) and the monthly-bar block (544-550); rework all tables to §5.2 widths; add `subhead_style` + a generic `_table(rows, colWidths, font=6, pad=2, ...)` builder (kills ~100 lines of near-identical `TableStyle`); extend `render_excel` with new sheets/formats; resize `_equity_curve_png`/`_drawdown_png`; remove `_monthly_bar_png`.
- **New helpers**: `_subhead`, `_table`, `_monthly_heatmap`, `_cost_strip`, `_margin_tax_band`, `_write_monthly_returns_sheet`, `_write_cost_summary_sheet`, `_apply_autofilter`, `_apply_row_number_format`.
- **Risks**: (1) nested-table overflow — every inner `colWidths` sum must equal its outer cell exactly (the actual bug that previously capped holdings at 1.95in, comment at line 515); (2) wrap each band in `KeepTogether` so future content degrades to page 2 rather than a mid-table split; (3) matplotlib figsize must match rendered aspect or charts stretch; (4) font floor — 6pt default, 5.5pt only for dense tables; (5) 12-year heatmap cap; (6) compliance — removing the PDF disclosures page is acceptable because Excel tab #1 carries the full text + the footer carries CONFIDENTIAL + the pointer line; (7) **tests unaffected** — `test_api_backtest.py:356-397` and `test_api_margin_reports.py:83-114` assert only `%PDF-` magic / content-type / existing sheet names (additive).
- **Verification**: `len(pdf)` roughly halves; `" /Type /Page"` count = 1; `pd.read_excel(sheet_name=None)` shows `Monthly_Returns` + `Cost_Summary`; ExPost drawdown shows `-18.76%`; a Reg T + tax + 10-year heatmap run still renders one page.

---

## 6. MCP capability scoping (design for later implementation)

**Recommendation: make Heimdall an MCP *server* first** (its local data cache + engine are the unique asset); an MCP *client* (consuming external news/alt-data servers) is a later opt-in that contradicts the deliberately local data posture.

### 6.1 Proposed tools (thin adapters over existing handlers, not engine internals)

**Phase 1 — read-only (17 tools):** `list_strategies` (`core/strategy_store.py:44`), `get_strategy`, `list_portfolios` (`core/portfolio_store.py:74`), `get_settings` (`core/settings_store.py:54`), `get_data_coverage` (`api/data_coverage.py:48`), `list_universes` (`api/universes.py:42`), `search_symbols` (`api/symbols.py:37`), `run_strategy` (sync, `engine/runner.py:170`), `run_backtest` + `get_backtest_result` (**async job pattern** — see below), `run_portfolio_backtest` + poll, `optimize_portfolio` + poll, `get_tear_sheet` (returns file path/base64, not raw binary), `get_live_account` (broker **read** only), `get_live_ex_ante_risk` (no broker needed), `get_live_ex_post_performance`, `get_live_blotter`.

**Heavy compute must use the existing job pattern** (`core/jobs.py` create_job/run_in_background/get_job, exactly as `api/backtest.py:272-279`): `run_backtest` returns `{job_id, status:"running"}` immediately; `get_backtest_result(job_id)` polls. Since the MCP server runs in the same process as FastAPI, it shares the same in-memory `_jobs` dict — no new machinery. Never make these synchronous tools (15-min job ceiling, hanging `on_rebalance` possible).

**Phase 2 — write tools** behind `HEIMDALL_MCP_ENABLE_WRITE_TOOLS` (default off): `save_strategy`/`update_strategy`/`delete_strategy` (`core/strategy_store.py:48,56,67`), `update_settings` (`core/settings_store.py:60` — mutates global defaults; deserves care) + audit logging.

**Phase 3 — live tools, gated hard:** `preview_rebalance` (places nothing; useful) behind `HEIMDALL_MCP_ENABLE_LIVE_TOOLS`. **`submit_rebalance` should NOT be a normal tool** — make it two-step: returns `{pending_confirmation, trades, estimated_cost}` writing to a new `core/pending_actions_store.py`; only a human click in the `/live` UI executes it. **`cancel_all_orders` stays out of MCP entirely** (it's a panic button). The `PaperGuardError` port guard (`live/execution.py:48,133`) protects against misconfiguration, not against an LLM deciding to rebalance — the failure mode is a paper order storm, not a live-port reach.

**Also register:** MCP resources (`heimdall://strategies`, `heimdall://settings`, `heimdall://data-coverage`) and a `summarize-strategy` prompt.

### 6.2 Server vs client, mount, deps

- **Server first**, mounted in `backend/app/main.py` after line 59: `app.mount("/mcp", mcp.streamable_http_app())`; default transport **stdio** for local agents (Claude Code/Desktop spawn it as a subprocess — zero network surface).
- New package `backend/app/mcp/` (`server.py`, `tools_read.py`, `tools_write.py`, `tools_live.py`, `client.py`). Dep: `mcp==1.9.x` added to `backend/pyproject.toml` (pin per convention).
- **Client**: Phase 2, config-driven list (`HEIMDALL_MCP_CLIENT_SERVERS`, default empty), consumed only by an in-app agent loop — never a blind passthrough.

### 6.3 Security for MCP

1. stdio default; HTTP binds `127.0.0.1` only (`HEIMDALL_MCP_HOST`, never `0.0.0.0`).
2. Bearer token on the HTTP transport (`HEIMDALL_MCP_TOKEN` via FastMCP auth handler or middleware); empty token = stdio-only, HTTP refuses to start. Token lives only in `backend/.env`, **never** `NEXT_PUBLIC_*`.
3. Tool allow-listing via config flags, all default off except read-only.
4. One active MCP compute job at a time (semaphore in `mcp/server.py`, same idea as `client_id_pool.py`); second `run_backtest` returns "a backtest is already running".
5. No auth today → no sessions → job polling is trust-equivalent to the REST API (fine for single operator); note `job.owner` for the multi-user future.
6. **Never expose `scripts/sync_*` / auto-sync triggers as tools** — only `core/auto_sync.py` writes the Parquet cache.

### 6.4 Frontend

Path A (recommended): backend-hosted agent endpoint `POST /api/agent/chat` (new `backend/app/api/agent.py`) running the agent loop against the tool callables directly; new `/assistant` page + `AgentPanel.tsx` reusing `NavShell`/`api.ts` helpers; nav link gated on `NEXT_PUBLIC_AGENT_ENABLED` (default false). Keeps all MCP traffic and secrets server-side. Path B (browser→streamable-http proxy) duplicates the loop and leaks the token — avoid.

### 6.5 Phasing

1. **P1 read-only MVP**: dep + config keys; `app/mcp/{__init__,tools_read,server}.py`; mount; `tests/test_mcp_tools.py` against existing `FakeFeed` fixtures; `docs/MCP.md`. ✅ DONE 2026-08-06
2. **P2 write tools + client**: `tools_write.py` behind flag + audit log; `HEIMDALL_MCP_CLIENT_SERVERS`; `app/mcp/client.py` with namespaced tools (`ext_news__*`); tests. ✅ **write tools done 2026-08-06** (`tools_write.py` behind `HEIMDALL_MCP_ENABLE_WRITE_TOOLS` + `core/mcp_audit.py` append-only audit log + curated `update_settings` subset + 7 new tests in `tests/test_mcp_tools.py`; the external-client piece — `HEIMDALL_MCP_CLIENT_SERVERS` / `client.py` — was **not** part of the requested scope and remains open).
3. **P3 live gating + panel**: ✅ **DONE 2026-08-08** — `tools_live.py` (`preview_rebalance` stages a pending action + `list_pending_actions`) behind `HEIMDALL_MCP_ENABLE_LIVE_TOOLS`; two-step submit via `core/pending_actions_store.py` (TTL + idempotency + atomic claim so confirm executes exactly once) + `api/agent.py` (`GET /agent/pending`, `POST /agent/confirm`, `POST /agent/pending/{id}/cancel`), wired into the `/live` Pending Confirmations panel; plus `POST /agent/chat` (agent loop over the same tool callables, OpenAI-compatible, gated by the same flags) + the `/assistant` page (nav gated on `NEXT_PUBLIC_AGENT_ENABLED`). `cancel_all_orders` stays out of MCP. Tests: `test_pending_actions.py`, `test_api_agent.py`, `test_api_agent_chat.py`, MCP live-tool tests in `test_mcp_tools.py`.
- **Out of scope**: process isolation (only needed for untrusted users — MCP on a single-operator machine doesn't create them); multi-tenant auth; persistent job queue.

---

## 7. Prioritized remediation plan

> **Deployment context (2026-08-04, from the operator):** the app is localhost-only today and will not be
> deployed yet. When it is, it will sit behind a cloud **IAM authenticator** (edge layer), and it remains a
> single-operator tool. Consequences for this plan:
> - **No in-app authentication is needed.** The "no auth" finding (§4.1) is mitigated by the edge IAM for
>   deployed use and by localhost binding today. Requirements that remain: never bind `0.0.0.0` directly
>   (IAM must sit in front), and fix the misleading "**authenticated** operator" wording in
>   `docs/ARCHITECTURE.md:161` to "operator authenticated by the edge IAM layer".
> - Code-exec / rate-limiting findings drop to Medium-at-worst (only the operator can reach the app). Cheap
>   hardening (path traversal, atomic writes, error leakage, finite-value validation) stays in Phase A.
> - Phase F below is adjusted accordingly (auth item removed; MCP unchanged).

> **✅ Implementation status (2026-08-08): Phases A-E implemented and verified, plus Phase F
> #2 (job thread cap), #3 (path-traversal guards), #4 (auto-sync filesystem lock), and #5
> (MCP Phase 1 read-only server, **Phase 2 write tools**, and **Phase 3 live gating** — the
> two-step preview/confirm rebalance path, the pending-actions store, and the /assistant
> panel).**
> Backend suite: 421 passed, 0 new
> lint errors; frontend `eslint .` and `tsc --noEmit` clean. The one pre-existing failure
> present at the 2026-08-04 close-out
> (`test_run_backtest_exposure_scaled_metrics_near_zero_for_dollar_neutral_strategy`) was fixed
> during Phase E — see that phase's entry for the root cause (pre-rate-series windows getting
> all-NaN risk-free rates) and the measured speedups.

Ordered by impact × effort, with the user-requested formatting workstream kept high:

### Phase A — Integrity & safety quick-wins (small, do first) ✅ DONE 2026-08-04
1. Validate finite weights/returns in the engine (`engine/backtest.py:304,431,446`) — raise clear error or zero-fill; covers the whole API surface.
2. Atomic JSON store writes (temp + `os.replace()`) in all six stores (§4.1).
3. Stop returning `str(exc)` to clients; map to generic messages + server-side logs (§4.1).
4. UTC-only day-keys for NAV/auto-sync (`core/nav_history_store.py:41`, `core/auto_sync.py:100`).
5. `jobs.py` timeout status race fix (separate terminal `timed_out` flag).
6. Add `.claude/` to `.gitignore` if machine-local; confirm `.claude/*.json` contents are safe. ✅ done 2026-08-08 (`.claude/` + dev-local `reasonix.toml` gitignored).

### Phase B — Report formatting rework (user-requested; implement §5) ✅ DONE 2026-08-04
1. `render_pdf` → one-page band layout per §5.2 (drop banners, 3-col stat band, side-by-side charts, kill monthly bar chart, cost strip, disclosures→footer+Excel pointer, optional margin/tax band).
2. `render_excel` → add `Monthly_Returns` + `Cost_Summary`, ExPost row-level formats, autofilters, Margin_Events/Sector formats, chart anchor guard (§5.3).
3. Resize matplotlib figs; delete `_monthly_bar_png`; add `subhead_style` + `_table` builder (§5.4).
4. Verify: 1 `/Type /Page`; new sheets present; `-18.76%` not `-0.19`; Reg T + tax + 10y heatmap still one page; existing report tests green.

### Phase C — Tax & compliance correctness (numbers are wrong today) ✅ DONE 2026-08-04
1. Wash-sale quantity proration + identity-based replacement test (`tax_lots.py:168,175-178`) + tests.
2. Multi-sleeve tax AUM anchor: pass sleeve-allocated capital into whole-share runs (`backtest.py:457`, `sleeves.py`, `api/portfolio.py:253-268`, `api/risk.py:602-617`).
3. Short-side tax lots (or at minimum a "short side not tax-modeled" flag) — `tax_lots.py:102-105`, `taxes.py:107`.
4. Per-calendar-year netting + annual tax application (`taxes.py:88-111`).
5. Dividend rate default 37% or disclosed direction-of-error; cross-sleeve wash detection; refresh `DISCLOSURES_TEXT` (§2.1 findings 5, 7, 8).
6. Reg T compliance verdict: include initial-margin violations; distinguish revolver-absorbed vs unfunded breach days (`tear_sheet.py:329-333,775-779`, `margin_ledger.py:220-221,234-251`).

### Phase D — Live-trading controls & record-keeping ✅ DONE 2026-08-04
1. Order-level blotter: persist `(orderId, status, filled, avgFillPrice)`, monotonic `seq`, idempotency key (`api/live.py:340-352`, `live/execution.py:143-145`, `ibkr_client.py:150-155`).
2. Pre-trade margin gate via IBKR what-if (`live/execution.py:123-145`).
3. Append-only NAV history keyed by UTC timestamp with per-day final flag (`nav_history_store.py:35-47`).

### Phase E — Performance pass (all §3, highest leverage first) ✅ DONE 2026-08-06
1. `shrinkage_covariance` einsum (F1); skip discarded whole_shares build (F8); conditional `blended_weights_history` (F9); lru_cache the 3 per-request file reads (F17); Excel column-level formats (F19); membership precompute (F3); `schemas.py` zip-array builders (F4/F5).

Measured wins (before → after): `shrinkage_covariance` phi_hat ~44x (177.9ms → 4.0ms on a 1000×300 fit, bit-identical math); membership extraction ~6.8x (28.8ms → 4.2ms per full-window pass on an S&P-500-like 390×505 matrix); `build_leverage_series` ~4.1x and `build_margin_ledger_series` ~5.2x (2500-day series); Excel per-cell number-format pass 1160ms → 5ms on a 600k-cell weights sheet (column-level `<col style>` formats; width scan capped at header + 25 sample rows). Backend suite: 409 passed (was 408 + 1 pre-existing failure). The one pre-existing failure — `test_run_backtest_exposure_scaled_metrics_near_zero_for_dollar_neutral_strategy` — was fixed as part of this pass: it turned out to be a real bug, not a test-data artifact (a backtest window predating the synced risk-free-rate series' 2024-07-25 start got all-NaN daily rates from `reindex(method="ffill")`, silently poisoning every regression-based metric; `_daily_risk_free`/`sharpe_ratio` now fall back to the earliest available rate for leading days).

### Phase F — Security hardening before any network exposure (incl. MCP)
1. ~~Auth~~ *(resolved by deployment context: edge IAM + localhost binding — no in-app auth needed; reword the misleading "authenticated operator" claim in `docs/ARCHITECTURE.md:161`).*
2. Rate limiting / job thread cap on `/backtest`, `/portfolio`, `/risk` — **thread cap done 2026-08-06** (`core/jobs.py` `MAX_CONCURRENT_JOBS` bounded semaphore, default 2, env-overridable; excess jobs queue in order instead of GIL-thrashing together). *Rate limiting itself still open (only matters if the edge IAM doesn't already throttle).*
3. Path-traversal guards on symbol/index strings; feed symbol validation (§4.1). ✅ **DONE 2026-08-06**: `app/data/symbol_validation.py` (`validate_symbol` — strict ticker charset `[A-Za-z0-9._-]`, no `..`; `validate_index` — permissive for real index names but rejects separators/`..`/control/Windows-reserved chars), wired into every feed entry point that builds a filename (`CachedFeed` reads+writes, `DuckDBFeed` bulk+membership, `CompositeFeed` all entry points so the live Norgate fallback leg is covered too) and into `/api/symbols` search. `tests/test_symbol_validation.py` (unit + per-feed integration, incl. valid-symbol regression) + `test_api_symbols.py` traversal-query test.
4. Auto-sync filesystem lock for multi-process safety (§4.1). ✅ **DONE 2026-08-06**: `core/auto_sync.py::sync_lock()` — non-blocking cross-process exclusive lock (`msvcrt.locking` / `fcntl.flock`, no-op fallback with warning) around `_run_sync()`; a second worker skips the sync instead of launching a concurrent subprocess against the same Parquet files. Tests in `test_auto_sync.py` (exclusion while held, re-acquire after release, parent-dir creation).
5. MCP implementation per §6 (phases 1-3) — **Phase 1 (read-only) done 2026-08-06** (see `docs/MCP.md`): `app/mcp/` with 17 read-only tools (incl. `run_saved_portfolio_backtest` for library portfolios) + 3 resources + `summarize-strategy` prompt, stdio default transport (`python -m app.mcp`), token-gated streamable-HTTP mount, one-active-MCP-compute-job semaphore, `tests/test_mcp_tools.py` (11 tests, hermetic via FakeFeed). **Phase 2 (write tools) done 2026-08-06**: `tools_write.py` (`save_strategy`/`update_strategy`/`delete_strategy`/`update_settings`) registered only when `HEIMDALL_MCP_ENABLE_WRITE_TOOLS` is set (default off), `core/mcp_audit.py` append-only audit log (`data/mcp_audit.jsonl`) recording every accepted mutation, `update_settings` exposing a curated subset of `EngineSettings` (Reg-T/tax fields excluded), 7 new tests (18 total in `tests/test_mcp_tools.py`), docs updated. Phase 3 (live gating) remains.

---

## 8. Verification & regression notes

- **Run:** `cd backend && .venv/Scripts/python -m pytest -q` and `.venv/Scripts/python -m ruff check .`; `cd frontend && npx eslint . && npx tsc --noEmit`.
- Report tests that pin current behavior: `test_api_backtest.py:356-397` (PDF magic + sheet names), `test_api_margin_reports.py:83-114` (content types) — formatting rework is additive; keep them green and extend with the §5.4 verification checklist.
- Tax changes must extend `test_taxes.py` / `test_tax_lots.py` / `test_margin_ledger.py` (existing wash-window, leap-day, short-flip, Reg T short-financing regressions must stay green).
- MCP tool tests live in `tests/test_mcp_tools.py` (18 tests, hermetic via the same `FakeFeed` fixtures the API tests use — no real Norgate/DuckDB dependency). The GitHub Actions frontend job runs `eslint` + `tsc --noEmit`; both are clean on `dev` (2026-08-06, after the NavShell/BacktestResultPanel lint fixes).

---

## 9. Open items / decisions needed

1. **JMTL reference file unavailable** (repo 404). Density target = code-documented JMTL style (§5). If a copy surfaces, refine §5 against it.
2. **Auth posture:** resolved 2026-08-04 — localhost-only now; edge IAM authenticator at deploy time; no in-app auth required. Remaining: keep direct binds off `0.0.0.0`, reword `docs/ARCHITECTURE.md:161`.
3. ~~**Multi-sleeve tax**: confirm the sleeve-capital allocation fix direction (per-sleeve `weight × fund_aum`).~~ Resolved — shipped as Phase C item 2, ✅ DONE 2026-08-04 (§7).
4. ~~**Wash-sale strictness**: quantity proration (§2.1 finding 2) is the fix direction — confirm acceptable scope (still no basis carry/deferral, which stays disclosed).~~ Resolved — shipped as Phase C item 1, ✅ DONE 2026-08-04 (§7); basis carry/deferral remains a disclosed simplification, not a gap.
5. **Excel "all details" breadth**: implement only §5.3 items 1-5 (recommended) or also the optional 6 (Leverage_Series / Sector_Exposure / Diagnostics require extending `TearSheetData`).
