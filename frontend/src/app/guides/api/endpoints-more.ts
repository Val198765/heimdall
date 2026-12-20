/* Endpoint catalog: accounting engine, live paper, ML models, market data, agent REST. */

import { ep, j, type EndpointDoc } from "./types";
import {
  ACCOUNTING_RESULT_EXAMPLE,
  ACCOUNTING_SLEEVES,
  COST_TOTALS_EXAMPLE,
  DIAGNOSTICS_EXAMPLE,
  EXECUTION_CAPACITY_EXAMPLE,
  JOB_ID,
  OPTIMIZATION_DIAGNOSTICS_EXAMPLE,
  PENDING_ACTION_ID,
  PORTFOLIO_ID,
  PROJECT_ID,
  RUN_ID,
  SPLITS,
} from "./fixtures";

const BACKTEST_JOB_BODY = {
  name: "TSX Momentum — Train",
  code: ACCOUNTING_SLEEVES[0].code,
  symbols: null,
  universe_index: "S&P TSX 60",
  start: SPLITS.train.start,
  end: SPLITS.train.end,
  lookback_days: 0,
  rebalance_frequency: "daily",
  project_id: PROJECT_ID,
  split_stage: "train",
};

const PORTFOLIO_JOB_BODY = {
  name: "TSX 70/30 — Validation",
  sleeves: ACCOUNTING_SLEEVES,
  start: SPLITS.validation.start,
  end: SPLITS.validation.end,
  lookback_days: 0,
  rebalance_frequency: "daily",
  project_id: PROJECT_ID,
  split_stage: "validation",
};

const OPTIMIZE_JOB_BODY = {
  ...PORTFOLIO_JOB_BODY,
  name: "TSX 70/30 — Validation Optimization",
  optimize_mode: "target_te",
  risk_aversion: 5.0,
  target_tracking_error: 0.1,
  bounds: { "TSX Momentum": [0.0, 1.0], "TSX Core Beta": [0.0, 1.0] },
  allocation_rebalance_frequency: "monthly",
};

const RESULT_ENVELOPE = {
  ok: true,
  error: null,
  run_id: RUN_ID,
  nav: [{ date: "2025-06-02", nav: 10000000.0 }],
  returns: [{ date: "2025-06-02", return: 0.0 }],
  cost_totals: COST_TOTALS_EXAMPLE,
  summary: { initial_capital: 10000000.0, final_nav: 10641850.5, total_return: 0.064185 },
  fills: [],
  rejected: [],
  events: [],
  exposure: [],
  cash_by_currency: [],
  trial_balance: { base_currency: "CAD", total_debit: 0.0, total_credit: 0.0, balanced: true, rows: [] },
  accounting_identity: { contributed_capital: 10000000.0, retained_earnings: 641850.5, net_assets: 10641850.5, accounting_identity_error: 0.0 },
  pnl_attribution: {},
  diagnostics: DIAGNOSTICS_EXAMPLE,
  benchmark: null,
};

const JOB_DONE_EXAMPLE = {
  status: "done",
  completed: 2,
  total: 2,
  phase: "Simulating blended portfolio",
  result: RESULT_ENVELOPE,
  error: null,
};

export const ACCOUNTING_ENDPOINTS: EndpointDoc[] = [
  ep({
    method: "GET",
    path: "/accounting/capabilities",
    summary: "Read-only probe of what the local Norgate subscription exposes.",
    description:
      "Checks NDU connectivity and lists available databases, watchlists and futures markets/sessions. Always answers, even when NDU is down.",
    response: j({
      connected: true,
      databases: ["CA Equities", "US Equities", "Futures", "Forex Spot"],
      watchlists: ["S&P TSX 60", "S&P TSX 60 Current & Past"],
      futures_market_symbols: ["ES", "NQ", "GC"],
      futures_market_session_symbols: ["ES"],
      errors: [],
    }),
    notes: ["When NDU is unreachable returns `{\"connected\": false, \"databases\": [], \"watchlists\": [], \"futures_market_session_symbols\": [], \"errors\": [\"NDU not reachable\"]}`."],
  }),
  ep({
    method: "POST",
    path: "/accounting/backtest/run",
    summary: "Run one strategy through the ledger-backed accounting engine (synchronous) and persist it as the latest run.",
    description:
      "Fetches live Norgate data in memory, runs `on_rebalance`, simulates whole-share/integer-contract execution with the double-entry ledger, and returns the complete AccountingBacktestResponse. All execution/cost/cash/currency defaults come from `GET /settings`; strategy code can override per run with `STRATEGY_SETTINGS` or uppercase constants. Every successful run persists a `run_id` and replaces the previous latest run.",
    requestBody: j(BACKTEST_JOB_BODY),
    response: j(ACCOUNTING_RESULT_EXAMPLE),
    responseNote:
      "Complete AccountingBacktestResponse. Example arrays are truncated; `summary` also mirrors the top-level diagnostics object.",
    params: [
      { name: "code", in: "body", type: "string", required: true, note: "Python defining `on_rebalance(snapshot)`; may declare WARMUP_DAYS / REBALANCE_FREQUENCY / PARAMS / STRATEGY_SETTINGS." },
      { name: "symbols | universe_index", in: "body", type: "string[] | string | null", required: true, note: "Exactly one must be non-empty (422 otherwise)." },
      { name: "start / end", in: "body", type: "string (date)", required: true, note: "Inclusive ISO dates; start must be before end." },
      { name: "lookback_days", in: "body", type: "integer", note: "0..3650, default 0. WARMUP_DAYS can raise the effective lookback." },
      { name: "rebalance_frequency", in: "body", type: "daily | weekly | monthly | null", note: "Optional override; defaults to code override then Settings." },
      { name: "project_id / split_stage", in: "body", type: "string / train|validation|oos", note: "When split_stage is set, `start`/`end` must exactly match that project split window; OOS is rejected for single-strategy runs and while building." },
      { name: "name", in: "body", type: "string", note: "Optional run label." },
    ],
    notes: [
      "Failure shape is HTTP 200 with `{\"ok\": false, \"error\": \"...\"}` (bad code, OOS lock, frozen project, missing data, warmup beyond end). Malformed request bodies return standard FastAPI 422.",
      "Warmup: if fetched history lacks `lookback_days` before `start`, the effective start shifts forward to `data_coverage_start + warmup_days`; `diagnostics.warmup` reports `{requested_start, effective_start, data_coverage_start, warmup_days, start_adjusted}`.",
      "`diagnostics.execution_capacity` reports average/max gross exposure, cash, capped orders, expired residuals and min-ADV rejections; `capacity_limited: true` flags material under-investment from liquidity/capacity constraints.",
      "`universe_index` runs attach a `benchmark` object (index total-return series + standalone metrics + comparison); `symbols` runs return `benchmark: null`.",
      "Every successful run replaces the previous latest run in `accounting_runs.sqlite` (no run-history archive).",
    ],
  }),
  ep({
    method: "POST",
    path: "/accounting/backtest/start",
    summary: "Start the same ledger backtest as a background job; returns a job_id immediately.",
    description:
      "Same request body, validation, OOS enforcement and persisted result as `/accounting/backtest/run`, executed on the shared bounded background-job pool. Poll `GET /accounting/jobs/{job_id}` until `status` is no longer `running`.",
    requestBody: j(BACKTEST_JOB_BODY),
    response: j({ job_id: JOB_ID }),
    notes: [
      "Start responses always return `{job_id}`; workflow/OOS/strategy errors surface later as `result.ok == false` with `result.error` once the job is `done`.",
      "Jobs are in-memory, kept for ~30 minutes, time out at 15 minutes, and at most `HEIMDALL_MAX_CONCURRENT_JOBS` (default 2) run at once.",
    ],
  }),
  ep({
    method: "POST",
    path: "/accounting/portfolio/run",
    summary: "Blend saved-style sleeves into one ledger-simulated book (synchronous).",
    description:
      "Runs each sleeve's strategy code, combines their target weights by sleeve allocation, and runs one ledger simulation of the blended book. Each sleeve needs exactly one of `symbols` or `universe_index`. While building, use Train or Validation windows; after freeze, `split_stage: \"oos\"` on the saved linked layered portfolio is the fixed-layer one-time OOS route (risk optimization ignored).",
    requestBody: j(PORTFOLIO_JOB_BODY),
    response: j({
      ...ACCOUNTING_RESULT_EXAMPLE,
      diagnostics: {
        ...DIAGNOSTICS_EXAMPLE,
        portfolio: {
          sleeves: [
            { name: "TSX Momentum", weight: 0.7, rebalance_days: 196, trading_days: 196, empty_weight_days: 0 },
            { name: "TSX Core Beta", weight: 0.3, rebalance_days: 196, trading_days: 196, empty_weight_days: 0 },
          ],
        },
      },
    }),
    responseNote: "Same AccountingBacktestResponse shape as /accounting/backtest/run; `diagnostics.portfolio` lists effective sleeve allocations.",
    params: [
      { name: "sleeves", in: "body", type: "object[]", required: true, note: "Non-empty array of {name, code, symbols | universe_index, weight}. Each sleeve needs exactly one universe source." },
      { name: "start / end", in: "body", type: "string (date)", required: true, note: "Inclusive window; must match the split window exactly when `split_stage` is set." },
      { name: "project_id / split_stage", in: "body", type: "string / train|validation|oos", note: "Same project validation as backtests. `oos` is only valid on a frozen project's saved linked layered portfolio and records the one-time OOS evaluation (`oos_framework: \"fixed_layers\"`)." },
      { name: "name / lookback_days / rebalance_frequency", in: "body", type: "string / integer / string", note: "Optional, same rules as the single-strategy request." },
    ],
    notes: [
      "Sleeve weights need not sum to 1; allocation is applied to each sleeve's target weights and the blended book is scaled to Settings leverage/cash rules.",
      "For frozen-project OOS, the request sleeves must match the saved linked portfolio's signature (name, code, weight, symbols/universe_index) and that portfolio must contain alpha and beta sleeves.",
      "A successful OOS run records `oos_evaluated: true`, `oos_framework: \"fixed_layers\"` and locks the project forever; repeat OOS runs are rejected. No reset/unfreeze exists.",
    ],
  }),
  ep({
    method: "POST",
    path: "/accounting/portfolio/start",
    summary: "Start a blended portfolio ledger run as a background job; returns a job_id.",
    description:
      "Same request body and rules as `/accounting/portfolio/run` (including the frozen fixed-layer OOS path with `project_id` + `split_stage: \"oos\"`). Poll `GET /accounting/jobs/{job_id}`.",
    requestBody: j(PORTFOLIO_JOB_BODY),
    response: j({ job_id: JOB_ID }),
  }),
  ep({
    method: "POST",
    path: "/accounting/optimize/start",
    summary: "Start walk-forward sleeve allocation optimization as a background job; returns a job_id.",
    description:
      "Runs each sleeve standalone through the ledger engine, then re-estimates ex-ante sleeve allocations at each allocation decision date using only ex-post sleeve returns strictly before that date (no lookahead), applies targets at T+1 close, and simulates the blended book. Supports `target_te` (default; ex-ante tracking error vs the common index total-return benchmark using Ledoit-Wolf shrinkage covariance, falling back to a volatility budget) and `risk_aversion` (mean-variance). A completed Validation optimize run with `project_id` + `split_stage: \"validation\"` is recorded on the project and unlocks the one-time optimized OOS route after freeze.",
    requestBody: j(OPTIMIZE_JOB_BODY),
    response: j({ job_id: JOB_ID }),
    params: [
      { name: "sleeves / start / end / project_id / split_stage", in: "body", type: "same as portfolio/start", note: "Sleeves as in the blended portfolio request. Validation optimize (building) records the project's validation optimization metadata; OOS optimize (frozen) requires that record and must exactly match its mode, target TE and allocation frequency." },
      { name: "optimize_mode", in: "body", type: "target_te | risk_aversion", note: "Default \"target_te\"." },
      { name: "target_tracking_error", in: "body", type: "number", note: "> 0 and ≤ 2.0, default 0.10 (decimal, e.g. 10% = 0.1). Used by `target_te`." },
      { name: "risk_aversion", in: "body", type: "number", note: "> 0, default 5.0. Used by `risk_aversion` mode." },
      { name: "bounds", in: "body", type: "Record<string, [number, number]>", note: "Optional per-sleeve [min_weight, max_weight]; defaults to [0, 1]." },
      { name: "allocation_rebalance_frequency", in: "body", type: "daily | weekly | monthly", note: "Allocation decision cadence, default \"monthly\"." },
    ],
    notes: [
      "The first decision seeds from the saved sleeve weights clipped to bounds/gross cap; decisions need at least 5 observations before solving, otherwise prior weights are kept (`reason: \"fallback_previous_weights\"`).",
      "Response `diagnostics.optimization` (also mirrored in `diagnostics.portfolio`) carries the full walk-forward weight history, ex-ante/ex-post TE, weight summaries and per-sleeve diagnostics — see the Walk-forward TE diagnostics panel in the Accounting section.",
      "For OOS optimization, mode/target TE/allocation frequency must exactly match the recorded Validation optimization; otherwise the job returns `result.ok: false` with an explanatory error. No validation record → use fixed-layer OOS in Portfolio & Layers.",
    ],
  }),
  ep({
    method: "GET",
    path: "/accounting/jobs/{job_id}",
    summary: "Poll a background accounting job's progress, phase and final result.",
    response: j(JOB_DONE_EXAMPLE),
    responseNote:
      "Result is abbreviated here (same AccountingBacktestResponse shape as /accounting/backtest/run). While running, `result` is null.",
    notes: [
      "`status`: `running` | `done` | `error`; `completed`/`total` drive the progress bar, `phase` names the current stage (fetching data, running strategy, simulating ledger, optimizing sleeve allocations, simulating blended portfolio, …).",
      "A `done` job may still contain a failed run: always check `result.ok`. Workflow/OOS/validation errors are returned as `result.ok == false` + `result.error` (HTTP 200). `status: \"error\"` is for job exceptions or the 15-minute timeout.",
      "404 `unknown job '<id>'` when the id is unknown or expired (TTL ~30 min, in-memory only — a backend restart clears jobs).",
    ],
  }),
  ep({
    method: "GET",
    path: "/accounting/runs/{run_id}",
    summary: "Read the stored latest-run record: result, summary, diagnostics, settings and request snapshot.",
    response: j({
      run_id: RUN_ID,
      created_at: "2026-12-19T14:22:08.512+00:00",
      kind: "backtest",
      name: "TSX Momentum — Train",
      base_currency: "CAD",
      summary: { initial_capital: 10000000.0, final_nav: 10641850.5, total_return: 0.064185, sharpe: 0.7954, ledger_balanced: true },
      diagnostics: DIAGNOSTICS_EXAMPLE,
      settings: { rebalance_frequency: "daily", base_currency: "CAD", min_cash_pct: 0.02, max_gross_leverage: 1.0 },
      request: { ...BACKTEST_JOB_BODY, code: "<strategy code omitted>" },
      result: { ...RESULT_ENVELOPE, run_id: RUN_ID },
    }),
    responseNote: "`result` is the full AccountingBacktestResponse; `settings` is the EngineSettings snapshot used for the run.",
    notes: ["Only the most recent run is retained; a new successful run replaces this record and all its artifacts. 404 `unknown run '<id>'` when missing."],
  }),
  ep({
    method: "GET",
    path: "/accounting/runs/{run_id}/holdings",
    summary: "Daily positions, cash breakdown, collateral/futures-margin subaccounts and exposure for one date.",
    requestQuery: "date=2026-03-04",
    response: j({
      dates: ["2025-06-02", "2026-03-04"],
      date: "2026-03-04",
      positions: [
        {
          symbol: "RY.ca",
          asset_class: "equity",
          side: "long",
          quantity: 900.0,
          currency: "CAD",
          price_local: 171.42,
          fx_rate: 1.0,
          market_value_local: 154278.0,
          market_value_base: 154278.0,
          weight: 0.0145,
          carrying_base: 151668.0,
        },
      ],
      cash: [
        {
          currency: "CAD",
          operating_cash: 254300.0,
          parked_cash: 0.0,
          restricted_cash: 0.0,
          free_cash: 254300.0,
          fx_rate: 1.0,
          total_base: 254300.0,
          futures_margin_cash: 0.0,
          unrestricted_operating_cash: 254300.0,
          total_cash: 254300.0,
          total_cash_base: 254300.0,
        },
      ],
      cash_subaccounts: [],
      margin: EXECUTION_CAPACITY_EXAMPLE,
    }),
    params: [
      { name: "run_id", in: "path", type: "string", required: true, note: "Persisted latest run id." },
      { name: "date", in: "query", type: "string (date)", note: "Session date; invalid or omitted defaults to the latest available date." },
    ],
    notes: [
      "Cash definitions: `operating_cash` (unrestricted `asset:cash` outside subaccounts), `restricted_cash` (ring-fenced per-short collateral), `parked_cash` (swept free cash), `futures_margin_cash`, `free_cash` = operating + parked, `total_cash` = operating + parked + restricted.",
      "`cash_subaccounts` rows are `{kind, symbol, account, currency, balance_local, balance_base}` for short collateral and futures margin subaccounts.",
      "`margin` is the exposure row for the selected date (NAV, cash, operating/parked/restricted/free cash, securities, margin loan, short borrow payable, gross exposure, …).",
      "404 unknown run.",
    ],
  }),
  ep({
    method: "GET",
    path: "/accounting/runs/{run_id}/ledger",
    summary: "Paginated double-entry journal filterable by date range and account prefix.",
    requestQuery: "date_from=2025-06-02&date_to=2026-03-04&page=1&page_size=50",
    response: j({
      entries: [
        {
          entry_id: 1,
          date: "2025-06-03",
          description: "Buy 900 RY.ca",
          reference: "fill",
          metadata: { event: "fill", symbol: "RY.ca" },
          postings: [
            { account: "asset:securities:RY.ca", amount: 151668.0, currency: "CAD", base_amount: 151668.0, fx_rate: 1.0 },
            { account: "asset:cash", amount: -151668.0, currency: "CAD", base_amount: -151668.0, fx_rate: 1.0 },
          ],
        },
      ],
      total: 412,
      page: 1,
      page_size: 50,
      accounts: ["asset:cash", "asset:parked_cash", "asset:securities:RY.ca", "expense:commission_expense", "expense:mer_expense", "income:dividend_income"],
    }),
    params: [
      { name: "run_id", in: "path", type: "string", required: true, note: "Persisted latest run id." },
      { name: "date_from / date_to", in: "query", type: "string (date)", note: "Optional inclusive bounds." },
      { name: "account", in: "query", type: "string", note: "Prefix filter on posting account (e.g. `asset:cash` or `expense:`)." },
      { name: "page", in: "query", type: "integer", note: "1-based page, default 1." },
      { name: "page_size", in: "query", type: "integer", note: "1..500, default 100." },
    ],
    notes: ["404 unknown run."],
  }),
  ep({
    method: "GET",
    path: "/accounting/runs/{run_id}/events",
    summary: "Full event timeline: dividends, splits, short activity, futures rolls, delistings, index removals, financing summaries.",
    response: j({
      events: [
        {
          date: "2025-06-16",
          event: "dividend",
          symbol: "RY.ca",
          amount_per_share: 1.42,
          quantity: 900.0,
          cash_local: 1278.0,
          currency: "CAD",
        },
        {
          date: "2025-06-30",
          event: "margin_borrow",
          facility: "revolver",
          currency: "CAD",
          amount: 250000.0,
          draw_count: 1,
          starting_balance: 0.0,
          ending_balance: 250000.0,
          rate_annualized: 0.045,
          reasons: { cash_buffer_topup: 250000.0 },
        },
      ],
    }),
    notes: [
      "The persisted timeline is complete even when the inline run response caps `events` at 500 entries.",
      "404 unknown run.",
    ],
  }),
  ep({
    method: "GET",
    path: "/accounting/runs/{run_id}/trades",
    summary: "Fills (auction price, bps, participation, commission) and rejected orders with reasons.",
    response: j({
      fills: [
        {
          date: "2025-06-03",
          symbol: "RY.ca",
          side: "BUY",
          quantity: 900.0,
          close_price: 168.42,
          fill_price: 168.52,
          notional_local: 151668.0,
          commission_local: 4.6,
          currency: "CAD",
          participation: 0.0021,
          total_bps: 6.24,
          asset_class: "equity",
          order_reason: "",
        },
      ],
      rejected: [
        {
          date: "2025-06-04",
          symbol: "SHOP.TO",
          side: "BUY",
          requested_quantity: 120.0,
          reason: "residual_expired",
          target_weight: 0.041,
        },
      ],
    }),
    notes: [
      "Rejection reasons include `below_min_price`, `below_min_adv_dollars`, `not_index_member`, `residual_expired`, and liquidity-cap transitions.",
      "404 unknown run.",
    ],
  }),
  ep({
    method: "GET",
    path: "/accounting/runs/{run_id}/export",
    summary: "Download the latest run as a CSV zip, multi-sheet Excel workbook, or PDF report.",
    requestQuery: "format=csv",
    response:
      "Binary response (not JSON). Content-Type / filename by format:\n- format=csv → application/zip, heimdall_<run_id>.zip (summary, nav, returns, exposure, holdings, cash_history, events, fills, rejected, ledger, trial_balance, benchmark)\n- format=excel → application/vnd.openxmlformats-officedocument.spreadsheetml.sheet, heimdall_<run_id>.xlsx\n- format=pdf → application/pdf, heimdall_<run_id>_<template>.pdf (template defaults to board_review)",
    curlOverride: `# CSV zip bundle
curl -s -OJ "http://localhost:8000/api/accounting/runs/9f8e7d6c5b4a/export?format=csv"

# Multi-sheet Excel workbook
curl -s -OJ "http://localhost:8000/api/accounting/runs/9f8e7d6c5b4a/export?format=excel"

# PDF report (templates: board_review | ic_pack | fact_sheet)
curl -s -OJ "http://localhost:8000/api/accounting/runs/9f8e7d6c5b4a/export?format=pdf&template=ic_pack"`,
    fetchOverride: `const runId = "9f8e7d6c5b4a";
const url = "http://localhost:8000/api/accounting/runs/" + runId + "/export?format=pdf&template=board_review";
const res = await fetch(url);
if (!res.ok) throw new Error("Export failed: HTTP " + res.status);
const blob = await res.blob();
const link = document.createElement("a");
link.href = URL.createObjectURL(blob);
link.download = "heimdall_" + runId + "_board_review.pdf";
link.click();
URL.revokeObjectURL(link.href);`,
    params: [
      { name: "run_id", in: "path", type: "string", required: true, note: "Persisted latest run id." },
      { name: "format", in: "query", type: "csv | excel | pdf", note: "Default `csv`. Other values fail query validation with 422." },
      { name: "template", in: "query", type: "board_review | ic_pack | fact_sheet", note: "PDF template only (default `board_review`): 10-page Board review, 4-page IC pack, or dense 1-page fact sheet." },
    ],
    notes: [
      "CSV zip members: summary, nav, returns, exposure, holdings, cash_history, events, fills, rejected, ledger, trial_balance and (when a benchmark exists) benchmark.",
      "404 unknown run; 400/500 when the export fails to build.",
    ],
  }),
  ep({
    method: "GET",
    path: "/accounting/books",
    summary: "List persisted ledger books in the accounting SQLite store.",
    description: "Reads book metadata (`book_id`, `base_currency`, `created_at`) from `backend/data/accounting.sqlite`. Returns `[]` when no books exist yet.",
    response: j([{ book_id: "main", base_currency: "CAD", created_at: "2026-12-19T14:22:08+00:00" }]),
  }),
  ep({
    method: "GET",
    path: "/accounting/books/{book_id}/trial-balance",
    summary: "Trial balance, accounting identity and entry count for a persisted ledger book.",
    response: j({
      book_id: "main",
      base_currency: "CAD",
      balanced: true,
      total_debit: 128450000.0,
      total_credit: 128450000.0,
      rows: [
        { account: "asset:cash", account_type: "asset", debit: 124500.0, credit: 0.0 },
        { account: "income:dividend_income", account_type: "income", debit: 0.0, credit: 186420.25 },
        { account: "equity:contributed_capital", account_type: "equity", debit: 0.0, credit: 10000000.0 },
      ],
      equity_and_earnings: {
        contributed_capital: 10000000.0,
        retained_earnings: 641850.5,
        net_assets: 10641850.5,
        accounting_identity_error: 0.0,
      },
      entries: 412,
    }),
    notes: ["404 `no accounting books exist yet` or `unknown book '<id>'`."],
  }),
];

/* --------------------------------------------------------------------------------------------
 * Live Paper (under construction; paper only; deployed projects only)
 * ------------------------------------------------------------------------------------------ */

const LIVE_BLOCK_NOTE =
  "Live deployment is under construction. For a portfolio linked to a project whose status is not `deployed` (building or frozen), this endpoint returns `{ok: false, error: \"Live deployment is under construction and this portfolio is linked to project ... only deployed projects can use Live Paper. No orders were submitted.\"}`.";

export const LIVE_ENDPOINTS: EndpointDoc[] = [
  ep({
    method: "GET",
    path: "/live/account",
    summary: "Current IBKR paper account snapshot: NAV, margin, P&L, cash by currency and positions.",
    description:
      "Reads the broker paper account; each successful read also appends a NAV snapshot used by ex-post performance tracking. Paper ports only (4002 Gateway, 7497 TWS, 4004 container socket).",
    response: j({
      ok: true,
      connected: true,
      account_id: "DU1234567",
      net_liquidation: 10021450.25,
      total_cash_value: 254300.0,
      buying_power: 10021450.25,
      maint_margin_req: 0.0,
      init_margin_req: 0.0,
      available_funds: 10021450.25,
      excess_liquidity: 10021450.25,
      cushion: 1.0,
      daily_pnl: 1240.5,
      unrealized_pnl: 8420.25,
      realized_pnl: 0.0,
      accrued_cash: 0.0,
      base_currency: "CAD",
      cash_by_currency: { CAD: 254300.0 },
      positions: [
        {
          symbol: "RY.ca",
          quantity: 900.0,
          market_price: 171.42,
          market_value: 154278.0,
          average_cost: 168.52,
          unrealized_pnl: 2610.0,
          realized_pnl: 0.0,
        },
      ],
      error: null,
    }),
    notes: [
      "Broker connection errors return HTTP 200 with `{ok: false, error: \"...\"}`.",
      "IBKR positions/orders are normalized to Norgate symbol conventions (`.ca` for CAD equities, dotted share classes, dated futures, FX pairs).",
    ],
  }),
  ep({
    method: "GET",
    path: "/live/orders",
    summary: "Outstanding working orders on the paper account, including orders from other clients.",
    response: j({
      ok: true,
      orders: [
        {
          order_id: 101,
          symbol: "RY.ca",
          action: "BUY",
          order_type: "MOC",
          quantity: 100.0,
          filled: 0.0,
          remaining: 100.0,
          status: "Submitted",
          avg_fill_price: 0.0,
          price: 171.42,
          market_value: 17142.0,
          estimated_cost: 1.3,
        },
      ],
      error: null,
    }),
  }),
  ep({
    method: "POST",
    path: "/live/orders/cancel-all",
    summary: "Cancel every open order on the paper account (remove-only, also affects other clients).",
    description:
      "Only meaningful before the exchange MOC cancel cutoff (~15:45–15:50 ET). IBKR rejects late cancels and the error surfaces in the response. No order can ever be placed by this endpoint.",
    response: j({ ok: true, error: null }),
    notes: ["On success the MCP equivalent `cancel_all_orders` records an audit-log entry; this REST route is the underlying handler."],
  }),
  ep({
    method: "GET",
    path: "/live/pnl-drivers",
    summary: "Per-position P&L drivers for today (IBKR reqPnLSingle) and yesterday (estimated).",
    response: j({
      ok: true,
      today: [{ symbol: "RY.ca", pnl: 840.0 }],
      yesterday: [{ symbol: "RY.ca", pnl: 400.5 }],
      yesterday_date: "2026-12-18",
      day_before_date: "2026-12-17",
      positions_changed_since: [],
      error: null,
    }),
    notes: ["Yesterday's figures assume unchanged position sizes since the prior session; symbols in `positions_changed_since` had a blotter submission in that window and their estimate is unreliable."],
  }),
  ep({
    method: "GET",
    path: "/live/ex-post-performance",
    summary: "Realized paper-account performance vs a benchmark from recorded NAV history.",
    requestQuery: "benchmark_symbol=SPY",
    response: j({
      ok: true,
      tracking_since: "2026-12-01",
      n_days: 14,
      series: [{ date: "2026-12-18", portfolio_cum_return: 0.0121, benchmark_cum_return: 0.0084 }],
      metrics: {
        information_ratio: 0.42,
        tracking_error: 0.031,
        active_return_annualized: 0.013,
        hit_rate: 0.57,
        max_drawdown: -0.006,
        sharpe: 1.12,
        benchmark_sharpe: 0.88,
      },
      error: null,
    }),
    params: [
      { name: "benchmark_symbol", in: "query", type: "string", note: "Default `SPY`." },
      { name: "start_date", in: "query", type: "string (date)", note: "Optional lower bound on NAV history used." },
    ],
    notes: [
      "Needs at least 3 daily NAV observations; otherwise `{ok: false, error: \"Only N day(s) of NAV history recorded so far ...\"}` — history cannot be backfilled.",
      "No broker call — reads the local NAV history log plus Norgate benchmark prices.",
    ],
  }),
  ep({
    method: "GET",
    path: "/live/reconciliation",
    summary: "Read-only broker-vs-blotter reconciliation preview (positions, executions, commissions, checks).",
    description:
      "Compares the actual IBKR paper snapshot, open orders and session executions against the local blotter. Never places, modifies or cancels orders. Limitations are explicit: pre-existing/external positions are informational, execution/commission history is session-scoped, missing commissions are null.",
    response: j({
      ok: true,
      read_only: true,
      as_of: "2026-12-19T20:55:01.204+00:00",
      account: {
        account_id: "DU1234567",
        net_liquidation: 10021450.25,
        total_cash_value: 254300.0,
        buying_power: 10021450.25,
        base_currency: "CAD",
        cash_by_currency: { CAD: 254300.0 },
        positions: [{ symbol: "RY.ca", quantity: 900.0, market_price: 171.42, market_value: 154278.0, average_cost: 168.52 }],
      },
      cash_summary: {
        net_liquidation: 10021450.25,
        total_cash_value: 254300.0,
        buying_power: 10021450.25,
        base_currency: "CAD",
        cash_by_currency: { CAD: 254300.0 },
      },
      blotter_trades: [],
      open_orders: [],
      broker_executions: [],
      commission_summary: {
        currency: "CAD",
        estimated_commission_total: 0.0,
        actual_commission_total: 0.0,
        variance: 0.0,
        blotter_trades_compared: 0,
        executions_with_commission: 0,
        executions_without_commission: 0,
      },
      positions: [
        {
          symbol: "RY.ca",
          broker_quantity: 900.0,
          blotter_filled_net_quantity: 0.0,
          difference: 900.0,
          matches: false,
          note: "informational: pre-existing or external position",
        },
      ],
      checks: [{ code: "exchange_position", severity: "info", symbol: "RY.ca", order_id: null, message: "..." }],
      limitations: ["Read-only preview: no orders are placed, modified, or cancelled."],
      error: null,
    }),
    notes: [
      "If the broker account read fails, returns `{ok: false, error, as_of}`; open-order/execution fetch failures degrade gracefully to warning checks rather than HTTP 500.",
    ],
  }),
  ep({
    method: "GET",
    path: "/live/blotter",
    summary: "Local append-only trade blotter entries, most recent first.",
    requestQuery: "limit=100",
    response: j({
      ok: true,
      entries: [
        {
          id: "sub_5f4e3d2c1b0a",
          timestamp: "2026-12-18T20:51:10.221+00:00",
          portfolio_id: PORTFOLIO_ID,
          portfolio_name: "TSX 70/30 Layered Book",
          target_weights: { "RY.ca": 0.5 },
          trades: [],
          net_liquidation: 10020000.0,
          submission_key: "sub_5f4e3d2c1b0a",
        },
      ],
      total_estimated_cost: 0.0,
      error: null,
    }),
    params: [{ name: "limit", in: "query", type: "integer", note: "Default 100; most recent N entries returned." }],
    notes: ["Reads only the local log (no broker call), safe to poll."],
  }),
  ep({
    method: "GET",
    path: "/live/blotter/export",
    summary: "Download the full trade blotter as a flat CSV (one row per trade).",
    requestQuery: "",
    response: "Binary response: text/csv, Content-Disposition attachment; filename=heimdall-trade-blotter.csv",
    curlOverride: `curl -s -OJ "http://localhost:8000/api/live/blotter/export"`,
    fetchOverride: `const res = await fetch("http://localhost:8000/api/live/blotter/export");
if (!res.ok) throw new Error("Blotter export failed: HTTP " + res.status);
const blob = await res.blob();
const link = document.createElement("a");
link.href = URL.createObjectURL(blob);
link.download = "heimdall-trade-blotter.csv";
link.click();
URL.revokeObjectURL(link.href);`,
    notes: ["CSV columns: submission_timestamp, submission_id, portfolio_id, portfolio_name, net_liquidation_at_decision, symbol, side, quantity, price, market_value, order_id, order_status, filled, avg_fill_price, estimated_commission, estimated_slippage, estimated_cost, commission_source."],
  }),
  ep({
    method: "GET",
    path: "/live/portfolios/{portfolio_id}/risk",
    summary: "Ex-ante forecast risk for a portfolio's current target weights (deployed projects only).",
    tag: "under-construction",
    description:
      "Computes forward-looking risk from Norgate history only — no broker call. Returns one metrics row per available lookback window (1M/3M/6M/1Y): forecast volatility, benchmark volatility, tracking error, beta, VaR95 and CVaR95.",
    response: j({
      ok: true,
      target_weights: { "RY.ca": 0.14, "TD.ca": 0.12 },
      metrics: [
        {
          window: "6M",
          lookback_days: 126,
          observations: 126,
          forecast_volatility_annualized: 0.1312,
          benchmark_volatility_annualized: 0.1104,
          forecast_tracking_error_annualized: 0.0421,
          forecast_beta: 0.91,
          forecast_var_95: -0.0121,
          forecast_cvar_95: -0.0174,
        },
      ],
      error: null,
    }),
    notes: [LIVE_BLOCK_NOTE, "Unknown portfolio → `{ok: false, error: \"No saved portfolio with id ...\"}`."],
  }),
  ep({
    method: "GET",
    path: "/live/portfolios/{portfolio_id}/preview",
    summary: "Preview the paper rebalance trade list and cost estimate without touching the broker (deployed projects only).",
    tag: "under-construction",
    description:
      "Computes target weights fresh via the unified accounting signal path, diffs against current IBKR paper holdings and returns whole-share MOC / futures MKT instructions, turnover/exposure stats and estimated cost. Does not place orders.",
    requestQuery: "min_cash_pct=0.02&max_gross_leverage=1.0",
    response: j({
      ok: true,
      submitted: false,
      net_liquidation: 10021450.25,
      target_weights: { "RY.ca": 0.14, "TD.ca": 0.12 },
      trades: [
        {
          symbol: "RY.ca",
          side: "BUY",
          quantity: 100.0,
          current_qty: 800.0,
          target_qty: 900.0,
          current_weight: 0.1368,
          target_weight: 0.1402,
          order_type: "MOC",
          price: 171.42,
          market_value: 17142.0,
          estimated_commission: 1.0,
          estimated_slippage: 5.14,
          estimated_cost: 6.14,
          asset_class: "equity",
          multiplier: 1.0,
          commission_source: "formula",
        },
      ],
      stats: {
        turnover_dollars: 17142.0,
        gross_exposure_before: 0.96,
        net_exposure_before: 0.96,
        gross_exposure_after: 0.98,
        net_exposure_after: 0.98,
      },
      estimated_cost: 6.14,
      estimated_cost_bps: 3.58,
      rebalance_frequency: "daily",
      min_cash_pct: 0.02,
      max_gross_leverage: 1.0,
      signal_date: "2026-12-18",
      error: null,
    }),
    params: [
      { name: "portfolio_id", in: "path", type: "string", required: true, note: "Saved portfolio id." },
      { name: "min_cash_pct", in: "query", type: "number", note: "Optional override (0 ≤ x < 1). Defaults to the portfolio's / Settings value." },
      { name: "max_gross_leverage", in: "query", type: "number", note: "Optional override (0 < x ≤ 20)." },
    ],
    notes: [LIVE_BLOCK_NOTE, "Price data is required for every touched symbol; missing prices return `{ok: false, error: \"No recent price data for: ...\"}`."],
  }),
  ep({
    method: "POST",
    path: "/live/portfolios/{portfolio_id}/rebalance",
    summary: "Submit paper MOC/MKT orders for a saved portfolio (deployed projects only; recomputed fresh).",
    tag: "under-construction",
    description:
      "Computes target weights fresh, diffs against the live paper account and submits the resulting orders, then records the submission in the local blotter. `submitted: true` in the response means orders were sent. This endpoint is blocked for any portfolio linked to a non-deployed project.",
    requestQuery: "min_cash_pct=0.02&max_gross_leverage=1.0&idempotency_key=sub_2026-12-19",
    response: j({
      ok: true,
      submitted: true,
      net_liquidation: 10021450.25,
      target_weights: { "RY.ca": 0.14, "TD.ca": 0.12 },
      trades: [],
      stats: {
        turnover_dollars: 17142.0,
        gross_exposure_before: 0.96,
        net_exposure_before: 0.96,
        gross_exposure_after: 0.98,
        net_exposure_after: 0.98,
      },
      estimated_cost: 6.14,
      estimated_cost_bps: 3.58,
      rebalance_frequency: "daily",
      min_cash_pct: 0.02,
      max_gross_leverage: 1.0,
      signal_date: "2026-12-18",
      error: null,
    }),
    params: [
      { name: "portfolio_id", in: "path", type: "string", required: true, note: "Saved portfolio id." },
      { name: "min_cash_pct / max_gross_leverage", in: "query", type: "number", note: "Optional overrides, same bounds as preview." },
      { name: "idempotency_key", in: "query", type: "string", note: "Optional; repeat on retry so the blotter records the submission once." },
    ],
    notes: [
      LIVE_BLOCK_NOTE,
      "Broker-facing and order-placing: human-triggered only. Agents can never call this — the MCP equivalent only stages a pending action for human confirmation.",
      "Paper guard refuses live-money ports. `PaperGuardError` and broker/strategy errors return `{ok: false, error}` with no orders submitted.",
    ],
  }),
];

/* --------------------------------------------------------------------------------------------
 * ML model artifacts
 * ------------------------------------------------------------------------------------------ */

const ML_MODEL_SUMMARY = {
  id: "ml_6b5a4c3d2e1f",
  name: "tsx_momentum_ridge",
  description: "Cross-sectional 21-day Ridge model on 5/21/63-day momentum features, fit on Train.",
  model_type: "ridge",
  label_column: "forward_return_21d",
  feature_columns: ["mom_5", "mom_21", "mom_63", "vol_21", "ma_gap_21"],
  n_features: 5,
  metrics: { val_rank_ic: 0.041, val_hit_rate: 0.523 },
  created_at: "2026-12-19T14:18:44.112+00:00",
  updated_at: "2026-12-19T14:18:44.112+00:00",
};

const ML_MODEL_FULL = {
  ...ML_MODEL_SUMMARY,
  artifact: {
    model_type: "ridge",
    label_column: "forward_return_21d",
    feature_columns: ["mom_5", "mom_21", "mom_63", "vol_21", "ma_gap_21"],
    scaler: { mean: [0.0, 0.0, 0.0, 0.0, 0.0], scale: [1.0, 1.0, 1.0, 1.0, 1.0] },
    coefficients: [0.012, 0.021, 0.008, -0.004, 0.002],
    intercept: 0.001,
    hyperparameters: { alpha: 50.0 },
  },
};

export const ML_ENDPOINTS: EndpointDoc[] = [
  ep({
    method: "GET",
    path: "/ml-models",
    summary: "List saved ML model artifact summaries (no coefficient arrays).",
    description:
      "Saved models are plain-JSON artifacts created by `ml.save_model(...)` in Research Lab notebooks (no pickles or executable code). They are loaded read-only in notebooks, Strategy Console, OOS and live code via `ml.load_model(name_or_id)`.",
    response: j([ML_MODEL_SUMMARY]),
  }),
  ep({
    method: "GET",
    path: "/ml-models/{identifier}",
    summary: "Fetch one full ML model artifact by id or name, including its JSON state.",
    response: j(ML_MODEL_FULL),
    notes: ["404 `ML model artifact '<identifier>' not found` when missing. Lookup matches id or exact name."],
  }),
  ep({
    method: "DELETE",
    path: "/ml-models/{identifier}",
    summary: "Delete a saved ML model artifact by id or name.",
    response: j({ ok: true }),
    notes: [
      "There is no REST write endpoint for models — artifacts are created/overwritten in Research Lab notebook cells via `ml.save_model(name, model, description=..., metrics=..., overwrite=False)`.",
      "404 when missing.",
    ],
  }),
];

/* --------------------------------------------------------------------------------------------
 * Symbols, universes & data status
 * ------------------------------------------------------------------------------------------ */

export const MARKET_ENDPOINTS: EndpointDoc[] = [
  ep({
    method: "GET",
    path: "/symbols",
    summary: "Lightweight ticker typeahead over the live Norgate search.",
    requestQuery: "q=RY&limit=10",
    response: j({ symbols: ["RY.ca", "RY"] }),
    params: [
      { name: "q", in: "query", type: "string", note: "Prefix/substring query. Empty query returns `{\"symbols\": []}`." },
      { name: "limit", in: "query", type: "integer", note: "Default 20; clamped to 1..50." },
    ],
    notes: ["Never raises for vendor problems: returns `{symbols: []}` on error. Queries containing `/`, `\\` or `..` return an empty list."],
  }),
  ep({
    method: "GET",
    path: "/universes",
    summary: "Available index/watchlist universe names from NDU (with a static fallback list).",
    response: j({
      universes: [
        { index: "Dow Jones Industrial Average", available: true },
        { index: "Nasdaq 100", available: true },
        { index: "Russell 1000", available: true },
        { index: "Russell 2000", available: true },
        { index: "S&P 500", available: true },
        { index: "S&P TSX 60", available: true },
        { index: "S&P TSX Composite", available: true },
      ],
    }),
    notes: ["If NDU/watchlists cannot be listed, falls back to the known universe list; each option reports `available: true`."],
  }),
  ep({
    method: "GET",
    path: "/data-status",
    summary: "Quick NDU reachability check.",
    response: j({ ndu_connected: true }),
    notes: ["The top status bar polls NDU status; use `/data-status/ndu` for launch-mode details."],
  }),
  ep({
    method: "GET",
    path: "/data-status/ndu",
    summary: "NDU reachability plus how Heimdall would launch it when disconnected.",
    response: j({
      ndu_connected: true,
      launch_mode: "supervisor",
      auto_start_enabled: true,
      supervisor_configured: true,
    }),
    notes: ["`launch_mode` / `supervisor_configured` reflect the Windows host supervisor vs direct exe launch configuration."],
  }),
  ep({
    method: "POST",
    path: "/data-status/ndu/start",
    summary: "Launch Norgate Data Updater if not reachable and wait for its status endpoint.",
    description:
      "If NDU is already reachable this is a no-op; otherwise it launches NDU directly or through the Windows-host supervisor (Docker) and polls until its status endpoint answers.",
    response: j({
      ok: true,
      already_running: false,
      launched: true,
      connected: true,
      mode: "supervisor",
      message: "NDU launched and connected.",
      elapsed_seconds: 8.42,
    }),
    notes: ["In Docker the host supervisor on :38890 must be running (docker_up.ps1 starts it). Check `launch_mode` / `supervisor_configured` from GET /data-status/ndu when launch fails."],
  }),
  ep({
    method: "GET",
    path: "/data-coverage",
    summary: "Static compatibility shape — the app keeps no local market-data cache.",
    description:
      "Market data is fetched live per run from Norgate into memory and discarded. There is no price/membership coverage store to report, so this endpoint returns an empty compatibility object.",
    response: j({
      source: "norgate_live",
      prices: {
        symbol_count: 0,
        earliest_first_date: null,
        latest_last_date: null,
        symbols_with_errors: [],
      },
      membership: [],
      classifications: { synced: false, symbol_count: 0, synced_at: null },
    }),
  }),
];

/* --------------------------------------------------------------------------------------------
 * Agent REST endpoints
 * ------------------------------------------------------------------------------------------ */

const PENDING_ACTION_EXAMPLE = {
  id: PENDING_ACTION_ID,
  seq: 3,
  created_at: "2026-12-19T19:40:12.004+00:00",
  expires_at: "2026-12-20T19:40:12.004+00:00",
  status: "pending",
  claimed_at: null,
  portfolio_id: PORTFOLIO_ID,
  portfolio_name: "TSX 70/30 Layered Book",
  origin: "mcp",
  min_cash_pct: 0.02,
  max_gross_leverage: 1.0,
  net_liquidation: 10021450.25,
  target_weights: { "RY.ca": 0.14, "TD.ca": 0.12 },
  trades: [],
  stats: {
    turnover_dollars: 17142.0,
    gross_exposure_before: 0.96,
    net_exposure_before: 0.96,
    gross_exposure_after: 0.98,
    net_exposure_after: 0.98,
  },
  rebalance_frequency: "daily",
  estimated_cost: 6.14,
  estimated_cost_bps: 3.58,
  confirmed_at: null,
  cancelled_at: null,
  idempotency_key: "tsx-2026-12-19",
  result: null,
  expired: false,
};

export const AGENT_ENDPOINTS: EndpointDoc[] = [
  ep({
    method: "GET",
    path: "/agent/pending",
    summary: "List agent-staged rebalance previews awaiting a human, newest first, with an expired flag.",
    description:
      "The agent/MCP path can only *stage* a live rebalance (`preview_rebalance` writes a pending action). A human reviews it in Pending Confirmations and either confirms via `POST /agent/confirm` or dismisses it here or via `/agent/pending/{id}/cancel`.",
    response: j({ ok: true, pending_actions: [PENDING_ACTION_EXAMPLE], error: null }),
    notes: ["Pending actions expire after 24 hours; expired actions cannot be confirmed and must be re-previewed."],
  }),
  ep({
    method: "POST",
    path: "/agent/confirm",
    summary: "Human confirmation endpoint — executes a staged paper rebalance exactly once, recomputed fresh.",
    tag: "under-construction",
    description:
      "The race-safe human click: atomically claims the pending action (pending → confirming) before submitting, recomputes target weights and the trade list against the account's *current* state, then submits paper orders and records the blotter entry. A confirmed action can never be re-executed; a failed submission is released back to pending with a warning to check the blotter before retrying. Like every live path, it rejects portfolios linked to non-deployed projects.",
    requestBody: j({ pending_action_id: PENDING_ACTION_ID }),
    response: j({
      ok: true,
      submitted: true,
      net_liquidation: 10021450.25,
      target_weights: { "RY.ca": 0.14, "TD.ca": 0.12 },
      trades: [],
      stats: {
        turnover_dollars: 17142.0,
        gross_exposure_before: 0.96,
        net_exposure_before: 0.96,
        gross_exposure_after: 0.98,
        net_exposure_after: 0.98,
      },
      estimated_cost: 6.14,
      estimated_cost_bps: 3.58,
      rebalance_frequency: "daily",
      min_cash_pct: 0.02,
      max_gross_leverage: 1.0,
      signal_date: "2026-12-18",
      error: null,
      pending_action_id: PENDING_ACTION_ID,
      pending_status: "confirmed",
    }),
    notes: [
      LIVE_BLOCK_NOTE,
      "Unknown id, already-claimed/confirmed/cancelled or expired actions return `{ok: false, error, pending_action_id, pending_status}`.",
      "If submission fails the action is released for retry (`pending_status: \"pending\"`); check blotter / orders before confirming again in case legs were partially placed.",
    ],
  }),
  ep({
    method: "POST",
    path: "/agent/pending/{action_id}/cancel",
    summary: "Dismiss a staged action without trading anything.",
    response: j({ ok: true, cancelled: true, error: null }),
    notes: [
      "Only `pending` actions can be cancelled; in-flight (`confirming`) or already confirmed actions return `{ok: false, error}`.",
      "Unknown id → `{ok: false, error: \"No pending action with id ...\"}`.",
    ],
  }),
  ep({
    method: "POST",
    path: "/agent/chat",
    summary: "In-app /assistant tool-calling loop backed by an OpenAI-compatible chat provider.",
    description:
      "Runs the agent loop (max 8 tool rounds) against the same MCP tool registries, gated by the same `HEIMDALL_MCP_ENABLE_WRITE_TOOLS` / `HEIMDALL_MCP_ENABLE_LIVE_TOOLS` flags. One run at a time. Returns `{ok, message, trace, messages}`; each trace entry previews a tool call and truncated result. No tool can place orders.",
    requestBody: j({
      messages: [{ role: "user", content: "Summarize my TSX Momentum strategy and list the project's locked splits." }],
    }),
    response: j({
      ok: true,
      message: "The strategy ranks index members by 120-day price momentum and equal-weights the top 15...",
      trace: [{ tool: "list_projects", args: {}, result: "{\"projects\": [{\"id\": \"a1b2c3d4e5f6\", ..." }],
      messages: [
        { role: "user", content: "Summarize my TSX Momentum strategy and list the project's locked splits." },
        { role: "assistant", content: "The strategy ranks index members by 120-day price momentum and equal-weights the top 15..." },
      ],
    }),
    params: [
      { name: "messages", in: "body", type: "{role, content}[]", required: true, note: "Conversation so far; at least one user message. Each call re-runs the loop, so send the full history each turn and append the returned `message`." },
    ],
    notes: [
      "If the provider is not configured (Settings fields or `HEIMDALL_AGENT_*` env) returns `{ok: false, error: \"Assistant is not configured ...\"}`; concurrent runs return `{ok: false, error: \"Another assistant run is already in progress ...\"}`.",
      "The system prompt forbids agents from claiming orders were placed; live tools stop at staging a pending action.",
    ],
  }),
];

export { EXECUTION_CAPACITY_EXAMPLE, OPTIMIZATION_DIAGNOSTICS_EXAMPLE };
