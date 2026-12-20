# API Reference

Base URL: `http://localhost:8000/api` (override on the frontend via `NEXT_PUBLIC_API_URL`).
All endpoints are FastAPI routes — interactive docs are also available at
`http://localhost:8000/docs` (Swagger UI) whenever the backend is running. For the
production-style API guide with request/response examples, job flows, error semantics and an
end-to-end project workflow, open the in-app **API & Examples** page at `/guides/api`.

Every `on_rebalance` strategy function below has the same shape:

```python
def on_rebalance(snapshot):
    # snapshot.as_of: date
    # snapshot.bars: dict[str, pandas.DataFrame]  (OHLCV up to and including as_of, per symbol)
    return {"AAPL": 0.5, "MSFT": 0.5}  # target weights
```

A universe is always **exactly one** of `symbols` (a fixed list) or `universe_index` (a
Norgate watchlist/index name, e.g. `"Dow Jones Industrial Average"` — the engine restricts
each day's snapshot to that day's actual point-in-time constituents). Every endpoint below
that takes a universe validates this and returns a 422 if both or neither are set.

---

## `GET /health`

Health check. **Response**: `{"status": "ok"}`

---

## `GET /settings` / `PUT /settings`

Engine-wide configuration, persisted to `backend/data/settings.json`. Also the source of the
defaults used by the ledger-backed `/api/accounting/*` endpoints and live helpers.

**Schema (`EngineSettings`)**
```json
{
  "rebalance_frequency": "daily",
  "max_gross_leverage": 1.0,
  "risk_free_rate": 0.0,
  "aum": 10000000.0,
  "commission_bps": 1.0,
  "slippage_bps": 5.0,
  "mer_annual": 0.01,
  "financing_spread": 0.01,
  "collateral_haircut": 1.02
}
```

`GET` returns the current settings (defaults above if never saved). `PUT` accepts the same
shape and persists it. Universe and benchmark are per-request fields on the endpoints below
(`universe_index`/`symbols`, `benchmark_symbol`), not global settings — there's no fund-wide
default for either.

`rebalance_frequency` (`"daily"` | `"weekly"` | `"monthly"`) drives how often the strategy
runner asks a strategy for new weights — on off days the prior rebalance's weights carry forward
unchanged (zero turnover that day). `risk_free_rate` is a flat-rate
**fallback** for both Sharpe/Sortino and the cost model's financing charge: once
`scripts/sync_risk_free_rates.py` has been run, both use the actual historical Norgate
`%3MTCM` short rate for each date instead — see `GET /settings/risk-free-rate-status` below and
[ARCHITECTURE.md](ARCHITECTURE.md#cost--financing-model).

---

## `GET /settings/risk-free-rate-status`

Whether the historical Norgate `%3MTCM` risk-free-rate series (`scripts/sync_risk_free_rates.py`)
has been synced, and its date coverage — drives the indicator shown next to the Risk-free rate
field in the Settings page.

**Response**
```json
{
  "synced": true,
  "start_date": "2024-07-25",
  "end_date": "2026-07-25",
  "latest_rate_pct": 3.63
}
```
`synced: false` (with the other fields `null`) means the sync hasn't been run yet — every
Sharpe/Sortino calculation and financing charge is using the flat `risk_free_rate` Settings
value instead.

---

## `GET /strategy-library` / `POST /strategy-library` / `PUT /strategy-library/{id}` / `DELETE /strategy-library/{id}`

CRUD for the strategy library — named, reusable strategies picked as sleeves in Portfolio
Builder and Risk & Optimization.

**Schema (`SavedStrategy`)**
```json
{
  "id": "1978c8de64f54ef59bba6831087679b4",
  "name": "Dow EW",
  "code": "def on_rebalance(snapshot):\n    ...",
  "symbols": null,
  "universe_index": "Dow Jones Industrial Average",
  "layer_type": "alpha"
}
```

`layer_type` is `"alpha"` (active fund sleeve, default) or `"beta"` (the single market/passive
core fund a project may have). `GET` returns the full list. `POST` creates one (`id` is
server-assigned, ignored if sent). `PUT /{id}` replaces one; 404 if the id doesn't exist.
`DELETE /{id}` removes one; 404 if missing, otherwise `{"ok": true}`. A strategy linked to a
frozen/deployed project rejects PUT/DELETE with 409 (the project and its artifacts are
immutable).

---

## `GET /ml-models` / `GET /ml-models/{id_or_name}` / `DELETE /ml-models/{id_or_name}`

Read/delete API for saved ML model artifacts (`backend/data/ml_models.json`; plain-JSON feature
spec, scaler statistics, coefficients and hyperparameters — no pickles or executable code).
Artifacts are created by `ml.save_model(name, model, ...)` in Research Lab notebooks and loaded
read-only by `ml.load_model(name_or_id)` in notebooks / Strategy Console / OOS / live code.

- `GET /ml-models` — summaries: `{id, name, description, model_type, label_column,
  feature_columns, n_features, metrics, created_at, updated_at}`.
- `GET /ml-models/{id_or_name}` — full record including the `artifact` state.
- `DELETE /ml-models/{id_or_name}` — remove one artifact; 404 if missing, otherwise
  `{"ok": true}`.

---

## `GET /projects` / `POST /projects` / `GET /projects/{id}` / `PUT /projects/{id}` / `DELETE /projects/{id}`

CRUD for the project workspace — the durable thread linking one research notebook through
strategies and portfolios into risk and paper trading. Persisted to `backend/data/projects.json`
(app-owned metadata only; no market data).

**Schema (`SavedProject`)**
```json
{
  "id": "a1b2c3...",
  "name": "TSX Momentum Study",
  "description": "Research momentum effects in the S&P/TSX 60.",
  "current_step": "research",
  "start": "2025-06-02",
  "end": "2026-12-15",
  "splits": {
    "train": {"start": "2025-06-02", "end": "2026-03-04"},
    "validation": {"start": "2026-03-05", "end": "2026-07-21"},
    "oos": {"start": "2026-07-22", "end": "2026-12-15"}
  },
  "universe_index": "S&P TSX 60",
  "benchmark_symbol": "$SPTSX60TR.ca",
  "notebook_ids": ["nb-1"],
  "strategy_ids": ["st-1"],
  "portfolio_ids": ["pf-1"],
  "notes": "",
  "status": "building",
  "frozen_at": null,
  "deployed_at": null,
  "deployment": {},
  "oos_evaluated": false,
  "oos_evaluated_at": null,
  "oos_evaluation_run_id": null,
  "oos_evaluation_kind": null,
  "oos_evaluation_name": null,
  "oos_evaluation_summary": {},
  "oos_framework": null,
  "validation_optimization_run_id": null,
  "validation_optimization_at": null,
  "validation_optimization_name": null,
  "validation_optimization_summary": {},
  "validation_optimization_mode": null,
  "validation_optimization_target_tracking_error": null,
  "validation_optimization_allocation_rebalance_frequency": null,
  "created_at": "2026-12-19T...",
  "updated_at": "2026-12-19T..."
}
```
`current_step` is one of `research`, `strategy`, `portfolio`, `risk`, `live`. `status` is the
lifecycle **`building` → `frozen` → `deployed`**.

**Immutable dates.** `splits` is the contiguous Train/Validation/OOS framework: the UI asks for
four boundaries — beginning (Train start), Gate 1 (Validation start), Gate 2 (OOS start) and End
of OOS — and derives Train (`beginning` → day before Gate 1), Validation (`Gate 1` → day before
Gate 2) and OOS (`Gate 2` → `end`). Windows must be adjacent with no overlaps or gaps
(`validation.start` is the day after `train.end`; `oos.start` is the day after
`validation.end`); creation auto-splits the sample 60/20/20 if omitted, and `start`/`end` mirror
`train.start`/`oos.end`. Dates are set at creation and **can never be changed afterwards**: any
`PUT /{id}` containing `start`, `end` or `splits` returns 409 (`ProjectDateLockedError`). There
is no OOS reset endpoint/function.

**Building → frozen → deployed.**
- `building` — editable brief/links; the project, linked strategies/portfolios and dates can be
  edited. OOS data is **hidden and inaccessible everywhere**: accounting run requests touching
  or ending on/after `splits.oos.start` are rejected, research notebook execution is capped at
  Validation end, and the research explorer rejects requests extending past Validation end.
  The project workspace can be deleted in any lifecycle status.
- `POST /projects/{id}/freeze` — validates the project is fully layered (≥ 1 linked `alpha`
  strategy, **exactly 1** linked `beta` strategy, and a linked portfolio with both alpha and beta
  sleeves), then sets `status="frozen"` and `frozen_at`. Frozen projects are **immutable /
  locked forever**: any `PUT /projects/{id}`, or edit/delete of a linked notebook, strategy or
  portfolio, returns 409 (`ProjectLockedError`); deleting the project workspace record remains
  allowed and preserves linked artifacts.
  Freezing unlocks the one-time OOS **choice** (not general OOS data visibility): research
  notebook/explorer data caps remain at Validation end until the one-time OOS test is recorded.
- `POST /projects/{id}/deploy` — requires `status="frozen"` and `oos_evaluated=true`; sets
  `status="deployed"`, `deployed_at` and `deployment` (IBKR paper mode, linked portfolio id).
  Deployed projects remain immutable/deploy-only. Attempting to freeze/deploy an already
  frozen/deployed project (or deploy before OOS) returns 400. Live deployment is currently under
  construction: the Project Home UI does not offer deploy and `/api/live/portfolios/{id}/risk`,
  `/preview`, `/rebalance` (and `/api/agent/confirm` for that portfolio) reject any portfolio
  linked to a project whose status is not `deployed` ("Live deployment is under construction…").
- `DELETE /projects/{id}` — permanently deletes a project workspace at **any lifecycle status**
  (`building`, `frozen`, `deployed`); linked notebooks, strategies and portfolios are not deleted
  (and stop being frozen-locked if no other frozen project references them); 404 if missing,
  otherwise `{"ok": true}`.

**One-time OOS evaluation**: the accounting run endpoints accept optional `project_id` and
`split_stage` (`"train" | "validation" | "oos"`). When supplied, request dates must exactly
match the project's split window. While building and while frozen before OOS evaluation, windows
touching OOS are rejected. After freeze, either of two one-time OOS routes may run on the
**saved linked layered portfolio** (sleeve signature must match a linked alpha+beta portfolio):
- `/accounting/portfolio/*` with `split_stage="oos"` — fixed layer weights; risk optimization is
  ignored/skipped for this route (no validation optimization required).
- `/accounting/optimize` or `/accounting/optimize/start` with `split_stage="oos"` — walk-forward
  dynamic risk-optimization OOS; requires `project.validation_optimization_run_id` to have been
  recorded by a completed **Validation** optimize run while building, and the request's
  `optimize_mode`, `target_tracking_error` and `allocation_rebalance_frequency` must exactly match
  the recorded Validation settings. If absent/mismatched, the request is rejected with a message
  to run Validation optimization first, use fixed-layer OOS, or use the recorded settings.
Single-strategy OOS (`/accounting/backtest/*`) remains rejected. A successful OOS run records
`oos_evaluated=true`, `oos_evaluated_at`, run id/kind/name, `oos_framework` (`"fixed_layers"` or
`"risk_optimization"`) and a metrics summary; repeat OOS runs through either route and all other
runs after freeze are rejected. There is no reset/unfreeze or deployment from the UI.

---

## Error shape

Accounting endpoints return `ok: false` with a populated `error` string for run failures (bad
strategy code, missing data, invalid sleeve list, etc.) so the UI can render the message inline.
Project lifecycle / lock violations return HTTP 403/409; malformed request bodies return 422;
background jobs expose errors through `GET /api/accounting/jobs/{job_id}`.

## Accounting engine (new)

Ledger-backed realistic backtests and book reports. See [ACCOUNTING.md](ACCOUNTING.md) for the
accounting model, Norgate live-fetch behaviour and limitations.

- `GET /api/accounting/capabilities` — probe the local Norgate Data Updater for databases,
  watchlists and futures markets/sessions available to the current subscription/trial.
- `POST /api/accounting/backtest/run` — run strategy code (`on_rebalance`) over live,
  in-memory Norgate data through the multi-currency double-entry ledger simulator.
  Request fields: `code`, exactly one of `symbols`/`universe_index`, `start`, `end`,
  `base_currency`, `initial_capital`, `lookback_days`, `rebalance_frequency`,
  `execution` (`max_participation_rate`, `adv_window`, `auction_spread_bps`, `slippage_bps`,
  `impact_bps`, `commission_per_share`, `min_commission`, `commission_bps`,
  `futures_commission_per_contract`, `min_price`, `min_adv_dollars`, `carry_residual`,
  `max_residual_calendar_days`), `cash_parking_spread`, `margin_spread`, `fx_spread_bps`,
  `allow_margin`, `mer_annual`, `default_policy_rate`, `policy_rate_symbols` (currency ->
  Norgate rate symbol, quoted in percent), `fx_symbols` (currency -> Norgate FX symbol in
  base-per-local convention), `max_workers`. Response: `nav`, `returns`, `fills`, `rejected`
  (with reasons like `not_index_member`, `below_min_price`, `below_min_adv_dollars`), `events`,
  `exposure`, `cash_by_currency`, `trial_balance`, `accounting_identity`, `cost_totals`,
  `summary`, `diagnostics` (wall/CPU/peak RSS + slowest stages).
- `GET /api/accounting/books` — list persisted ledger books (`backend/data/accounting.sqlite`).
- `GET /api/accounting/books/{book_id}/trial-balance` — trial balance and accounting identity
  for a persisted book.

## NDU control

- `GET /api/data-status/ndu` — `{ndu_connected, launch_mode, auto_start_enabled, supervisor_configured}`.
- `POST /api/data-status/ndu/start` — if NDU is not reachable, launch it (direct exe on
  Windows/WSL or via the Windows-host supervisor in Docker) and poll until its status endpoint
  answers. Returns `{ok, already_running, launched, connected, mode, message, elapsed_seconds}`.
  The frontend header shows a **Start NDU** button next to the NDU status dot when disconnected.

## Research Lab

- `GET /api/research/search?q=&limit=25` — search live Norgate symbol catalog (equities,
  delisted, futures, FX, economic) plus index/watchlists. Returns `{securities, indices}`.
- `GET /api/research/indices` — list available index/watchlist names.
- `GET /api/research/indices/{index_name}?as_of=&start=&end=&include_changes=true` — current
  constituents (with names), point-in-time `as_of` constituents, and additions/removals between
  `start` and `end` computed from Norgate `Current & Past` membership flags.
- `GET /api/research/symbols/{symbol}?start=&end=&limit=` — instrument metadata, summary stats,
  chart series, recent bars, dividends and split events from live Norgate data.
- `POST /api/research/execute` — run one notebook cell `{code, session_id?, project_id?}` with
  restricted builtins, `pd`/`np`, live `data` helpers (`bars`, `search`, `instrument`,
  `indices`, `index_members`, `index_details`), `plot()` and the `ml` research framework. Same
  `session_id` keeps Python variables between cells (in-memory kernel, 64-session bounded
  cache); response includes stdout, error, and a rich `result_type` (`chart`, `table`, `json`,
  `text`, `value`, `none`). When `project_id` is a **building** project or a **frozen** project
  before its one-time OOS test is recorded (`oos_evaluated=false`), data access is capped at
  Validation end — any code loading data at/after `oos.start` raises a permission error, so OOS
  data is never observable before the one-time OOS run. Notebooks linked to frozen/deployed
  projects are read-only (edits/deletes return 409) and the UI disables editing/execution with a
  not-allowed cursor; notebook execution in a frozen project context uses the read-only ML API
  (no `ml.save_model`/overwrite, only `load_model`/`list_models`).
- `POST /api/research/notebooks/{id}/kernel/reset` — clear a notebook session's variables.
- `GET/POST /api/research/notebooks`, `GET/DELETE /api/research/notebooks/{id}` — saved notebooks
  in `backend/data/notebooks.json` (our own notes/code, not market data).

## Simplified accounting endpoints (single Settings defaults)

Execution, cash, leverage, currency and delisting defaults now come from `GET/PUT /api/settings`
(`EngineSettings`). Pages send only code/universe/dates.

- `POST /api/accounting/backtest/run` — `{code, symbols|universe_index, start, end, lookback_days?, rebalance_frequency?}` -> ledger-backed whole-share backtest result. Warmup history is fetched before `start`; if the data source lacks it, the effective start shifts forward to `data_coverage_start + WARMUP_DAYS` and `diagnostics.warmup` reports `{requested_start, effective_start, data_coverage_start, warmup_days, start_adjusted}` (portfolio/optimize runs also include per-sleeve detail). `diagnostics.execution_capacity` reports average/max gross exposure, cash, capped orders, expired residuals and min-ADV rejections, with `capacity_limited=true` when a trading strategy was materially under-invested by liquidity/capacity constraints.
- `POST /api/accounting/portfolio/run` — `{sleeves:[{name,code,symbols|universe_index,weight,layer_type?}], start, end}` -> blend sleeve target weights and run one ledger simulation. Sleeves carry `layer_type` (`alpha` | `beta`); frozen-project OOS runs must match the saved linked layered portfolio (alpha + beta sleeves).
- `POST /api/accounting/optimize` — same as portfolio plus `optimize_mode` (`target_te` by default; `risk_aversion` also accepted), `target_tracking_error`, optional per-sleeve `bounds`, and `allocation_rebalance_frequency` (`daily`/`weekly`/`monthly`, default `monthly`). Sleeve returns come from the ledger engine on the full trading-day calendar (signal day T → T+1 close execution). Allocations are **walk-forward dynamic, not one static weight set**: on each allocation decision date T the optimizer re-estimates ex-ante sleeve weights using only ex-post sleeve returns strictly before T (expanding window; first decision seeds from the saved sleeve weights), then applies the target at T+1 close — no lookahead. In `target_te` mode each decision constrains **expected ex-ante tracking error versus the common index total-return benchmark** using daily Ledoit-Wolf shrinkage covariance from prior sleeve + benchmark returns (falling back to total-volatility budgeting at that decision when no common benchmark/covariance is available). `diagnostics.optimization` (also copied into `diagnostics.portfolio`) reports `dynamic_allocation`, `allocation_rebalance_frequency`, `rebalance_count`, `weight_history` (per decision: `decision_date`, `execution_date`, `weights`, `weight_changes`, `ex_ante_tracking_error`, `target_tracking_error`, `te_basis`, `expected_return_annualized`, `expected_volatility_annualized`, `estimation_start`, `estimation_end`, `estimation_observations`, `benchmark_symbol`, `reason`), `initial_sleeve_weights`, `average_sleeve_weights`, `final_sleeve_weights`, `solved_sleeve_weights` (final), `ex_ante_tracking_error` (latest), `ex_ante_tracking_error_avg`, `ex_ante_tracking_error_max`, `te_basis`, `benchmark_symbol`, `estimation_start`, `estimation_end`, `sleeve_metrics` (per-sleeve return/vol/Sharpe, realized IR, active return/risk, weight range, approximate IC/breadth/effective breadth/implied IR), and realized `ex_post_tracking_error` / `ex_post_benchmark_symbol` from the simulated benchmark comparison. A completed **Validation** optimize run records `validation_optimization_run_id`, mode, target TE and allocation frequency on the project; a frozen project with that record may run the one-time OOS optimization with `split_stage="oos"` (see projects above). The Risk & Optimization UI shows the walk-forward weight-history chart/table, sleeve diagnostics, target/ex-ante/ex-post TE, and the one-time OOS Optimization button.
- `/data-coverage` is a static empty compatibility shape (there is no local market-data cache); NDU status lives at `/api/data-status*`.

## Accounting background jobs / progress

- `POST /api/accounting/backtest/start`, `/accounting/portfolio/start`, `/accounting/optimize/start` — same request bodies as their synchronous counterparts; returns `{job_id}` and runs on the shared bounded background-job pool.
- `GET /api/accounting/jobs/{job_id}` — `{status, completed, total, phase, result, error}`; `phase` reports the current stage (fetching price history, instrument metadata, index membership, running strategy, simulating ledger / sleeve, optimizing sleeve allocations, simulating blended portfolio). The UI shows a progress bar while polling.

## Index membership change dates

`GET /api/research/indices/{name}?start=&end=` returns `changes.added` and `changes.removed` entries with `{symbol, name, date}` where `date` is the first session in the window where membership flipped.

## Strategy examples & per-strategy settings

- There is no separate examples endpoint: `backend/data/strategies.json` ships seeded with 15 example strategies (including 3 ML examples and a Beta core fund) as normal `GET /api/strategy-library` entries (editable/saveable/deletable like any strategy, each with a `layer_type` of `alpha`/`beta`).
- Strategy code may declare `STRATEGY_SETTINGS = {...}` (or uppercase top-level constants such as `MAX_GROSS_LEVERAGE = 1.5`, `MIN_CASH_PCT = 0.05`) to override Settings for that run only; global Settings are not modified. Single-strategy runs honor all allowed fields; multi-sleeve books use global book-level execution/cash settings while each sleeve may set its own rebalance frequency / warmup.

## Run artifacts, daily holdings, ledger & exports

Every successful accounting backtest/portfolio/optimize run is persisted as a `run_id` (app-owned results/trades/positions/ledger/benchmark only; no vendor market data). Only the **most recent run** is retained — each new run replaces the previous artifacts (saved strategies are the durable library; rerun to reproduce). There is no run-history list endpoint.

- `GET /api/accounting/runs/{run_id}` — latest stored result + settings/request snapshot.
- `GET /api/accounting/runs/{run_id}/holdings?date=YYYY-MM-DD` — daily positions (qty/side/price/value/weight), cash by currency with explicit definitions: `operating_cash` (unrestricted asset:cash outside subaccounts), `restricted_cash` (sum of per-short `asset:short_collateral:<SYMBOL>`), `unrestricted_operating_cash`, `parked_cash` (`asset:parked_cash`, swept and liquid), `futures_margin_cash` (sum of per-contract `asset:futures_margin:<SYMBOL>`), `free_cash` (= operating + parked), `total_cash` (= operating + parked + restricted), FX/base values and `cash_subaccounts` rows (`kind`, `symbol`, `account`, `currency`, `balance_local`, `balance_base`); margin/loan summary and exposure. Default `min_cash_pct` is 2% and leverage can exceed 1x within `max_gross_leverage` while borrowing to preserve the free-cash floor (`allow_margin` + `allow_revolver` required).
- `GET /api/accounting/runs/{run_id}/ledger?date_from=&date_to=&account=&page=&page_size=` — paginated double-entry journal with debit/credit postings and account list.
- `GET /api/accounting/runs/{run_id}/events` — dividends, splits, short dividends, short sales/covers, futures rolls/roll-skips, delisting/index-removal forced exits, borrow accruals.
- `GET /api/accounting/runs/{run_id}/trades` — fills and rejected orders.
- `GET /api/accounting/runs/{run_id}/export?format=csv|excel|pdf&template=board_review|ic_pack|fact_sheet` — CSV zip (summary/nav/returns/exposure/holdings/cash/events/fills/rejected/ledger/trial balance/benchmark), multi-sheet Excel workbook, or a PDF report in one of three templates. Default `board_review` is a full 10-page Board / Investment Committee review: Executive Summary dashboard (cover band, KPI strip, growth/drawdown, snapshot, committee attention, report contents), Performance Review, Returns & Calendar Analysis (calendar bars/excess strip, native monthly heatmaps), Risk & Exposure Analytics, Portfolio Composition & Holdings, Cash/Collateral & Financing Operations, Trading Activity/Costs & Operations, Methodology & Accounting Assumptions, Key Risks/Governance & Implementation, and Important Information. `ic_pack` condenses this into 4 focused pages (Executive Summary, Performance Review & Returns, Portfolio/Cash & Costs, Risks/Governance/Important Information); `fact_sheet` is a dense 1-page Investor/LP fact sheet with performance table, growth/calendar charts, key facts, exposure snapshot, top exposures, risk snapshot, monthly heatmap, metric strip and disclosures. Each page after page 1 has one explicit section goal in its lede.

Accounting result payloads also include `summary` performance metrics (`annualized_return`, `annualized_vol`, `sharpe`, `sortino`, `calmar`, `omega`, `max_drawdown`, `max_drawdown_duration_days`, `ulcer_index`, `historical_var_95`, `historical_cvar_95`, `skewness`, `kurtosis`, `positive_day_rate`, etc.) and, for `universe_index` runs, a `benchmark` object (`symbol`, `name`, `kind`, aligned `nav`/`returns`, standalone `metrics`, and `comparison` with information ratio, tracking error, active return, beta, Jensen's alpha, capture ratios, correlation/R², hit rate, etc.). Empty weights (`{}` on every day) are valid all-cash/cash-parking runs.

## Accounting engine additions

- **Short equities**: negative weights allowed; short-sale proceeds are cash and collateral equal to `short_collateral_ratio` (default 1.02 = 102% of short market value) is pledged into per-short ledger subaccounts `asset:short_collateral:<SYMBOL>`, marked daily and auto-funded from cash/parked/revolver when shorts move against the book; covers release collateral. Restricted cash is never counted as free cash; short borrow fees accrue as a payable; short dividends are paid as expense. Daily holdings/cash snapshots expose operating, restricted, parked, futures margin, free and total cash plus `cash_subaccounts`.
- **Cash parking & cash buffer**: free operating cash is swept daily into `asset:parked_cash` (even when the policy rate is zero; interest only when positive); trades/margin calls disinvest parked cash before converting/borrowing. Default `min_cash_pct = 2%` is an independent free-cash floor: unlevered targets retain 2% cash from own capital; levered targets within `max_gross_leverage` borrow extra so the floor stays intact. When free cash falls short, the margin/revolver liability is drawn (`allow_margin` + `allow_revolver`) and daily interest accrues; auto-repay only uses free cash above the floor.
- **Futures roll config** (Settings / `STRATEGY_SETTINGS`): `futures_contract_offset` (0 = front, 1 = next deferred, etc. for longer-dated preference) and `futures_roll_days_before_expiry` (calendar days; uses first-notice date or third-Friday fallback). Continuous aliases like `&ES` resolve to dated contracts, auto-roll with close/open fills, commissions, spread costs, per-contract margin subaccounts (`asset:futures_margin:<SYMBOL>`) with explicit old->new `futures_margin_transfer`, and a `futures_roll` event. Variation margin settles daily to cash; a contract's excess margin above maintenance can be drawn for negative VM (`futures_margin_vm_draw`) before external cash/borrowing, and margin earns no interest.
- **Events**: dividends (long/short), splits, short sales/covers, futures roll/roll-skipped, delisting liquidation, index-removal exits (equity sells of names no longer in the point-in-time index), and consolidated daily financing summaries (`margin_borrow` once per day with amount/draw count/ending balance/rate/reason breakdown; `margin_repayment` on repayment-only days).
- **Settings**: short collateral ratio, short borrow bps, cash sweep toggle, futures roll offset/days, default 2% free-cash floor, max gross leverage, margin + revolver permissions; all exposed in the single Settings page and allowed in per-strategy code overrides.
- **Examples**: the Strategy Library is seeded with example strategies as normal library entries (no separate examples silo): equal weight, momentum, trend, low vol, long/short low vol, cash parking, liquidity filtered, short-term reversal, ES futures roll (front), ES futures roll (longer-dated), per-strategy overrides demo.

## Live paper trading additions

- `/api/live/portfolios/{portfolio_id}/preview` and `/rebalance` now compute target weights via the unified accounting signal path (`live/target_weights.py`): live in-memory Norgate data, point-in-time membership, per-sleeve `STRATEGY_SETTINGS`/timing overrides, negative (short) weights, and continuous-futures alias resolution using the configured contract offset/roll days. Responses include `signal_date`, effective `min_cash_pct`/`max_gross_leverage` (single-sleeve overrides honored), trades with `asset_class`, `multiplier` and `order_type` (`MOC` equities, `MKT` futures/FX).
- Futures sizing uses Norgate point value (`target_qty = round(target_dollars / (price * multiplier))`); `what-if` commission/margin calls use the matching order type and gracefully fall back to the formula estimate if IBKR rejects a what-if.
- IBKR positions/orders/contract details normalize to Norgate symbol conventions (`.ca` for CAD equities, dots for share classes, dated futures like `ES-2027H`, FX pairs like `CADUSD`), so live account holdings reconcile directly against target weights. Canadian equities route with IBKR primary exchange `TSE`. Previews fall back to IBKR's own position mark if Norgate lacks data for a currently-held symbol.


## Live reconciliation & scheduled NAV snapshots

- `GET /api/live/reconciliation` — read-only report comparing the current IBKR paper account snapshot, session executions/open orders and commissions against the local blotter: per-symbol broker quantity vs blotter filled net quantity, `broker_executions[]`, `commission_summary` (estimated vs actual broker commissions when commission reports are available), execution/order fill/mismatch checks (`missing_execution`, quantity/price/symbol/side mismatch, `commission_variance`, `execution_not_in_blotter`, etc.), cash summary and explicit limitations (pre-existing/external positions informational; execution/commission history is session-scoped where IBKR does not provide a synchronous historical fetch; missing commissions are null, never assumed 0). Never places, modifies or cancels orders. The Live Trading page renders this panel with a Run reconciliation control.
- Backend EOD NAV snapshots run in a background daemon thread (`app/core/nav_snapshot.py`), capturing one `final=True` weekday snapshot at `HEIMDALL_NAV_SNAPSHOT_TIME_UTC` (default `21:05` UTC) independent of UI polling; configure with `HEIMDALL_NAV_SNAPSHOT_ENABLED`, `HEIMDALL_NAV_SNAPSHOT_TIME_UTC` and `HEIMDALL_NAV_SNAPSHOT_CHECK_INTERVAL_SECONDS`.
