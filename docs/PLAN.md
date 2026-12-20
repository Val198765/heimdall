# Heimdall — Living Build Plan & Status

**Last updated:** 2026-12-20 (walk-forward ex-ante optimization + weight-history report, OOS optimization route & strict OOS data/read-only locks, frozen-project/live/deletion hardening, Functions & Examples guide)
**Current commit:** `7a4004c` on `dev`; this round's UX/accounting/optimization/scale-audit/guides/lockdown changes are in the working tree pending explicit user approval to commit/push
**Purpose:** this is the single, frequently updated operating plan. Update the status snapshot,
work queue and changelog here whenever a session ships, uncovers or re-prioritises work.
`ROADMAP.md` is the historical archive; `FUTURE_IDEAS.md` / `ENGINE_ISSUES.md` hold deeper notes.

---

## 1. Current status snapshot

| Area | Status | Notes |
|---|---|---|
| Docker-first runtime | ✅ Running | backend `:8000`, UI `:3000`, noVNC `:6080`, paper IB Gateway `:4002`; all healthy after restart |
| Norgate Data Updater (NDU) | ✅ Connected | Windows host NDU at `:38889`; host auto-start supervisor at `:38890` |
| IBKR paper account | ✅ Connected | `/api/live/account` connected (paper account), auto-login with current image; no 2FA needed |
| Accounting engine | ✅ Authoritative | double-entry ledger, whole shares / integer futures, auction fills, ADV caps, FX/margin, per-short collateral subaccounts + 102% collateral, per-contract futures margin subaccounts + old→new roll transfers + excess-margin VM draw, borrow fees/dividends, cash parking, 2% independent free-cash floor backed by revolver/margin borrow, leverage >1x up to max_gross_leverage, futures rolls, events |
| Strategy Console | ✅ Shipped | minimal code/universe/dates + alpha/beta fund role, saved strategy library (15 seeded examples incl. 3 ML + Beta core), no run-history UI; defaults to point-in-time index universe + index benchmark (fixed tickers marked advanced); full ex-post stats table (Sharpe/Sortino/Calmar/Omega/drawdown/ulcer/VaR/CVaR/skew/kurtosis/etc.) + expanded benchmark comparison; result tabs Summary / Daily Holdings / Events / Ledger / Trades; OOS runs disabled (reserved for frozen layered portfolio), locked when project frozen/deployed |
| Portfolio & Layers / Risk & Optimization | ✅ Shipped | Stage 2: layer alpha funds + single beta fund with allocation weights; ledger-backed sleeves on full trading-day calendar (T+1 close execution); **walk-forward dynamic ex-ante allocation** re-solved at each allocation rebalance from prior ex-post returns only (no lookahead) with a full weight-history chart/table, per-sleeve IC/breadth/effective-breadth/IR/active-risk diagnostics, benchmark-relative ex-ante target TE + realized ex-post TE; Validation optimize records metadata unlocking the one-time OOS Optimization after freeze; fixed-layer Portfolio OOS ignores risk optimization; first one-time OOS route records framework and locks project forever; live deployment under construction |
| Exports | ✅ Shipped | CSV zip, direct-xlsxwriter Excel workbook (fast), modular PDF report engine (`pdf_report/`): full 10-page Board / IC review, 4-page IC pack and 1-page dense Investor/LP fact sheet; template selector in API/UI/MCP; clean navy/cool-blue/orange design + dense tables/heatmaps; page 1 Executive Summary and a clear goal on every subsequent page |
| Index benchmark comparison | ✅ Shipped | `universe_index` runs attach Norgate index level series (e.g. `$SPTSX60TR.ca`) + ex-post IR/TE/alpha/beta/capture metrics; shown in UI and PDF |
| Live paper trading | ✅ Core shipped / ⚠️ verify orders | unified accounting signal path, Settings/overrides, shorts, futures multipliers, MKT for futures/FX, symbol normalisation (`.ca`, share classes, dated futures), TSE routing; **no paper orders submitted yet** (previews only); read-only `GET /api/live/reconciliation` compares broker account/open orders with blotter |
| Cash clarity | ✅ Shipped | API/UI/report define unrestricted Operating, per-short Restricted collateral, Parked (swept), per-contract Futures margin, Free/available, Total cash, Base value, plus per-subaccount ledger detail (`cash_subaccounts`) |
| Strategies runtime sandbox | ✅ Fixed / ⚠️ bounded | guarded NumPy/Pandas internal imports; empty weights = 100% cash allowed; strategy timeout exists, no hard process kill for a hung call |
| MCP / AI assistant | ✅ Updated | Read tools: strategies/portfolios/projects, saved ML models, settings/data coverage/universes/symbol search, authoritative accounting backtest + result reads/exports; write tools (opt-in) cover strategies with `layer_type` alpha/beta and project create/update/freeze/deploy/delete; live tools opt-in behind flag; 5 resources, stdio always available; no legacy compute tools |
| Scheduled EOD NAV snapshot | ✅ Shipped | `core/nav_snapshot.py` daemon thread captures a final weekday snapshot at 21:05 UTC (configurable via `HEIMDALL_NAV_SNAPSHOT_*`); dedupes per UTC day, safe under tests / broker errors |
| Backend verification | ✅ 382 active tests pass | `pytest -q` after excluding the 30 legacy-only test files pending user-run deletion (AGENTS.md); ruff clean; pre-cleanup live smoke validated walk-forward optimization weight history + Test2 frozen/live block |
| Frontend verification | ✅ Clean | `npx tsc --noEmit`, `npm run lint`, `npm run build` (15 routes incl. `/guides`, `/guides/examples`, `/guides/api`); all routes return 200 in rebuilt Docker stack |
| Project workspace & lifecycle | ✅ Shipped | `/api/projects` CRUD (`projects.json`), sidebar project selector + 5-step workflow stepper, Project Home (`/`) brief, lifecycle panel, linked artifacts, delete-with-confirmation (any lifecycle status; linked artifacts preserved). Dates entered as beginning + 2 gates + OOS end (derived contiguous windows; no overlaps/gaps), immutable after creation (409). Lifecycle `building` → `frozen` → `deployed`: OOS data hidden in every step (accounting, notebooks/explorer, strategies, portfolio, optimization) while building and while frozen before `oos_evaluated` (Validation-end cap); freeze requires ≥1 alpha fund, exactly 1 beta fund, linked layered portfolio, then locks project + linked notebooks/strategies/portfolios (not editable/deletable; notebooks read-only/execution+save_model locked in frozen context); one-time OOS via fixed-layer Portfolio OOS (optimization ignored) or walk-forward Risk Optimization (requires recorded Validation optimize); first route records `oos_framework`, locks forever, blocks other route; live deployment under construction (UI deploy notice; live preview/rebalance/risk blocked for non-deployed linked portfolios). |
| AI / ML framework | ✅ Shipped | `research/ml_framework.py` exposes `ml` in Research Lab notebooks and Strategy Console (`RidgeRegressor`, `LogisticClassifier`, `build_panel`, `CrossSectionalModel`, `weights_from_scores`, `default_splits`); plain-JSON model artifact persistence (`ml.save_model` in notebooks, read-only `ml.load_model` in notebooks/Strategy/OOS/live, `/api/ml-models` + MCP reads); 3 ML example strategies + Beta core seeded in the normal library; Research Lab “ML template” notebook follows build-safe Train → Validation and a guarded one-time OOS cell after freeze. Docs: `docs/ML_FRAMEWORK.md` |

### Startup after a reboot

1. Start Docker Desktop.
2. In PowerShell at the repo root:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\setup\docker_up.ps1
   ```
   This starts/waits for Docker Desktop, starts the host NDU supervisor (`:38890`) and runs
   `docker compose up -d` (no rebuild by default; pass `-Build` to rebuild images).
3. Verify:
   - UI: http://localhost:3000
   - API health: http://localhost:8000/api/health → `200`
   - NDU status: `GET /api/data-status/ndu` → `ndu_connected: true`
   - Live paper account: `GET /api/live/account` → `connected: true`
   - noVNC (only if login/2FA needs attention): http://localhost:6080/
4. If the Gateway shows “version no longer supported”:
   ```powershell
   docker compose pull ibgateway
   docker compose up -d --force-recreate ibgateway novnc
   ```

Useful commands:
```bash
cd backend && .venv/Scripts/python.exe -m pytest -q && .venv/Scripts/python.exe -m ruff check .
cd frontend && npx tsc --noEmit -p tsconfig.json && npm run lint && npm run build
```

---

## 2. What is already done (recent milestones)

- `b9cd924` — **Runtime + analytics + reporting upgrade**
  - fixed NumPy/Pandas lazy import in strategy sandbox (ES futures `__import__` error)
  - all-empty weights allowed (Cash Parking / Sweep Demo works as 100% cash)
  - strategy safety: arbitrary imports remain blocked; clearer exception type in errors
  - removed “Load past runs” / run-history archive; latest run only for result tabs/exports
  - explicit cash breakdown + definitions across API, UI, CSV/Excel and PDF
  - PIT index benchmark (`$SPTSX60TR.ca` etc.) with IR, tracking error, active return, beta,
    Jensen alpha, capture, hit rate, correlation, R², M²; UI + PDF comparison
  - institutional 5-page PDF fact sheet: simulated disclaimer, identification, performance +
    benchmark tables, NAV/drawdown chart, monthly return chart, calendar monthly tables,
    exposure chart, composition/top holdings, cash definitions, costs/P&L, events, methodology
- `17262cf` — **Live paper-trading parity + gateway/noVNC**
  - live target weights use unified accounting signal path (overrides, shorts, continuous
    futures alias resolution)
  - IBKR ↔ Norgate symbol normalisation; Canadian `.ca` routing fixed to primary exchange `TSE`
  - futures point-value sizing, MKT orders for futures/FX, what-if fallback, broker-mark fallback
  - noVNC root opens console; Gateway updated to current image (paper auto-login works)
- `620155b` — **Docker-first verification + cleanup**
  - migrated native app state into Docker volume; removed stale 501MB vendor cache
  - fixed SQLite ownership in volume; added `migrate_native_data.ps1`
  - surfaced run-save errors in diagnostics; docs/Dockerfile cleanup
- `11bd395` — **Accounting realism + artifacts + exports**
  - shorts with 102% restricted collateral, borrow fees/payable, short dividends
  - parked-cash sweep/disinvestment
  - continuous futures roll config (`futures_contract_offset`, roll days before expiry) + events
  - event log (dividends, splits, shorts, rolls, delistings, index-removal exits)
  - persisted latest-run artifacts: daily holdings, cash/margin, ledger browser, trades
  - CSV zip / Excel / institutional PDF exports; 11 example strategies seeded as normal entries
- Earlier work: PIT Decimal fix, background jobs/progress, index addition/removal dates,
  strategy settings overrides, IBKR multi-currency snapshot, simplified single Settings page,
  removal of local market-data cache, NDU host supervisor, Docker Compose stack.
- Norgate investigation (2026-12-17): Norgate exposes PIT membership flags, watchlists, index
  price/total-return series and current fundamentals — **no daily index constituent weights**.
  Index-level benchmark comparison is implemented; weighted index attribution needs another data
  source.
- Current cleanup working tree (pending approval) — **legacy API/engine/MCP cleanup + guides redesign**
  - Removed active legacy surfaces: `/api/backtest/*`, legacy `/api/portfolio/backtest*`, `/api/risk/optimize*` + `/api/risk/walk-forward`, `/api/strategies/run`, `/api/weighting-library*`; legacy MCP compute tools (`run_backtest`, `get_backtest_result`, `run_portfolio_backtest`, `run_saved_portfolio_backtest`, `get_portfolio_backtest_result`, `optimize_portfolio`, `get_optimize_result`, `run_strategy`, `get_tear_sheet`); legacy `BacktestEngine`/sleeves/weighting/share-accounting/margin-ledger/tax-lot engine; legacy analytics (crowding, liquidity, factor_model, stress, taxes, treynor_black, attribution, walk-forward, param-walk-forward, tear_sheet_extras, costs) and tear-sheet reporting; saved weighting library. Shared helpers moved (`engine/rebalance.py` for `_rebalance_signal_days`, `api/common_schemas.py` for `Metrics`); active code depends only on the ledger accounting engine, accounting optimizer/ex-ante/fundamental-law/ex-post analytics, and strategy runner/snapshot/protocol.
  - Also removed dead legacy cache/sync stack references from active code (`data/feed.py` CompositeFeed removed; config `auto_sync_enabled` removed); legacy cache modules/scripts/tests are in the user-run deletion list (AGENTS.md forbids agent file deletion).
  - Legacy-only tests/route modules are excluded from active collection via user-run cleanup list; active suite is 382 passing, ruff clean.
  - Guides redesign: `/guides` overview polished for scannability/progressive disclosure + glossary/cheat-sheet/governance/expanded troubleshooting; `/guides/api` new production-style API reference with workflows, request/response examples, curl/TS snippets and error semantics; `/guides/examples` reorganized to be less crammed with searchable/collapsible functions, best practices and worked recipes; `/guides/api` and `Functions & Examples` added to sidebar; all legacy endpoint/tool references purged from active guides and main docs.
- Current follow-up working tree (pending commit approval) — **walk-forward OOS optimization, strict frozen/OOS locks, Functions & Examples guide**
  - **Walk-forward dynamic sleeve optimization (no lookahead)**: `POST /api/accounting/optimize` now re-estimates ex-ante sleeve allocations at every allocation rebalance (`allocation_rebalance_frequency`, default monthly) using only ex-post sleeve returns strictly before each decision date (expanding history; first decision seeds from saved sleeve weights) and applies targets at T+1 close. `diagnostics.optimization` includes `weight_history` (decision T / execution T+1, prior estimation window/obs, weights & changes, ex-ante TE, expected return/vol, basis/reason), initial/average/final sleeve weights, latest/avg/max ex-ante TE, realized ex-post TE vs benchmark, and per-sleeve diagnostics (return/vol/Sharpe, realized IR, active return/risk, approximate IC/breadth/effective breadth/implied IR). Risk & Optimization UI now shows the walk-forward allocation table, weight-history chart and decision table, sleeve diagnostics, and TE summary.
  - **OOS route choice**: a Validation optimization run records `validation_optimization_run_id`, mode, target TE and allocation frequency on the project. Frozen projects with that record show a one-time **Run one-time OOS Optimization** button using the walk-forward framework throughout; projects without it can still run fixed-layer one-time OOS in Portfolio & Layers (risk optimization ignored/skipped). Whichever one-time OOS runs first records `oos_framework` (`fixed_layers` | `risk_optimization`), locks the project forever, and blocks the other route; no reset/unfreeze.
  - **Strict OOS data ban**: research notebook/explorer caps at Validation end while building **and while frozen before `oos_evaluated`**; accounting/strategy/portfolio/optimization requests touching OOS are rejected in those states. OOS data visibility lifts only after the recorded one-time OOS test.
  - **Frozen artifact + lifecycle hardening**: linked notebooks/strategies/portfolios are read-only in UI with disabled controls/not-allowed cursor/tooltips; frozen project notebooks cannot be edited/saved/executed and `ml.save_model` is blocked in frozen project contexts; cross-project frozen artifact locks derived in UI; frozen/deployed project workspaces can still be deleted (linked artifacts preserved; API/MCP/UI allow it); live deployment marked under construction in UI and backend live risk/preview/rebalance/confirm reject portfolios linked to non-deployed projects (no IBKR actions on frozen Test2).
  - **Functions & Examples guide**: new `/guides/examples` page/tab + `docs/FUNCTIONS_EXAMPLES.md` covering Research DataAPI, notebook/ML/strategy contracts, optimization operations, best practices for optimized code, and worked examples; linked from `/guides` hero/quick links/docs.
  - **CI root cause fixed**: GitHub Actions had been red since 2026-12-17 solely because `tests/test_accounting_runs_exports.py` imports `pypdf` but it was missing from `backend/pyproject.toml` `[dev]` extras — every failing run showed `ModuleNotFoundError: No module named 'pypdf'` (backend job only; frontend + docker-build jobs passed). Added `pypdf==6.14.2` to dev extras.
  - **Lookahead / data-leak audit fixes**: removed future `bfill` of leading FX/policy-rate gaps in the simulator (no backfilling future FX; leading FX gaps now raise clearly, leading policy gaps use configured default) and benchmark payload (causal returns only); `index_details`/`DataAPI.index_members` now default/clamp `as_of` to the project data cap and never expose today's live watchlist as `current_members` while OOS data is locked; `precompute_members_by_day` carries the latest known membership row forward (no empty snapshots on missing matrix dates); OOS optimization requests are rejected unless mode/target TE/allocation frequency exactly match the recorded Validation optimization. Added regression tests (725 total).

- Current working tree (pending commit approval) — **UX/events/T+1/risk fixes, scalability quick wins, full guides**
  - **Index universe & benchmark dropdowns**: Project creation and Project Home brief now select from live `/universes` (`UniversePicker`) and curated benchmark options (`BenchmarkPicker`, with a fallback option for legacy/custom symbols) instead of free-text inputs.
  - **Margin borrowing events consolidated & explained**: `simulator.py` batches all intraday revolver draws into one `margin_borrow` event per day with amount, draw count, loan balance before → after, annualized rate and reason breakdown (trade settlement, cash-buffer top-up, FX, collateral, margin, fees), plus `margin_repayment` on repayment-only days. UI Events tab adds a Margin Borrowing Summary panel (total borrowed/repaid, peak/ending loan, interest expense) and readable details; events persist in full in `run_store` beyond the inline 500-event response cap; docs/tests updated.
  - **Index-membership rejections investigated & fixed**: repeated `not_index_member` errors (495/year for removed AQN/CAR/BIP) came from keeping departed names in the strategy snapshot/targets while T+1 execution blocked buys every day. Accounting runs now expose only current PIT constituents, skip increases for PIT-departed names at execution, and force-sell residual holdings at the next T+1 close as `index_removal_exit` events; low-level static membership still records `not_index_member`; UI rejection description explains T+1 reconstitution transitions. Live Test portfolio full-year check: rejections 496 → 1 (a single `no_price`), 0 `not_index_member`.
  - **T+1 close execution everywhere**: portfolio/optimize now simulate on the union of all sleeves' full trading-day calendars (monthly-only sleeves previously stepped only on monthly signal days, making T+1 the next month); runner accepts `rebalance_frequency` and only invokes weekly/monthly strategies on decision days (monthly ~21× fewer calls); simulator `_map_execute_targets` is O(R log D). Single-strategy T+1 behavior already existed; all paths now execute signal-day T weights at T+1 close.
  - **Target tracking error fixed**: removed double annualization (service passed annualized covariance into a function that annualized again, producing ~7% total weight / cash); `target_te` now constrains expected ex-ante tracking error versus the common index total-return benchmark using joint sleeve+benchmark Ledoit-Wolf daily covariance through the selected end date T (min-TE feasible solve then return-maximizing solve; falls back to total-volatility budget without a common benchmark). Result reports target, ex-ante forecast TE, basis/benchmark/estimation_end, and realized ex-post TE; UI Summary shows expected vs realized TE. Live Test2 validation run with 10% target: weights 0.7426 / 1.0000 (sum 1.7426) vs previous 0.0033 / 0.0661; ex-ante 10.0%, ex-post 10.37%.
  - **Scale audit & quick wins** (`docs/SCALABILITY_AUDIT.md`): agent audited 46-year/large-universe scaling; implemented low-risk fixes — O(S²) roster-set bug hoisted, vectorized membership matrix build, runner monthly cadence, full trading-day combine, O(1) ledger account-local balances/net assets caches, precomputed simulator split map / currency cache / FX-policy Decimal lookup, `bisect_left` T+1 mapping, `searchsorted` signal-feed slicing, hoisted fixed universe. Remaining P0/P1 architectural items (columnar simulator bars, aggregate daily mark-to-market, compact/streamed run persistence/exports, shared Norgate cache, append-only nav/blotter stores, frontend virtualization) documented with fixes.
  - **Guides for humans & agents + UI page**: added `docs/USER_GUIDE.md` (comprehensive operator manual), `docs/AGENT_GUIDE.md` (AI/MCP client guide), and `/guides` in-app Guide page linked from the sidebar System section.
  - **Verification**: backend **723 tests pass**, ruff clean; frontend `tsc --noEmit`/`npm run lint`/`npm run build` clean; Docker rebuilt via `docker_up.ps1 -Build`; live smoke runs verified T+1/optimization/events/index-removal fixes and `/guides` route; Live preview remains read-only, no orders submitted.

- Previous working tree (pushed `7a4004c`) — **4-boundary date gates + redundancy cleanup + ML model artifact persistence**
  - **ML model artifacts (persisted, read-only OOS/live loads)**: `core/ml_model_store.py` stores named plain-JSON artifacts (`backend/data/ml_models.json`: label column, ordered feature columns, scaler mean/scale, coefficients, intercept, estimator hyperparameters, optional metrics — no pickle/code). Research Lab notebooks can call `ml.save_model(name, model, description=..., metrics=..., overwrite=False)`, `ml.load_model(name_or_id)` and `ml.list_models()`; loaded `CrossSectionalModel` is read-only (`.fit` raises). Strategy Console/OOS/live code gets `STRATEGY_ML_API` with `ml.load_model` / `ml.list_models` only (no `save_model` side effects). Added read/delete API (`GET /api/ml-models`, `GET/DELETE /api/ml-models/{id_or_name}`), MCP read tools (`list_ml_models` / `get_ml_model`, `heimdall://ml-models` resource), docs (`docs/ML_FRAMEWORK.md`, `docs/API.md`, `docs/MCP.md`, `README.md`), ML template note, and tests for Ridge/Logistic roundtrip, read-only enforcement, overwrite/errors, strategy-namespace load, API and MCP reads.
  - **No overlapping dates by construction**: Project creation now asks for four boundaries — Beginning (Train start), Gate 1 (Validation starts), Gate 2 (OOS starts), End of OOS — and derives contiguous Train / Validation / OOS windows with no overlaps or gaps (shown live in the dialog; invalid order is rejected inline). Backend `DateSplits` also enforces contiguity (`validation.start == train.end + 1 day`, `oos.start == validation.end + 1 day`), so API/MCP payloads cannot introduce gaps either. Docs (`README`, `docs/API.md`, `docs/MCP.md`, `docs/PLAN.md`) updated.
  - **Redundancy cleanups**: shared library/notebook frontend types in `lib/libraryTypes.ts` (removed duplicate SavedStrategy/SavedPortfolio declarations across Home/Strategy/Portfolio/Risk/Live/Research); shared default project date constants in `lib/dateSplits.ts`; removed duplicate NDU status/Refresh/Start controls from Settings (the top status bar is the single place); collapsed repeated OOS lock hints in `ProjectStageSelector` to one contextual message; unified user-facing naming on “Portfolio & Layers”; frozen/deployed banner text reflects actual status.
  - **Live Paper verification**: browser walkthrough now also deploys the frozen/OOS-evaluated temp project, confirms Live Paper auto-selects its linked layered portfolio, and clicks Preview to render target weights/rebalance impact read-only (Submit Rebalance stays disabled until the confirmation phrase; no orders submitted, open orders remain empty).
  - **Audit finding (user-run cleanup)**: 6 unused legacy frontend components remain (`AllocationDial.tsx`, `BacktestResultPanel.tsx`, `Collapsible.tsx`, `FrontierChart.tsx`, `StrategyPicker.tsx`, `WeightingScriptPicker.tsx` — ~1,190 lines, no imports); they are left untouched for the user to remove via `git rm` (see session report).
  - **Verification**: backend **719 tests pass** (`pytest -q`), ruff clean; frontend `tsc --noEmit`, `npm run lint`, `npm run build` clean; Docker rebuilt via `docker_up.ps1 -Build`; full headless-Chrome walkthrough passed all 9 steps incl. 4-boundary dates, pre-freeze OOS lock, freeze/OOS/deploy, read-only live preview, deletion; existing `Test1` / `Test portfolio` preserved, open orders empty.

- Previous working tree (pushed `2e7bf4a`) — **Project lifecycle (immutable dates, freeze/OOS/deploy), alpha/beta funds, ML framework/examples, MCP project tools, starter script**
  - **Project lifecycle & governance**: `core/project_store.py` + `api/projects.py` + Project Home lifecycle panel implement `building → frozen → deployed`. Dates are set at creation and permanently immutable (`ProjectDateLockedError` → 409 on any `start`/`end`/`splits` update); OOS reset/setting removed. Freeze requires ≥1 linked `alpha` strategy, exactly 1 linked `beta` strategy, and a linked layered portfolio with alpha+beta sleeves; frozen/deployed projects reject all brief changes and lock linked notebooks/strategies/portfolios (409). Freezing unlocks the one-time OOS test; OOS runs only on the saved layered portfolio via `/accounting/portfolio/*` (strategy/risk OOS blocked); a successful OOS record unlocks deploy to IBKR paper. Deployed is immutable/deploy-only. Projects can be deleted with confirmation at any lifecycle status (`DELETE /api/projects/{id}`) while preserving linked artifacts.
  - **Pre-freeze OOS data hiding**: while building, data access is capped at Validation end across accounting runs (dates touching/ending on/after `oos.start` rejected), notebook execution, and research explorer endpoints; the ML template's first cell loads only through `VAL_END` with a separate guarded OOS cell that succeeds only after freeze. Strategy/Risk/Research get no OOS path before freeze.
  - **Alpha/beta funds**: strategies carry `layer_type` (`alpha` | `beta`); Strategy Console has an Alpha/Beta selector, Portfolio & Layers preserves sleeve layer types through add/load/save/add-project-strategies, and the library seeds a Beta Core example (`EXAMPLES_VERSION=3`, `backend/data/strategies.json` regenerated with 15 examples).
  - **UI workflow**: `ProjectProvider`, sidebar project selector + numbered workflow nav (Research → Strategy → Portfolio & Layers → Risk & Optimization → Live Paper), Project Home lifecycle checklist/freeze/deploy/delete, read-only locked brief, stage selector with OOS locked until freeze (and reserved for Portfolio & Layers). Research notebooks, strategies and portfolios link automatically when saved; project links/defaults auto-load into Research, Strategy, Portfolio, Risk and Live pages; frozen/deployed pages render read-only with locked run buttons.
  - **MCP updated**: read tools add `list_projects`/`get_project` + `heimdall://projects` resource; `run_accounting_backtest` accepts `project_id`/`split_stage` with the same OOS lock; opt-in write tools add `create_project`/`update_project`/`freeze_project`/`deploy_project`/`delete_project` and `layer_type` on `save_strategy`/`update_strategy`; all audited and documented in `docs/MCP.md`.
  - **Risk & Optimization**: UI simplified to a single target-tracking-error objective (removed risk-aversion mode/score from UI; accounting API/service defaults now `target_te`, legacy `risk_aversion` accepted for compatibility); optimization locked once project is frozen/deployed.
  - **AI/ML framework**: `research/ml_framework.py` (`ml` injected into notebooks + strategy sandbox): leak-free cross-sectional feature panel, standardized Ridge + Logistic models, `CrossSectionalModel` fit/evaluate/weights with split-boundary label-date guard, and `weights_from_scores` long-only/long-short construction. Seeded 3 ML example strategies into the normal library (versioned, non-destructive sync on startup) and added a Research Lab “ML template” notebook. Docs: `docs/ML_FRAMEWORK.md`.
  - **Starter script**: rewrote `scripts/setup/docker_up.ps1` — starts/waits for Docker Desktop (bounded), ensures NDU supervisor idempotently, runs `docker compose up -d` without rebuilding unless `-Build`, polls backend/frontend/noVNC/NDU/IBKR status, and prints a concise health summary. README startup section updated; verified script completes in ~3.3s against the running stack.
  - **Settings**: leverage warning now also flags `max_gross_leverage > 1` when the revolver facility is disabled (accounting engine requires both margin + revolver to fund borrow).
  - **Docs**: updated `README.md`, `docs/API.md`, `docs/MCP.md`, `docs/ML_FRAMEWORK.md`, `docs/PLAN.md`, `docs/ACCOUNTING.md` for lifecycle, alpha/beta, MCP and build-safe ML workflow.
  - **Verification**: backend **716 tests pass** (`pytest -q`), ruff clean; frontend `tsc --noEmit`, `npm run lint`, `npm run build` clean; Docker backend/frontend rebuilt and restarted via `docker_up.ps1 -Build`; smoke-test UI/API/MCP/NDU/IBKR paper.

- Previous working tree (pushed `f78baa7`) — **Dark-mode canvas colour fix, complete P&L/balance-sheet reconciliation mini-report, rejection insights, split hardening**
  - Fixed the `resolveCssColor()` var() paren-depth bug in `chartTheme.ts` that returned raw `var(--series-1)` to lightweight-charts; verified in headless Chrome that canvas line pixels now resolve to the theme blue (`rgb(57,135,229)`) instead of black.
  - Added `accounting/attribution.py` (`build_pnl_attribution_from_ledger` / `_from_serialized`) and exposed `pnl_attribution` in the accounting API/latest-run enrichment/MCP. It lists all income, realized/unrealized/FX/futures MTM, expense/commission/financing/MER/borrow/short-dividend components, income/expense subtotals, net P&L total; **total assets** (cash operating/parked, restricted collateral, long securities, futures margin, other); liabilities (margin loan, short borrow payable, short securities obligation); **NAV / net assets = total assets - liabilities**; equity reconciliation (contributed capital + retained earnings = total equity/NAV) and a balance-sheet check (assets - liabilities - equity). This makes clear NAV is net assets/equity and liabilities are already deducted, not a loss of contributed capital.
  - Replaced the UI “Costs & P&L Attribution” raw-key table and PDF “Cost and P&L breakdown” with complete mini-report tables (Board page 7, IC pack page 3) plus reconciliation commentary; UI includes a client fallback for older stored runs. Summary-tab raw “Trial Balance (final)” panel was removed as redundant (ledger still available in the Ledger tab and Trial Balance Excel sheet).
  - Reworked rejections: simulator summary now records full `rejected_by_reason`; PDF shows friendly reason labels, counts, share and sample rejected-order details instead of raw keys like `not_index_member: 1`; UI has a full-width “Rejections & Execution Exceptions” panel with reason descriptions, share, representative samples, and ADV-capped/residual/min-ADV counters.
  - Hardened split handling: simulator accepts `split_ratio` as a fallback factor, normalizes invalid factors, scales pending residual-order quantities on the ex-date (not just held positions), and tests cover 2-for-1 split/residual orders/short quantities + `split_ratio` alias.
  - Verification: backend 704 tests pass; ruff clean; frontend tsc/lint/build clean; Docker backend/frontend rebuilt, latest run PDF exports HTTP 200 for all three templates; ledger identity/reconciliation green.

- Current working tree (pending commit approval) — **Warmup start resolution + capacity diagnostics + dark-mode chart colours**
  - Added `core/warmup.py`; accounting single-strategy and portfolio/optimize paths (plus `run_strategy_code`)
    fetch warmup history before the requested start and, when the source lacks pre-start coverage, move the
    effective start forward to `data_coverage_start + WARMUP_DAYS`. Runs report `diagnostics.warmup`
    (`requested_start`, `effective_start`, `data_coverage_start`, `warmup_days`, `start_adjusted`), and the
    run name/series/report period use effective dates instead of carrying a flat no-trade prefix.
  - Added `diagnostics.execution_capacity` (average/max gross exposure, cash, capped orders, expired
    residuals, min-ADV rejections, `capacity_limited`) and a UI/PDF committee-attention note explaining
    liquidity-constrained results.
  - Inspected Low Volatility on S&P TSX SmallCap: no data/warmup bug in the run itself — at $10m AUM the
    bottom-10 low-volatility small caps are illiquid under the 3% ADV cap + 5-day residual expiry, so average
    gross exposure was ~36% (cash ~64%), 232 capping events / 44 residuals expired / 30 below-min-ADV
    rejections; NAV ended -4.1% vs the +51% small-cap benchmark. The new capacity diagnostic surfaces this
    directly; increase residual carry, reduce AUM/add a liquidity screen, or adjust ADV settings for a
    capacity-constrained effective run.
  - Dark-mode chart fix (frontend subagent): added `components/chartTheme.ts` to resolve CSS `var(--...)`
    colours to concrete values for lightweight-charts canvas/SVG, read active theme tokens dynamically and
    update on theme/print changes; fixed hard-coded dark palette/white line colours across MultiSeriesChart,
    PerformanceChart, FrontierChart and BacktestResultPanel.
  - Verification: backend 702 tests pass; ruff clean; frontend tsc/lint/build clean.

- Current working tree (pending commit approval) — **PDF report generator overhaul**
  - Replaced the monolithic `reporting.py` PDF function with a modular ReportLab engine under
    `backend/app/accounting/pdf_report/` (`data`, `theme`, `components`, `charts`, `helpers`,
    `content`, `pages_board`, `pages_ic`, `pages_factsheet`, `render`).
  - Chosen visual direction: clean airy white-space with subtle washes and restrained cards
    (navy `#0B2A4A` / cool blue `#1C5D8C` / orange `#EF7F36`, serif display + sans body), combined
    with dense native tables, monthly heatmaps, KPI strips and exposure modules (Option 2 clean +
    Option 4 data density).
  - Templates: `board_review` full 10-page Board/IC review (default), `ic_pack` 4-page IC pack,
    `fact_sheet` 1-page dense Investor/LP fact sheet; selectable via
    `GET /api/accounting/runs/{run_id}/export?format=pdf&template=...`, MCP
    `export_accounting_fact_sheet(format="pdf", template=...)` and the result-panel links.
  - Page 1 is always the Executive Summary dashboard; pages 2–10 each own a focused topic with an
    explicit goal lede (Performance Review, Returns & Calendar Analysis, Risk & Exposure,
    Portfolio Composition & Holdings, Cash/Collateral & Financing Operations, Trading Activity/Costs
    & Operations, Methodology & Accounting Assumptions, Key Risks/Governance & Implementation,
    Important Information).
  - Design catalogue/mockups retained in `docs/PDF_DESIGN_CATALOGUE.md`, `docs/PDF_REDESIGN_PLAN.md`
    and `docs/pdf_design/`; tests cover page counts and required section headings for all templates.
  - Backend suite 697 tests passing; ruff clean; frontend tsc/lint/build clean.

- Current working tree (pending commit approval) — **Accounting subaccounts, independent cash floor/leverage, performance**
  - Per-short collateral moved into ledger subaccounts `asset:short_collateral:<SYMBOL>` (daily mark-to-market, auto-funding, cover release, FX translation).
  - Per-contract futures margin subaccounts `asset:futures_margin:<SYMBOL>` with explicit old→new `futures_margin_transfer` on roll; excess margin above maintenance is drawn for negative variation margin (`futures_margin_vm_draw`) before cash/parked/revolver; maintenance breach restores initial margin; margin earns no interest.
  - Default `min_cash_pct = 2%` independent free-cash floor (Settings/service/API/live; existing saved settings missing the key inherit 2%); `allow_revolver` wired with `allow_margin`; leverage >1x within `max_gross_leverage` can borrow extra to keep the floor; shared `scale_target_weights` used by accounting and live rebalance sizing.
  - Sequential auto-repay respects floor; cash sweep runs even at zero policy rate; cash history/API/UI/PDF updated to ledger-backed cash definitions and per-subaccount holdings detail.
  - Performance: `_prepare_bars` lightweight rows (no per-row pandas Series), O(1) precomputed ADV lookup, direct xlsxwriter Excel export. Live host benchmark S&P/TSX Composite Equal Weight 3m: ~4.56s total / 1.68s engine (previously ~9.6s total / ~4.5-5.1s engine; data fetch still ~2.9s).
  - Docker backend/frontend rebuilt and smoke-tested: S&P/TSX 60 long/short low-vol run (2.71s, 20 positions, 10 short-collateral subaccounts), PDF export HTTP 200 / 224KB, holdings cash fields/subaccounts correct; health/NDU/paper account/reconciliation green.
  - Remaining known limitation: short-borrow payable accrues without a separate periodic paydown/settlement leg; cross-currency sweep is per-currency; no forced-liquidation engine; legacy Reg T research pages still use the old engine.

- Current session (pending commit) — **Strategy ex-post + benchmark + agents' work**
  - Strategy Console ex-post metrics expanded in API/UI/PDF: Omega, VaR/CVaR, skewness/kurtosis,
    drawdown duration, ulcer index, positive-day rate, best/worst day; benchmark table expanded;
    Strategy Console defaults to PIT index universe and labels fixed symbols as advanced/custom;
    Cash Parking example now uses the index universe instead of a single ticker.
  - MCP accounting tools (agent): `run_accounting_backtest`, `get_latest_accounting_run`,
    `get_accounting_holdings`, `get_accounting_ledger`, `get_accounting_events`,
    `export_accounting_fact_sheet` + docs `docs/MCP.md`.
  - Live reliability (agent): backend EOD NAV snapshot scheduler + `GET /api/live/reconciliation`
    read-only broker-vs-blotter reconciliation with checks/limitations + tests.
  - Follow-up: reconciliation extended with actual IBKR executions/commission variance
    (`broker_executions`, `commission_summary`, execution checks) and surfaced in the Live UI;
    Settings warns when leverage > 1x with margin disabled. Tests: 686 passing.
  - PDF report redesigned as a formal 9-page institutional strategy review / board report:
    cover executive summary, performance & risk, calendar/monthly returns, composition &
    exposure, cash/collateral operations, costs & attribution, methodology/risks/governance
    and Important Information/disclosures. Tests updated.

---

## 3. Work queue — what needs to be done now

### P0 — Close the live-to-ledger loop
- [x] **Broker-vs-blotter reconciliation**: `GET /api/live/reconciliation` + Live UI panel;
      compares broker positions/open orders and session executions/commissions against blotter
      (checks + commission variance). **Remaining limitation:** historical/Flex execution data &
      multi-day commission history still need IBKR activity/Flex import if required.
- [ ] **Verify live submission path end-to-end on paper** with a tiny book (equity first; then
      check futures/FX MKT orders if desired), including margin gate, blotter persistence, and
      pending-action confirm flow.
- [x] **Backend-side EOD NAV snapshot job**: daemon thread captures one `final` weekday snapshot
      at 21:05 UTC (configurable), independent of UI polling; deduped per UTC day.

### P1 — Product consistency / UX follow-ups
- [x] **Project-centric workflow UI**: project selector + 5-step workflow nav, Project Home with
      brief/linked artifacts/next-step CTA; notebooks/strategies/portfolios auto-link to active project
      and project defaults auto-load across Research / Strategy / Portfolio / Risk / Live.
- [x] **Project lifecycle: immutable dates, freeze/OOS/deploy, alpha/beta funds**: dates locked
      at creation; OOS data hidden everywhere while building (Validation-end cap); freeze requires
      alpha fund(s), exactly one beta fund and a layered portfolio, then locks the project and
      linked artifacts; one-time OOS runs only on the saved layered portfolio in Portfolio & Layers;
      deploy to IBKR paper after OOS; project deletion with confirmation; stage selector locks OOS
      elsewhere; frozen notebooks still execute guarded cells. Tests cover date lock, freeze
      requirements, artifact locks, pre-freeze OOS blocking, portfolio-only frozen OOS, deploy and
      delete.
- [x] **AI/ML research framework + examples library**: `ml` helper in notebooks + strategy sandbox,
      leak-free cross-sectional panel + Ridge/Logistic models, 3 seeded ML example strategies and
      Research Lab ML template notebook (`docs/ML_FRAMEWORK.md`).
- [x] **Robust Windows starter script**: `docker_up.ps1` starts/waits for Docker Desktop, ensures
      NDU supervisor, skips rebuild unless `-Build`, bounded health polling + concise status output.
- [ ] **UX/defaults audit (#19 in `FUTURE_IDEAS.md`)**
  - decide `whole_shares` default rationale (now the accounting engine is always whole-share)
  - clarify whether “full universe / any stock” is a new mode or just `symbols` mode docs
  - add clear warning/coupling for `max_gross_leverage > 1.0` with `allow_revolver=false` under
    Reg T (currently easy to select a self-liquidating combo) — warning added; docs/coupling follow-up remains
  - simplify redundant controls across Strategy Console / Portfolio / Risk / Settings
- [x] **MCP / assistant tools updated**: project read tools (`list_projects`/`get_project`,
      `heimdall://projects` resource), project lifecycle write tools under the opt-in write flag
      (`create/update/freeze/deploy/delete_project`), strategy `layer_type` alpha/beta, and
      `run_accounting_backtest` project/split-stage OOS enforcement — with tests and `docs/MCP.md`
      updates. Remaining polish: clearly mark legacy-engine-only research tools in docs/UI and
      consider adding a strategy-run convenience tool for index universes.
- [ ] **Better Norgate data coverage status** in UI for trial/real entitlement mismatches
      (e.g. held US names without vendor coverage currently fall back to broker marks).
- [ ] Decide whether to offer an **equal-weight PIT index composition approximation** in UI
      (clearly labelled as proxy, since Norgate has no historical weights).

### P1 — Accounting/cash realism follow-ups (current increment)
- [x] Per-short collateral ledger subaccounts, per-contract futures margin subaccounts, explicit roll margin transfer, excess-margin VM draw, no interest on margin.
- [x] Independent 2% free-cash floor with leverage allowed to `max_gross_leverage`; revolver/margin borrowing gated by `allow_margin` + `allow_revolver`; auto-repay respects floor.
- [x] Apply default 2% across Settings (including legacy saved settings missing the field), accounting service/API, live targets and MCP/accounting paths; shared accounting/live target scaling helper.
- [x] API/UI/PDF cash definitions and per-subaccount holdings detail.
- [x] Performance pass: lightweight bar rows, O(1) ADV lookup, direct xlsxwriter Excel export; verified on live S&P/TSX Composite data.
- [ ] Optional next: short-borrow payable settlement/paydown, cross-currency treasury sweep, same-day sell-before-buy sequencing, maintenance-margin/forced-cover engine for equities.

### P2 — Robustness & realism backlog
- [ ] **Hard process isolation for strategy code** (current mechanism bounds slow code between
      days but cannot forcibly kill a single hung `on_rebalance` call).
- [ ] **Rate limiting** on compute-heavy endpoints (deferred while localhost-only; revisit if
      exposed beyond loopback).
- [ ] **More corporate actions**: mergers, spin-offs, symbol changes/renames beyond current
      splits/dividends/delisting/index-removal handling.
- [ ] **Margin model follow-ups**: Reg T maintenance-call liquidation simulation; CIRO (Canadian)
      margin rules if needed (explicitly deferred by user earlier); document house-margin caveats.
- [ ] **Live futures/FX operational polish**: contract rollover in live account, FX position
      reconciliation, and deeper paper-order verification.
- [ ] **Performance/polish**: further reduce PDF/image generation latency if reports feel slow
      on large ledgers; optionally add benchmark monthly active-return table / attribution.

### Known limitations / non-goals to keep honest
- Backtests are **simulated/hypothetical**; fact sheet carries explicit disclaimer.
- No market-data cache/database is stored by the app; Norgate data is fetched per run in memory.
- Norgate does not provide daily index constituent weights.
- Live trading is paper-only (`PAPER_PORTS` guard); never route real capital.

---

## 4. Definition of done for the next session

- [x] Stack restarted/rebuilt and health checks green (backend, frontend, NDU, paper Gateway).
- [x] Chosen accounting/cash/performance P1 items implemented with tests.
- [x] Backend suite passing (696) + ruff clean; frontend tsc/eslint/build clean.
- [x] Docker smoke tests re-verified (accounting short/collateral run, holdings cash fields, PDF export, live account/reconciliation).
- [x] `docs/PLAN.md` status snapshot + work queue updated; `README`/`docs/ACCOUNTING.md`/`docs/API.md` updated.
- [ ] Commit/push to `dev` only after explicit user approval per `AGENTS.md`.
