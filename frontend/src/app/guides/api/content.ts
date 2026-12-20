/* Guide structure, workflows, troubleshooting, MCP catalog and end-to-end runbook. */

import type { EndpointDoc, EndpointSection, SectionMeta, SnippetPair } from "./types";
import { QUICKSTART_ENDPOINTS, PROJECTS_ENDPOINTS, RESEARCH_ENDPOINTS, LIBRARY_ENDPOINTS } from "./endpoints-core";
import { ACCOUNTING_ENDPOINTS, LIVE_ENDPOINTS, ML_ENDPOINTS, MARKET_ENDPOINTS, AGENT_ENDPOINTS } from "./endpoints-more";
import { OPTIMIZATION_DIAGNOSTICS_EXAMPLE, SPLITS } from "./fixtures";
import { j } from "./types";

export const SECTION_METAS: SectionMeta[] = [
  {
    id: "quickstart",
    eyebrow: "01 · Getting started",
    title: "Quickstart, settings & response conventions",
    summary:
      "Confirm the backend is up, understand the JSON and error envelope, and read or replace the single global EngineSettings object that powers every accounting and live run.",
    workflows: [
      {
        title: "How a request flows",
        tone: "var(--series-1)",
        steps: [
          { title: "Client", detail: "Browser UI (`NEXT_PUBLIC_API_URL`), script, or agent calls `http://localhost:8000/api/...`." },
          { title: "FastAPI route", detail: "Pydantic validates the body (422 on malformed input); handlers are plain synchronous functions." },
          { title: "Guardrails", detail: "Project/split-stage rules, freeze locks and OOS validation run before any compute or write." },
          { title: "Engine / store", detail: "Norgate is fetched into memory per run; app-owned state is persisted atomically under `backend/data/`." },
          { title: "Response", detail: "JSON envelope (`ok` + `error` for compute routes, plain objects/lists for CRUD) or a binary export." },
        ],
      },
      {
        title: "Async job pattern (backtests, portfolio runs, optimization)",
        tone: "var(--series-6)",
        steps: [
          { title: "1 · Start", detail: "POST `/accounting/{backtest|portfolio|optimize}/start` with the same body as the sync endpoint → `{\"job_id\": \"...\"}`." },
          { title: "2 · Poll", detail: "GET `/accounting/jobs/{job_id}` every ~1s; read `status`, `completed`/`total` and `phase`." },
          { title: "3 · Check result", detail: "When `status` is `done`, read `result`. Workflow/OOS errors are `result.ok == false` + `result.error` even though the job finished." },
          { title: "4 · Read artifacts", detail: "Use `result.run_id` with `/accounting/runs/{run_id}` and the holdings, ledger, events, trades and export routes." },
        ],
        footnote:
          "Jobs are in-memory (TTL ~30 min), time out at 15 minutes, and are limited by `HEIMDALL_MAX_CONCURRENT_JOBS` (default 2). Each successful run replaces the previous latest run.",
      },
    ],
  },
  {
    id: "projects",
    eyebrow: "02 · Projects & lifecycle",
    title: "Projects, immutable dates & lifecycle locks",
    summary:
      "A project links research, strategies, portfolios and the one-time OOS test. Dates are locked at creation and the lifecycle only moves forward: building → frozen → deployed. Every transition is irreversible.",
    workflows: [
      {
        title: "Lifecycle & what each status allows",
        tone: "var(--status-warning)",
        steps: [
          { title: "building", detail: "Editable brief, links and artifacts; Train/Validation accounting runs and capped research only. Deletable. Freeze unlocks one-time OOS." },
          { title: "frozen", detail: "Project + linked notebooks/strategies/portfolios locked against edits (409). Project workspace can still be deleted; linked artifacts remain. Only the one-time OOS route is runnable." },
          { title: "deployed", detail: "Recorded after OOS via `POST /projects/{id}/deploy`; immutable/deploy-only. Live deployment UI is under construction; only deployed projects are eligible for paper endpoints." },
        ],
        footnote:
          "There is no unfreeze, OOS reset or date-change endpoint. Freeze requires ≥1 linked alpha strategy, exactly 1 linked beta strategy, and a linked layered portfolio with alpha + beta sleeves and non-zero total weight.",
      },
    ],
  },
  {
    id: "research",
    eyebrow: "03 · Research Lab",
    title: "Research Lab: search, explorer, notebooks & kernel execution",
    summary:
      "Live Norgate search and explorer snapshots, plus a Jupyter-like in-memory Python kernel exposed through `/research/execute`. Nothing from the vendor is written to disk; only our own notebook documents are saved.",
  },
  {
    id: "libraries",
    eyebrow: "04 · Libraries",
    title: "Strategy & portfolio libraries",
    summary:
      "The durable, reusable artifacts: saved strategies (`/strategy-library`) with alpha/beta roles, and saved layered portfolios (`/portfolio-library`) with sleeves, weights and benchmarks.",
  },
  {
    id: "accounting",
    eyebrow: "05 · Accounting engine",
    title: "Accounting: ledger backtests, portfolios, walk-forward optimization & runs",
    summary:
      "The authoritative whole-share / integer-contract engine with a double-entry ledger. Single-strategy backtests, blended sleeve portfolios and walk-forward sleeve allocation optimization all return the same result envelope and persist one latest run for holdings, ledger, events, trades and exports.",
  },
  {
    id: "live",
    eyebrow: "06 · Live Paper",
    title: "Live Paper (IBKR paper account) — under construction",
    summary:
      "Paper-only broker reads, blotter, reconciliation and portfolio preview/rebalance. Live deployment is under construction: portfolio actions (risk, preview, rebalance) and agent confirmations are blocked for any portfolio linked to a project that is not deployed.",
  },
  {
    id: "ml-models",
    eyebrow: "07 · ML artifacts",
    title: "Saved ML model artifacts",
    summary:
      "Read and delete plain-JSON model artifacts produced by `ml.save_model(...)` in Research Lab notebooks. No pickle or executable code is stored, and there is no REST write endpoint for models.",
  },
  {
    id: "market-data",
    eyebrow: "08 · Market data",
    title: "Symbols, universes, NDU status & data coverage",
    summary:
      "Platform helpers for typeahead, universe pickers and data-source health. Market data is fetched per run from Norgate in memory — there is no local market-data store to sync or query.",
  },
  {
    id: "agent-mcp",
    eyebrow: "09 · Automation",
    title: "Agent REST endpoints & MCP server",
    summary:
      "Human-in-the-loop confirmation endpoints for agent-staged live previews, the in-app assistant chat loop, and the MCP tool catalog (stdio by default; opt-in token-gated HTTP; write/live tools gated by env flags).",
  },
  {
    id: "errors",
    eyebrow: "10 · Help",
    title: "Common errors & troubleshooting",
    summary:
      "The failure modes you will hit most often: locked projects (409 on edits), OOS gates, job polling, split-window mismatches, validation-optimization requirements and Live Paper's under-construction guard.",
  },
  {
    id: "e2e",
    eyebrow: "11 · Runbook",
    title: "Worked end-to-end project workflow",
    summary:
      "A complete runnable sequence: create a project with locked splits → save and execute Research Lab cells → save alpha/beta strategies → run a Train accounting backtest job → save the layered portfolio and run Validation optimization → freeze → run the one-time OOS test (fixed layers or walk-forward optimize) → inspect and export.",
  },
];

const ENDPOINTS_BY_SECTION: Record<string, EndpointDoc[]> = {
  quickstart: QUICKSTART_ENDPOINTS,
  projects: PROJECTS_ENDPOINTS,
  research: RESEARCH_ENDPOINTS,
  libraries: LIBRARY_ENDPOINTS,
  accounting: ACCOUNTING_ENDPOINTS,
  live: LIVE_ENDPOINTS,
  "ml-models": ML_ENDPOINTS,
  "market-data": MARKET_ENDPOINTS,
  "agent-mcp": AGENT_ENDPOINTS,
  errors: [],
  e2e: [],
};

export const SECTIONS: EndpointSection[] = SECTION_METAS.map((meta) => ({
  ...meta,
  endpoints: ENDPOINTS_BY_SECTION[meta.id] ?? [],
}));

export const ALL_ENDPOINTS: EndpointDoc[] = SECTIONS.flatMap((section) => section.endpoints);
export const TOTAL_ENDPOINTS = ALL_ENDPOINTS.length;

/* --------------------------------------------------------------------------------------------
 * Conventions, gate matrix & error-shape data
 * ------------------------------------------------------------------------------------------ */

export const HERO_CONVENTIONS: { title: string; tone: string; body: string }[] = [
  {
    title: "Base URL & auth",
    tone: "var(--series-1)",
    body:
      "Local backend: http://localhost:8000/api. Swagger UI at http://localhost:8000/docs. No auth header on localhost REST — Heimdall is a single-operator local tool; MCP HTTP (/mcp) is the only token-gated surface.",
  },
  {
    title: "JSON request / response",
    tone: "var(--series-1)",
    body:
      "Send Content-Type: application/json; responses are JSON unless an export route returns a binary zip/xlsx/pdf/csv. Dates are ISO YYYY-MM-DD, timestamps UTC ISO-8601, rates and weights are decimals (10% = 0.10), bps fields are basis points.",
  },
  {
    title: "Error shape",
    tone: "var(--status-warning)",
    body:
      "CRUD/HTTP errors use status codes + {\"detail\": \"...\"} (404, 409, 403, 422, 503). Compute routes return HTTP 200 with {\"ok\": false, \"error\": \"...\"}; always check ok. Malformed JSON/fields return FastAPI 422 with a detail array.",
  },
  {
    title: "Async jobs",
    tone: "var(--series-6)",
    body:
      "POST /accounting/{backtest|portfolio|optimize}/start returns {\"job_id\"} immediately. Poll GET /accounting/jobs/{job_id} until status is done/error, then check job.result.ok and use job.result.run_id. Sync counterparts exist for runs and portfolio; optimization is start-job only.",
  },
  {
    title: "Project scope: project_id + split_stage",
    tone: "var(--series-2)",
    body:
      "Optional project_id + split_stage (train|validation|oos) ties a run to a project. When split_stage is set, start/end must exactly equal that split's window {start, end}. Library saves do not auto-link over REST — PUT /projects/{id} with notebook_ids / strategy_ids / portfolio_ids.",
  },
  {
    title: "OOS lock & frozen forever",
    tone: "var(--status-critical)",
    body:
      "OOS data is hidden and rejected everywhere while building and while frozen before OOS is recorded: research data is capped at Validation end (403 / PermissionError) and accounting rejects windows touching OOS. After freeze one one-time OOS route may run on the saved linked layered portfolio; the first success locks the project forever. No unfreeze or reset exists.",
  },
];

export const HTTP_STATUS_CASES: { status: string; when: string; shape: string; tone: string }[] = [
  {
    status: "200 + ok:false",
    when: "Strategy/engine failure, OOS gate, frozen-project run rejection, broker error, expired pending action.",
    shape: "{ \"ok\": false, \"error\": \"human-readable reason\", ... }",
    tone: "var(--status-warning)",
  },
  {
    status: "400",
    when: "Freeze/deploy checklist not satisfied, invalid export build state, invalid research symbol/date inputs.",
    shape: "{ \"detail\": \"Freeze requires exactly one linked beta fund/strategy (found 0)...\" }",
    tone: "var(--status-serious)",
  },
  {
    status: "403",
    when: "Research explorer date beyond the project's data cap (OOS locked).",
    shape: "{ \"detail\": \"end 2026-08-01 is beyond the current project data limit 2026-07-21: OOS data is locked...\" }",
    tone: "var(--status-serious)",
  },
  {
    status: "404",
    when: "Unknown project/strategy/portfolio/notebook/run/job/book/model id, or no accounting books yet.",
    shape: "{ \"detail\": \"Project not found\" } / \"unknown job '...'\"",
    tone: "var(--status-warning)",
  },
  {
    status: "409",
    when: "Date change on PUT /projects/{id}; edits/deletes of linked notebooks/strategies/portfolios belonging to frozen/deployed projects.",
    shape: "{ \"detail\": \"Project dates are set at creation and cannot be changed afterwards.\" }",
    tone: "var(--status-critical)",
  },
  {
    status: "422",
    when: "Malformed JSON or schema/validator failure (both or neither symbols/universe_index, start ≥ end, bad split_stage, non-contiguous splits, bad format/template query).",
    shape: "{ \"detail\": [ { \"loc\": [\"body\", \"symbols\"], \"msg\": \"...\", \"type\": \"...\" } ] }",
    tone: "var(--status-warning)",
  },
  {
    status: "503",
    when: "Research endpoints when NDU/vendor calls fail (accounting returns ok:false instead; capabilities returns connected:false).",
    shape: "{ \"detail\": \"Norgate Data Updater not reachable...\" }",
    tone: "var(--status-serious)",
  },
];

export const OOS_GATE_MATRIX: {
  status: string;
  train: string;
  validation: string;
  customBeforeOos: string;
  customIntoTouchingOos: string;
  portfolioOos: string;
  optimizeOos: string;
}[] = [
  {
    status: "building",
    train: "Allowed",
    validation: "Allowed (optimize records Validation metadata)",
    customBeforeOos: "Allowed (end ≤ validation.end)",
    customIntoTouchingOos: "Rejected — OOS locked until frozen",
    portfolioOos: "Rejected — OOS locked until frozen",
    optimizeOos: "Rejected — OOS locked until frozen",
  },
  {
    status: "frozen, oos_evaluated = false",
    train: "Rejected — deploy-only",
    validation: "Rejected — deploy-only",
    customBeforeOos: "Rejected — deploy-only",
    customIntoTouchingOos: "Rejected — only one-time OOS route",
    portfolioOos: "One-time allowed — fixed layers on saved linked layered portfolio",
    optimizeOos: "One-time allowed — requires recorded Validation optimization + exact matching mode/TE/frequency",
  },
  {
    status: "frozen, oos_evaluated = true",
    train: "Rejected — deploy-only",
    validation: "Rejected — deploy-only",
    customBeforeOos: "Rejected — deploy-only",
    customIntoTouchingOos: "Rejected — deploy-only",
    portfolioOos: "Rejected — one-time OOS already evaluated",
    optimizeOos: "Rejected — one-time OOS already evaluated",
  },
  {
    status: "deployed",
    train: "Rejected — deploy-only",
    validation: "Rejected — deploy-only",
    customBeforeOos: "Rejected — deploy-only",
    customIntoTouchingOos: "Rejected — deploy-only",
    portfolioOos: "Rejected — one-time OOS already evaluated",
    optimizeOos: "Rejected — one-time OOS already evaluated",
  },
];

export const ACCOUNTING_RUN_TABS: { tab: string; source: string; detail: string }[] = [
  {
    tab: "Summary",
    source: "Inline result + GET /accounting/runs/{run_id}",
    detail:
      "`summary` KPIs (annualized return/vol, Sharpe/Sortino/Calmar/Omega, max drawdown + duration, Ulcer, historical VaR/CVaR, skew/kurtosis, trading days, fills/rejected/residuals), `benchmark.comparison` (IR, TE, active return, beta, Jensen alpha, capture ratios, correlation/R², hit rate), `pnl_attribution` + trial balance reconciliation, `cost_totals`, `diagnostics.execution_capacity` and `rejected_by_reason`.",
  },
  {
    tab: "Daily Holdings",
    source: "GET /accounting/runs/{run_id}/holdings?date=YYYY-MM-DD",
    detail:
      "Positions (symbol, asset_class, side, quantity, currency, price_local, fx_rate, market_value_local/base, weight, carrying_base), cash by currency (`operating_cash`, `parked_cash`, `restricted_cash`, `futures_margin_cash`, `free_cash`, `total_cash`), `cash_subaccounts` rows, and the date's exposure/margin row. Invalid date defaults to the latest available date.",
  },
  {
    tab: "Events",
    source: "GET /accounting/runs/{run_id}/events",
    detail:
      "Dividends (long/short), splits, short sales/covers, collateral pledge/release, futures rolls and roll-skips, variation margin, delisting liquidation, index-removal forced exits, consolidated daily margin borrow/repayment summaries.",
  },
  {
    tab: "Ledger",
    source: "GET /accounting/runs/{run_id}/ledger?date_from=&date_to=&account=&page=&page_size=",
    detail:
      "Paginated double-entry journal entries with debit/credit postings (`account`, `amount`, `currency`, `base_amount`, `fx_rate`) plus the full `accounts` list. Filter by account prefix (e.g. `asset:cash`, `expense:`) and date range.",
  },
  {
    tab: "Trades",
    source: "GET /accounting/runs/{run_id}/trades",
    detail:
      "Fills (date, symbol, side, quantity, close_price, fill_price, notional_local, commission_local, currency, participation, total_bps, asset_class, order_reason) and Rejected Orders (requested_quantity, reason, target_weight).",
  },
];

export const EXPORT_FORMATS: { format: string; template: string; filename: string; mediaType: string; contents: string }[] = [
  { format: "csv", template: "—", filename: "heimdall_<run_id>.zip", mediaType: "application/zip", contents: "CSV zip: summary, nav, returns, exposure, holdings, cash_history, events, fills, rejected, ledger, trial_balance, benchmark (when present)." },
  { format: "excel", template: "—", filename: "heimdall_<run_id>.xlsx", mediaType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", contents: "Multi-sheet Excel workbook of the same run tables." },
  { format: "pdf", template: "board_review", filename: "heimdall_<run_id>_board_review.pdf", mediaType: "application/pdf", contents: "Default. Full 10-page Board / Investment Committee review: Executive Summary, Performance, Returns & Calendar, Risk & Exposure, Holdings, Cash/Collateral & Financing, Trading/Costs, Methodology & Accounting Assumptions, Key Risks/Governance, Important Information." },
  { format: "pdf", template: "ic_pack", filename: "heimdall_<run_id>_ic_pack.pdf", mediaType: "application/pdf", contents: "Condensed 4-page pack: Executive Summary, Performance & Returns, Portfolio/Cash & Costs, Risks/Governance/Important Information." },
  { format: "pdf", template: "fact_sheet", filename: "heimdall_<run_id>_fact_sheet.pdf", mediaType: "application/pdf", contents: "Dense 1-page Investor/LP fact sheet: performance table, growth/calendar charts, key facts, exposure snapshot, top exposures, risk snapshot, monthly heatmap, metric strip, disclosures." },
];

export const RESEARCH_RESULT_TYPES: { type: string; shape: string }[] = [
  { type: "none", shape: "{ok, stdout, error, result_type: \"none\", result: null}" },
  { type: "text / value", shape: "{result_type: \"text\" | \"value\", result: string | number | boolean}" },
  { type: "json", shape: "{result_type: \"json\", result: object | array}" },
  { type: "table", shape: "{result_type: \"table\", table: {columns, rows, row_count}, truncated: boolean, result: null} — first 200 rows, truncated=true when more" },
  { type: "chart", shape: "{result_type: \"chart\", chart: {__chart__: true, title, kind, series: [{name, points: [{date, value}]}]}, result: null}" },
];

export const WALK_FORWARD_DIAGNOSTIC_FIELDS: { field: string; meaning: string }[] = [
  { field: "optimize_mode / execution_timing", meaning: "`target_te` or `risk_aversion`; timing is `signal day T close -> T+1 close`." },
  { field: "target_tracking_error / ex_ante_tracking_error / _avg / _max", meaning: "Requested target (decimal) and forecast ex-ante TE at the latest / average / max across allocation decisions." },
  { field: "te_basis / benchmark_symbol", meaning: "`benchmark_tracking_error` when a common index total-return benchmark covariance was used, else `portfolio_volatility` (vol budget fallback). On the first decision it is the seeded basis." },
  { field: "dynamic_allocation / rebalance_count", meaning: "True when a walk-forward weight history exists; number of allocation decision records." },
  { field: "initial_sleeve_weights / average_sleeve_weights / final_sleeve_weights / solved_sleeve_weights", meaning: "Seeded (saved weights clipped to bounds & gross cap), mean over decisions, final applied, and solver's final weights." },
  { field: "estimation_start / estimation_end", meaning: "Effective simulation start (warmup-adjusted) and requested end used for the run's diagnostics." },
  { field: "weight_history[]", meaning: "Per decision: `decision_date`, `execution_date`, `weights`, `weight_changes`, `ex_ante_tracking_error`, `target_tracking_error`, `te_basis`, `expected_return_annualized`, `expected_volatility_annualized`, `estimation_start`, `estimation_end`, `estimation_observations`, `benchmark_symbol`, `reason` (`initial_weights` | `solved` | `fallback_previous_weights`). Returns strictly before `decision_date` only." },
  { field: "sleeve_metrics[name]", meaning: "`final_nav`, `total_return`, `annualized_return`, `annualized_vol`, `sharpe`, `information_ratio`, `active_return_annualized`, `active_risk_annualized`, `weight_latest/avg/min/max`, approximate fundamental-law `information_coefficient`, `breadth`, `effective_breadth`, `implied_information_ratio`." },
  { field: "ex_post_tracking_error / ex_post_benchmark_symbol", meaning: "Realized TE vs the attached index benchmark from the blended simulation (target_te only); expected vs realized can differ." },
];

/* --------------------------------------------------------------------------------------------
 * Troubleshooting
 * ------------------------------------------------------------------------------------------ */

export type TroubleshootingCase = {
  id: string;
  symptom: string;
  code: string;
  tone: string;
  cause: string;
  fix: string[];
};

export const TROUBLESHOOTING: TroubleshootingCase[] = [
  {
    id: "locked-project-409",
    symptom: "409 on project update, or on editing/deleting a linked notebook, strategy or portfolio",
    code: "409",
    tone: "var(--status-critical)",
    cause:
      "The project is frozen or deployed, so the project brief, links and every linked artifact are immutable forever. PUT /projects/{id} returns `Project is frozen and immutable; it is deploy-only.` Linked artifact routes return `Strategy/Portfolio/Notebook belongs to a frozen project and cannot be modified/deleted.` Deleting the project workspace itself via DELETE /projects/{id} is still allowed; linked artifacts are preserved and stop being locked once no frozen project references them.",
    fix: [
      "Read-only analysis still works: GET the project, library items, run results and exports.",
      "To iterate on a new idea, create a new project (dates are locked per project) and save new unlinked artifacts.",
      "Freeze is irreversible — call POST /projects/{id}/freeze only after reviewing the freeze checklist and running your Train/Validation work.",
    ],
  },
  {
    id: "project-dates-locked",
    symptom: "409 when PUT /projects/{id} includes start, end or splits",
    code: "409",
    tone: "var(--status-warning)",
    cause:
      "Dates are fixed at creation. Any PUT body containing `start`, `end` or `splits` raises ProjectDateLockedError → 409 `Project dates are set at creation and cannot be changed afterwards.`",
    fix: [
      "Omit `start`, `end` and `splits` from PUT bodies — even if the values are unchanged.",
      "If the date framework is wrong, create a new project with the intended splits (or auto 60/20/20 split from start/end).",
    ],
  },
  {
    id: "oos-locked",
    symptom: "Accounting returns ok:false \"OOS data is locked until the project is frozen...\" or research returns 403 / PermissionError",
    code: "403 / ok:false",
    tone: "var(--status-warning)",
    cause:
      "While building — and while frozen before the one-time OOS test is recorded — OOS data is hidden everywhere: accounting requests with project_id touching start/end on or after splits.oos.start are rejected; research explorer calls beyond Validation end return 403; notebook data.* loads at/after OOS start raise PermissionError. Single-strategy OOS is always rejected.",
    fix: [
      "Use train or validation split windows (or custom dates ending on or before splits.validation.end) with project_id + split_stage.",
      "For research, pass project_id so the cap is explicit, and stay within Validation end.",
      "Finish layering, freeze the project, then run the one-time OOS route on the saved linked layered portfolio: `/accounting/portfolio/start` fixed layers or `/accounting/optimize/start` walk-forward if a Validation optimization was recorded.",
    ],
  },
  {
    id: "split-window",
    symptom: "ok:false \"Requested dates ... do not match project validation window ...\" or 422 on splits",
    code: "ok:false / 422",
    tone: "var(--status-warning)",
    cause:
      "When `split_stage` is supplied, request `start`/`end` must match the project's split window exactly (inclusive ISO dates). Project splits themselves must be contiguous: validation.start = train.end + 1 day; oos.start = validation.end + 1 day. Auto-split uses 60/20/20 calendar-day ratios.",
    fix: [
      "Read `splits` from GET /projects/{id} and send `splits.<stage>.start` and `.end` verbatim.",
      "`split_stage` requires `project_id`; without project_id omit both for an unconstrained run.",
      "When creating a project, either supply contiguous splits or only start/end (auto-split), or omit both for defaults 2025-06-02..2026-12-15.",
    ],
  },
  {
    id: "frozen-forever",
    symptom: "409 editing/deleting linked artifacts, or trying to reset OOS / unfreeze",
    code: "409",
    tone: "var(--status-critical)",
    cause:
      "Frozen and deployed projects are locked against edits/deletes of linked artifacts forever, and there is no unfreeze, OOS reset, or deploy-undo endpoint; once OOS is recorded it is one-time and immutable. DELETE /projects/{id} still works for the project workspace itself.",
    fix: [
      "DELETE /projects/{id} works for any lifecycle status; linked notebooks, strategies and portfolios are preserved (and become editable again if no other frozen project locks them).",
      "Check the project's status and oos_evaluated fields via GET /projects/{id} before attempting lifecycle actions.",
      "Treat freeze and the one-time OOS run as final; duplicate the research in a new project if you need to iterate.",
    ],
  },
  {
    id: "freeze-400",
    symptom: "400 from POST /projects/{id}/freeze",
    code: "400",
    tone: "var(--status-warning)",
    cause:
      "Freeze validates the layered setup: at least one linked alpha strategy, exactly one linked beta strategy, and at least one linked portfolio with alpha + beta sleeves and non-zero total weight. Missing links, wrong layer counts, or freezing a non-building project return 400 with the exact reason.",
    fix: [
      "Tag exactly one linked strategy with layer_type \"beta\" and the rest \"alpha\"; link them with PUT /projects/{id} strategy_ids.",
      "Save a layered portfolio (`POST /portfolio-library`) containing alpha and beta sleeves with weights not all zero, then link it via portfolio_ids.",
      "Confirm with GET /projects/{id} that status is building before trying again; already frozen/deployed cannot be frozen again.",
    ],
  },
  {
    id: "job-polling",
    symptom: "404 unknown job, job stuck at running, timeout after 15 minutes, or result.ok false",
    code: "job",
    tone: "var(--series-6)",
    cause:
      "Accounting jobs live in an in-memory map with ~30-minute TTL; a backend restart clears them. Running jobs queue behind HEIMDALL_MAX_CONCURRENT_JOBS (default 2). Jobs exceeding 15 minutes are marked status error with a timeout message (underlying thread is not forcibly killed). Separately, workflow/OOS/validation errors finish as status done with result.ok false + result.error.",
    fix: [
      "Poll GET /accounting/jobs/{job_id} every ~1s; stop when status is done or error, then always check `result.ok`.",
      "On 404, resubmit the same request body to the `/start` route and use the new job_id.",
      "Read `phase`, `completed`/`total` for progress; if queued, wait for the running job to finish rather than spamming submissions.",
      "For sync debugging of a single strategy, use POST /accounting/backtest/run with a small window, or check the error string in result.error.",
    ],
  },
  {
    id: "oos-optimize-validation",
    symptom: "OOS optimization rejected: no Validation optimization / recorded mode, target TE or allocation frequency mismatch",
    code: "ok:false",
    tone: "var(--status-warning)",
    cause:
      "The optimized OOS route is only unlocked by a completed Validation optimize run recorded on the project while building (`project_id` + `split_stage: \"validation\"`). The OOS request's optimize_mode, target_tracking_error and allocation_rebalance_frequency must exactly match the recorded values.",
    fix: [
      "While building, POST /accounting/optimize/start with split_stage \"validation\" and exact Validation dates; check GET /projects/{id} shows validation_optimization_run_id/mode/target/frequency.",
      "After freeze, resend the same sleeves/optimize settings with split_stage \"oos\" and exact OOS dates.",
      "Or skip optimization and run fixed-layer OOS via POST /accounting/portfolio/start with split_stage \"oos\" (no Validation record required, risk optimization ignored).",
    ],
  },
  {
    id: "sleeve-signature",
    symptom: "OOS rejected: \"OOS test must run on the project's saved layered portfolio (alpha + beta sleeves)...\"",
    code: "ok:false",
    tone: "var(--status-warning)",
    cause:
      "Accounting requests do not reference portfolio ids; the backend matches request sleeves against linked saved portfolios by signature: sorted (name, code, rounded weight, symbols, universe_index), and requires a linked portfolio with both alpha and beta layer_type sleeves.",
    fix: [
      "Build the OOS request `sleeves` array directly from the linked saved portfolio's sleeves (same names, code, weights, universe/index) — omit UI-only layer tags changes; weights must match exactly.",
      "Save a layered portfolio containing at least one alpha and one beta sleeve and link it via PUT /projects/{id} portfolio_ids.",
      "Use POST /accounting/portfolio/start for fixed-layer OOS; single-strategy `/accounting/backtest/*` is never allowed for OOS.",
    ],
  },
  {
    id: "live-under-construction",
    symptom: "Live risk/preview/rebalance returns ok:false \"Live deployment is under construction...\"",
    code: "Live Paper",
    tone: "var(--status-warning)",
    cause:
      "Live Paper portfolio actions (GET /live/portfolios/{id}/risk, /preview, POST /rebalance) and POST /agent/confirm reject any portfolio linked to a project whose status is not deployed. Live deployment is under construction, and Project Home does not offer a deploy button.",
    fix: [
      "Use accounting backtests/optimization for research; Live & MCP live reads (account, orders, blotter, reconciliation) remain available for inspection.",
      "Check GET /projects/{id} status and portfolio_ids: a portfolio linked to a building or frozen project is blocked with no orders submitted.",
      "Only an explicitly deployed project's portfolio is eligible for paper endpoints; the broker guard accepts paper ports only (4002/7497/4004). Never expect live-money routing.",
    ],
  },
  {
    id: "live-422-request",
    symptom: "422 Unprocessable Entity on an accounting/library/project request",
    code: "422",
    tone: "var(--status-warning)",
    cause:
      "FastAPI/Pydantic validation failed before handler logic ran: e.g. both or neither of symbols/universe_index, start not before end, lookback_days out of 0..3650, bad rebalance_frequency/split_stage/optimize_mode, non-contiguous splits, malformed JSON, or bad export format/template query pattern.",
    fix: [
      "Read `detail[0].loc` and `detail[0].msg` in the response — it names the exact field and constraint.",
      "Ensure each strategy/sleeve has exactly one universe source (`symbols` non-empty OR `universe_index`).",
      "Check query enum values: format=csv|excel|pdf, template=board_review|ic_pack|fact_sheet, optimize_mode=target_te|risk_aversion.",
    ],
  },
  {
    id: "run-404",
    symptom: "404 unknown run for an older run_id",
    code: "404",
    tone: "var(--status-warning)",
    cause:
      "Only the latest accounting run is persisted. Each successful backtest/portfolio/optimize run replaces the previous run record and all holdings/ledger/events/trades artifacts (no run-history archive).",
    fix: [
      "Use `result.run_id` from the most recent completed job/run response and export or copy artifacts you need before starting another run.",
      "Re-run the saved strategy/portfolio to reproduce results (saved strategies and portfolios are the durable library).",
    ],
  },
  {
    id: "ndu-offline",
    symptom: "503 from research endpoints, symbols empty, or accounting returns ok:false about Norgate/NDU",
    code: "503 / ok:false",
    tone: "var(--status-serious)",
    cause:
      "The local Norgate Data Updater is unreachable, or the vendor call failed (entitlement/data error). Research routes return 503 with detail; /symbols returns empty; /universes falls back to a static list; accounting returns ok:false.",
    fix: [
      "Check GET /data-status/ndu (or GET /data-status). If disconnected, POST /data-status/ndu/start and poll until ndu_connected is true.",
      "In Docker ensure the host NDU supervisor on :38890 is running (docker_up.ps1 starts it); check `supervisor_configured` and `launch_mode`.",
      "Verify the subscription/window with GET /research/search and GET /research/symbols/{symbol} before starting large accounting runs.",
    ],
  },
];

/* --------------------------------------------------------------------------------------------
 * MCP catalog (active tools only)
 * ------------------------------------------------------------------------------------------ */

export const MCP_GROUPS: {
  id: string;
  title: string;
  gate: string;
  tone: string;
  summary: string;
  tools: { name: string; note: string }[];
}[] = [
  {
    id: "read",
    title: "Always-on read & accounting compute tools",
    gate: "Default (stdio or HTTP)",
    tone: "var(--series-1)",
    summary:
      "Thin adapters over the same handlers as the REST API. Errors come back as {\"error\": ...} (or {\"ok\": false, \"error\", \"error_code\"} for run_accounting_backtest). These are the active compute tools exposed by the server.",
    tools: [
      { name: "list_strategies / get_strategy", note: "Saved strategy library entries (name, code, universe source, layer_type alpha|beta)." },
      { name: "list_portfolios / get_portfolio", note: "Saved portfolios: sleeves, weights, layer types, benchmark, comparison symbols." },
      { name: "list_projects / get_project", note: "Project workspaces: locked splits, status, linked artifact ids, OOS/deployment metadata." },
      { name: "list_ml_models / get_ml_model", note: "ML model artifact summaries, or one full JSON artifact record by id or name." },
      { name: "get_settings", note: "Current global EngineSettings." },
      { name: "get_data_coverage / list_universes / search_symbols", note: "Compatibility helpers for coverage shape, universe names and ticker search (no local market-data cache exists)." },
      { name: "run_accounting_backtest", note: "Authoritative ledger-backed single-strategy backtest (synchronous) using current Settings; persists latest run. Accepts code, symbols|universe_index, start, end, lookback_days, rebalance_frequency, name, project_id, split_stage. Returns {ok, run_id, summary, benchmark, diagnostics, fills_count, rejected_count, events_count}; validation errors include error_code (e.g. universe_source_conflict, project_workflow_blocked, run_failed)." },
      { name: "get_latest_accounting_run", note: "Metadata, summary, benchmark summary, cost totals, trial balance, accounting identity, P&L attribution and trimmed diagnostics for the latest stored run." },
      { name: "get_accounting_holdings", note: "Latest run's daily positions, cash breakdown, cash subaccounts and margin snapshot; optional date." },
      { name: "get_accounting_ledger", note: "Paginated latest-run double-entry journal filterable by date_from, date_to, account prefix, page, page_size." },
      { name: "get_accounting_events", note: "Latest run's corporate-action / trade event timeline." },
      { name: "export_accounting_fact_sheet", note: "Latest run export as base64 {base64, media_type, filename}: format pdf (template board_review|ic_pack|fact_sheet), csv (zipped bundle) or excel workbook." },
    ],
  },
  {
    id: "write",
    title: "Write tools (opt-in & audited)",
    gate: "HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true",
    tone: "var(--status-warning)",
    summary:
      "Off by default. Every accepted mutation appends a JSON line to backend/data/mcp_audit.jsonl ({timestamp, tool, args, operator}). Project date immutability, freeze locks and OOS rules apply exactly as in REST/UI.",
    tools: [
      { name: "save_strategy(name, code, symbols | universe_index, layer_type=\"alpha\")", note: "Create a strategy; exactly one universe source; layer_type alpha|beta. Returns the saved record with its new id." },
      { name: "update_strategy(strategy_id, name, code, symbols | universe_index, layer_type=\"alpha\")", note: "Full replace (PUT semantics). Rejected for frozen-project strategies." },
      { name: "delete_strategy(strategy_id)", note: "Remove a strategy unless linked to a frozen project." },
      { name: "create_project(name, description=\"\", start=None, end=None, splits=None, universe_index=None, benchmark_symbol=\"SPY\", notes=\"\")", note: "Create a project; explicit contiguous splits or start/end for a 60/20/20 auto-split. Dates lock after creation." },
      { name: "update_project(project_id, name=None, description=None, universe_index=None, benchmark_symbol=None, notes=None, notebook_ids=None, strategy_ids=None, portfolio_ids=None)", note: "Partial update of a building project's brief/links; dates immutable; frozen/deployed reject all updates." },
      { name: "freeze_project(project_id)", note: "Freeze a fully layered project (≥1 alpha, exactly 1 beta, linked layered portfolio with non-zero weight) — irreversible." },
      { name: "deploy_project(project_id)", note: "Mark a frozen, OOS-evaluated project deployed to IBKR paper. Do not call while live deployment is under construction; UI does not expose deploy." },
      { name: "delete_project(project_id)", note: "Delete a project workspace (any status); linked artifacts are preserved." },
      { name: "update_settings(...)", note: "Partial update of global defaults (only passed fields change). Curated subset: rebalance_frequency, max_gross_leverage, risk_free_rate, aum, commission_bps, slippage_bps, mer_annual, financing_spread, collateral_haircut, short_borrow_bps, margin_mode, allow_revolver, agent_base_url, agent_model. Reg-T internals, tax defaults and the agent API key are UI-only." },
    ],
  },
  {
    id: "live",
    title: "Live tools (opt-in; staging only, no order-placing tool)",
    gate: "HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true",
    tone: "var(--status-critical)",
    summary:
      "Off by default. Enabling registers live reads plus staging/removal tools. preview_rebalance only writes a pending action; only a human click (POST /api/agent/confirm) can execute it. There is deliberately no submit_rebalance tool.",
    tools: [
      { name: "get_live_account", note: "Current IBKR paper account snapshot (positions, NAV, buying power) — read-only." },
      { name: "get_live_ex_ante_risk(portfolio_id)", note: "Forecast risk for a saved portfolio's target weights — read-only; blocked for non-deployed linked projects." },
      { name: "get_live_ex_post_performance(benchmark_symbol=\"SPY\")", note: "Realized paper account performance from recorded NAV history vs benchmark." },
      { name: "get_live_blotter(limit=100)", note: "Recent blotter entries (local audit trail)." },
      { name: "preview_rebalance(portfolio_id, min_cash_pct=None, max_gross_leverage=None, idempotency_key=None)", note: "Computes the trade list + cost estimate against current paper holdings and STAGES a pending action (24h TTL, idempotency key dedupe). Places no orders. Blocked for non-deployed linked projects." },
      { name: "list_pending_actions()", note: "Pending staged actions awaiting human confirmation, newest first; read-only." },
      { name: "cancel_all_orders()", note: "Remove-only panic button: cancels every open order on the paper account (including other clients) and records an audit entry. Best-effort before the ~15:45–15:50 ET MOC cancel cutoff." },
    ],
  },
];

export const MCP_RESOURCES = [
  { uri: "heimdall://strategies", note: "Saved strategies." },
  { uri: "heimdall://projects", note: "Project workspaces." },
  { uri: "heimdall://ml-models", note: "Saved ML model summaries." },
  { uri: "heimdall://settings", note: "Global engine settings." },
  { uri: "heimdall://data-coverage", note: "Compatibility data-coverage shape." },
];

/* --------------------------------------------------------------------------------------------
 * End-to-end runbook
 * ------------------------------------------------------------------------------------------ */

export type E2EStep = {
  id: string;
  number: string;
  title: string;
  goal: string;
  details: string[];
  snippet: SnippetPair;
  expect: string;
  caution?: string;
};

const TS_API_HELPER = `const API = "http://localhost:8000/api";

async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(API + path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "HTTP " + res.status);
  }
  return data;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function pollJob(jobId) {
  for (;;) {
    const job = await api("/accounting/jobs/" + jobId);
    if (job.status !== "running") return job;
    await sleep(1000);
  }
}`;

const CURL_HELPER = `BASE=http://localhost:8000/api
# Helper: extract a top-level id from JSON using python
json_id() { python -c 'import sys,json; print(json.load(sys.stdin)["id"])'; }

# Poll an accounting job until status is done or error (prints final JSON)
poll_job() {
  while :; do
    JOB=$(curl -s "$BASE/accounting/jobs/$1")
    STATUS=$(printf '%s' "$JOB" | python -c 'import sys,json; print(json.load(sys.stdin)["status"])')
    [ "$STATUS" != "running" ] && { printf '%s\n' "$JOB"; break; }
    sleep 1
  done
}`;

export const E2E_STEPS: E2EStep[] = [
  {
    id: "e2e-0-setup",
    number: "01",
    title: "Check health & the data source; define request helpers",
    goal:
      "Confirm the backend answers, NDU is connected, and set up shared helpers reused by every later step. The runbook uses a S&P/TSX 60 momentum example with the split framework Train 2025-06-02..2026-03-04, Validation 2026-03-05..2026-07-21, OOS 2026-07-22..2026-12-15.",
    details: [
      "Base URL is http://localhost:8000/api (Swagger at http://localhost:8000/docs).",
      "If NDU is disconnected, POST /data-status/ndu/start waits for it to answer. Every accounting run fetches Norgate data live in memory.",
    ],
    snippet: {
      curl: CURL_HELPER + `

curl -s "$BASE/health"
curl -s "$BASE/data-status/ndu"
# Only if ndu_connected is false:
curl -s -X POST "$BASE/data-status/ndu/start"`,
      ts: TS_API_HELPER + `

const health = await api("/health");
const ndu = await api("/data-status/ndu");
if (!ndu.ndu_connected) {
  const start = await api("/data-status/ndu/start", { method: "POST" });
  console.log("NDU launch:", start);
}`,
    },
    expect:
      "`{\"status\": \"ok\"}`, and `{\"ndu_connected\": true, ...}` from /data-status/ndu.",
  },
  {
    id: "e2e-1-project",
    number: "02",
    title: "Create the project with locked Train/Validation/OOS splits",
    goal:
      "Create the project workspace. Explicit contiguous splits are locked at creation; omitting splits auto-divides start..end 60/20/20. `start` mirrors `splits.train.start` and `end` mirrors `splits.oos.end`.",
    details: [
      "Save PROJECT_ID from the response (`project.id`). It is used for every project-scoped run and link update.",
      "Do not try to change start/end/splits later — any PUT containing those keys returns 409.",
      "Saving notebooks, strategies and portfolios over REST does not auto-link them; link ids with PUT /projects/{projectId} in the steps below.",
    ],
    snippet: {
      curl: `PROJECT_ID=$(curl -s -X POST "$BASE/projects" -H "Content-Type: application/json" -d '{
  "name": "TSX Momentum Study",
  "description": "Research momentum effects in the S&P/TSX 60.",
  "universe_index": "S&P TSX 60",
  "benchmark_symbol": "$SPTSX60TR.ca",
  "start": "2025-06-02",
  "end": "2026-12-15",
  "splits": {
    "train": {"start": "2025-06-02", "end": "2026-03-04"},
    "validation": {"start": "2026-03-05", "end": "2026-07-21"},
    "oos": {"start": "2026-07-22", "end": "2026-12-15"}
  }
}' | json_id)
echo "PROJECT_ID=$PROJECT_ID"

# Read the locked windows back (use these exact dates in project-scoped runs)
curl -s "$BASE/projects/$PROJECT_ID"`,
      ts: `const project = await api("/projects", {
  method: "POST",
  body: {
    name: "TSX Momentum Study",
    description: "Research momentum effects in the S&P/TSX 60.",
    universe_index: "S&P TSX 60",
    benchmark_symbol: "$SPTSX60TR.ca",
    start: "2025-06-02",
    end: "2026-12-15",
    splits: {
      train: { start: "2025-06-02", end: "2026-03-04" },
      validation: { start: "2026-03-05", end: "2026-07-21" },
      oos: { start: "2026-07-22", end: "2026-12-15" },
    },
  },
});
const projectId = project.id;
const splits = project.splits;
console.log(projectId, project.status, splits);`,
    },
    expect:
      "`id` (server-assigned hex), `status: \"building\"`, `oos_evaluated: false`, `splits.{train,validation,oos}.{start,end}` matching the request, empty `notebook_ids`/`strategy_ids`/`portfolio_ids`.",
  },
  {
    id: "e2e-2-research",
    number: "03",
    title: "Research notebook: save cells and run them through /research/execute",
    goal:
      "Save a notebook document, link it to the project, then execute its code cell with a stable session_id and project_id. The cell explores point-in-time index members and adjusted bars; while building, data access is capped at Validation end (2026-07-21).",
    details: [
      "POST /research/notebooks without `id` creates the notebook and returns NB_ID; the cells array is stored verbatim (UI cells use id/cell_type/source).",
      "POST /research/execute runs with injected pd, np, data, plot and ml — no imports. Reuse the same `session_id` to keep variables (e.g. `members`, `bars`) between cells.",
      "Because project_id belongs to a building project, any `data.*` request at/after splits.oos.start raises PermissionError and returns {ok: false, error: \"PermissionError: ...\"} with HTTP 200.",
    ],
    snippet: {
      curl: `# 1) Save the notebook
NB_ID=$(curl -s -X POST "$BASE/research/notebooks" -H "Content-Type: application/json" -d '{
  "title": "TSX Momentum Research",
  "cells": [
    {"id": "cell_intro", "cell_type": "markdown", "source": "## TSX momentum research"},
    {"id": "cell_load", "cell_type": "code", "source": "members = data.index_members(\\"S&P TSX 60\\")\\nprint(\\"Loaded\\", len(members), \\"members\\")\\nmembers.head()"}
  ]
}' | json_id)
echo "NB_ID=$NB_ID"

# 2) Link the notebook to the project (REST saves do not auto-link)
curl -s -X PUT "$BASE/projects/$PROJECT_ID" -H "Content-Type: application/json" -d "{\\"notebook_ids\\": [\\"$NB_ID\\"]}"

# 3) Execute a cell in a persistent kernel session scoped to the project
curl -s -X POST "$BASE/research/execute" -H "Content-Type: application/json" -d '{
  "session_id": "sess_tsx_01",
  "project_id": "'"$PROJECT_ID"'",
  "code": "members = data.index_members(\\"S&P TSX 60\\")\\nsymbols = list(members[\\"symbol\\"])[:20]\\nbars = {s: data.bars(s, start=\\"2025-06-02\\", end=\\"2026-03-04\\", adjusted=True) for s in symbols}\\nprint(\\"Loaded\\", len(bars), \\"symbols\\")\\nlen(bars)"
}'`,
      ts: `// 1) Save the notebook
const notebook = await api("/research/notebooks", {
  method: "POST",
  body: {
    title: "TSX Momentum Research",
    cells: [
      { id: "cell_intro", cell_type: "markdown", source: "## TSX momentum research" },
      { id: "cell_load", cell_type: "code", source: "members = data.index_members('S&P TSX 60')\\nmembers.head()" },
    ],
  },
});
const notebookId = notebook.id;

// 2) Link it to the project
await api("/projects/" + projectId, { method: "PUT", body: { notebook_ids: [notebookId] } });

// 3) Execute a cell with a persistent session and the project data cap
const code = [
  "members = data.index_members('S&P TSX 60')",
  "symbols = list(members['symbol'])[:20]",
  "bars = {s: data.bars(s, start='2025-06-02', end='2026-03-04', adjusted=True) for s in symbols}",
  "print('Loaded', len(bars), 'symbols')",
  "len(bars)",
].join("\\n");
const cell = await api("/research/execute", {
  method: "POST",
  body: { session_id: "sess_tsx_01", project_id: projectId, code },
});
console.log(cell.ok, cell.stdout, cell.result_type, cell.result);`,
    },
    expect:
      "Notebook save returns `{id, title, cells, created_at, updated_at}`. Execute returns `{ok: true, stdout: \"Loaded 20 symbols\\n\", error: null, result_type: \"value\", result: 20}` (a DataFrame last expression instead returns `result_type: \"table\"` with `table.columns/rows/row_count`).",
    caution:
      "Do not look for OOS data from a building project. Save model artifacts from a notebook cell with `ml.save_model(name, model, metrics=...)`; the artifact is plain JSON and readable through GET /ml-models.",
  },
  {
    id: "e2e-3-strategies-backtest",
    number: "04",
    title: "Save alpha + beta strategies, link them, and run a Train accounting backtest job",
    goal:
      "Create the two fund strategies that make up the project book: an alpha momentum sleeve (0.7) and exactly one beta equal-weight core sleeve (0.3). Link both to the project, then run the single-strategy Train window as an async job and inspect its artifacts.",
    details: [
      "POST /strategy-library assigns ids; link them with PUT /projects/{projectId} strategy_ids. Tag exactly one linked strategy layer_type \"beta\" — freeze requires ≥1 alpha and exactly 1 beta.",
      "POST /accounting/backtest/start takes the same body as /accounting/backtest/run. With project_id + split_stage \"train\", start/end must equal splits.train. The strategy's own code may declare WARMUP_DAYS / REBALANCE_FREQUENCY / STRATEGY_SETTINGS.",
      "Poll GET /accounting/jobs/{jobId} until status != running, then check job.result.ok. The finished job's result.run_id is the handle for the run artifact endpoints.",
    ],
    snippet: {
      curl: `# Save alpha and beta strategies (short equal-weight body shown for beta; alpha is similar)
ALPHA_ID=$(curl -s -X POST "$BASE/strategy-library" -H "Content-Type: application/json" -d '{
  "name": "TSX Momentum (Alpha)",
  "universe_index": "S&P TSX 60",
  "symbols": null,
  "layer_type": "alpha",
  "code": "def on_rebalance(snapshot):\\n    symbols = sorted(snapshot.bars.keys())\\n    if not symbols:\\n        return {}\\n    w = 1.0 / len(symbols)\\n    return {s: w for s in symbols}"
}' | json_id)
BETA_ID=$(curl -s -X POST "$BASE/strategy-library" -H "Content-Type: application/json" -d '{
  "name": "TSX Equal-Weight Core (Beta)",
  "universe_index": "S&P TSX 60",
  "symbols": null,
  "layer_type": "beta",
  "code": "def on_rebalance(snapshot):\\n    symbols = sorted(snapshot.bars.keys())\\n    if not symbols:\\n        return {}\\n    w = 1.0 / len(symbols)\\n    return {s: w for s in symbols}"
}' | json_id)
echo "ALPHA_ID=$ALPHA_ID BETA_ID=$BETA_ID"
curl -s -X PUT "$BASE/projects/$PROJECT_ID" -H "Content-Type: application/json" -d "{\\"strategy_ids\\": [\\"$ALPHA_ID\\", \\"$BETA_ID\\"]}"

# Start a TRAIN accounting backtest job scoped to the project split window
JOB_ID=$(curl -s -X POST "$BASE/accounting/backtest/start" -H "Content-Type: application/json" -d '{
  "name": "TSX Momentum - Train",
  "code": "def on_rebalance(snapshot):\\n    symbols = sorted(snapshot.bars.keys())\\n    if not symbols:\\n        return {}\\n    w = 1.0 / len(symbols)\\n    return {s: w for s in symbols}",
  "symbols": null,
  "universe_index": "S&P TSX 60",
  "start": "2025-06-02",
  "end": "2026-03-04",
  "lookback_days": 0,
  "rebalance_frequency": "daily",
  "project_id": "'"$PROJECT_ID"'",
  "split_stage": "train"
}' | python -c 'import sys,json; print(json.load(sys.stdin)["job_id"])')
echo "JOB_ID=$JOB_ID"

# Poll until done, then extract the persisted run id
JOB=$(poll_job "$JOB_ID")
RUN_ID=$(printf '%s' "$JOB" | python -c 'import sys,json; d=json.load(sys.stdin); r=d["result"]; print(r["run_id"] if r and r.get("ok") else "ERROR: "+str(r))')
echo "JOB status=$(printf '%s' "$JOB" | python -c 'import sys,json; d=json.load(sys.stdin); print(d["status"], d["phase"])') RUN_ID=$RUN_ID"`,
      ts: `const equalWeight = [
  "def on_rebalance(snapshot):",
  "    symbols = sorted(snapshot.bars.keys())",
  "    if not symbols:",
  "        return {}",
  "    w = 1.0 / len(symbols)",
  "    return {s: w for s in symbols}",
].join("\\n");
const alpha = await api("/strategy-library", {
  method: "POST",
  body: { name: "TSX Momentum (Alpha)", universe_index: "S&P TSX 60", symbols: null, layer_type: "alpha", code: equalWeight },
});
const beta = await api("/strategy-library", {
  method: "POST",
  body: { name: "TSX Equal-Weight Core (Beta)", universe_index: "S&P TSX 60", symbols: null, layer_type: "beta", code: equalWeight },
});
await api("/projects/" + projectId, {
  method: "PUT",
  body: { strategy_ids: [alpha.id, beta.id] },
});

// Start a TRAIN backtest job scoped to the locked project split window
const { job_id } = await api("/accounting/backtest/start", {
  method: "POST",
  body: {
    name: "TSX Momentum - Train",
    code: alpha.code,
    symbols: null,
    universe_index: "S&P TSX 60",
    start: splits.train.start,
    end: splits.train.end,
    lookback_days: 0,
    rebalance_frequency: "daily",
    project_id: projectId,
    split_stage: "train",
  },
});
const job = await pollJob(job_id);
if (job.status === "error") throw new Error(job.error);
if (!job.result?.ok) throw new Error(job.result?.error ?? "run failed");
const runId = job.result.run_id;
console.log(job.status, job.phase, runId, job.result.summary.total_return);

// Result tabs / exports for this run
const holdings = await api("/accounting/runs/" + runId + "/holdings?date=" + splits.train.end);
const ledger = await api("/accounting/runs/" + runId + "/ledger?page=1&page_size=50");
const events = await api("/accounting/runs/" + runId + "/events");
const trades = await api("/accounting/runs/" + runId + "/trades");
console.log(holdings.positions.length, ledger.total, events.events.length, trades.fills.length);`,
    },
    expect:
      "`{job_id}` from start; polled job `{status: \"done\", completed, total, phase, result: {ok: true, run_id, summary, diagnostics: {warmup, execution_capacity, research_window: {project_id, split_stage: \"train\"}, ...}, benchmark, ...}, error: null}`. `result.run_id` feeds holdings/ledger/events/trades/export.",
    caution:
      "If `job.result.ok` is false, the error string explains why (e.g. OOS lock, split mismatch, warmup beyond end, strategy exception). A done job does not imply a successful run.",
  },
  {
    id: "e2e-4-portfolio-optimize",
    number: "05",
    title: "Save the layered portfolio & run Validation optimization",
    goal:
      "Persist the saved layered portfolio (alpha + beta sleeves) used by freeze, OOS and the UI, link it to the project, and run the walk-forward Validation optimization that records the project's validation_optimization_* metadata (needed to unlock the optimized OOS route).",
    details: [
      "POST /portfolio-library requires exactly one universe source per sleeve and allows at most one beta sleeve. Include layer_type \"alpha\" / \"beta\" so freeze recognizes the layered portfolio. Link the returned id with PUT /projects/{projectId} portfolio_ids.",
      "The accounting sleeves array carries {name, code, symbols, universe_index, weight} — keep name, code, weight and universe identical to the saved portfolio so OOS signature matching succeeds; `layer_type` is only on the saved portfolio/library and freeze checks.",
      "POST /accounting/optimize/start with split_stage \"validation\" while building runs walk-forward target-TE optimization and, on success, records validation_optimization_run_id, mode, target_tracking_error and allocation_rebalance_frequency on the project.",
    ],
    snippet: {
      curl: `PF_ID=$(curl -s -X POST "$BASE/portfolio-library" -H "Content-Type: application/json" -d '{
  "name": "TSX 70/30 Layered Book",
  "benchmark_symbol": "$SPTSX60TR.ca",
  "compare_benchmark_symbols": [],
  "sleeves": [
    {"name": "TSX Momentum", "code": "def on_rebalance(snapshot):\\n    return {}", "symbols": null, "universe_index": "S&P TSX 60", "weight": 0.7, "layer_type": "alpha"},
    {"name": "TSX Core Beta", "code": "def on_rebalance(snapshot):\\n    return {}", "symbols": null, "universe_index": "S&P TSX 60", "weight": 0.3, "layer_type": "beta"}
  ]
}' | json_id)
echo "PF_ID=$PF_ID"
curl -s -X PUT "$BASE/projects/$PROJECT_ID" -H "Content-Type: application/json" -d "{\\"portfolio_ids\\": [\\"$PF_ID\\"]}"

# Validation optimization (walk-forward, monthly allocation decisions, 10% target TE)
OPT_JOB=$(curl -s -X POST "$BASE/accounting/optimize/start" -H "Content-Type: application/json" -d '{
  "name": "TSX 70/30 - Validation Optimization",
  "sleeves": [
    {"name": "TSX Momentum", "code": "def on_rebalance(snapshot):\\n    return {}", "symbols": null, "universe_index": "S&P TSX 60", "weight": 0.7},
    {"name": "TSX Core Beta", "code": "def on_rebalance(snapshot):\\n    return {}", "symbols": null, "universe_index": "S&P TSX 60", "weight": 0.3}
  ],
  "start": "2026-03-05",
  "end": "2026-07-21",
  "lookback_days": 0,
  "rebalance_frequency": "daily",
  "project_id": "'"$PROJECT_ID"'",
  "split_stage": "validation",
  "optimize_mode": "target_te",
  "target_tracking_error": 0.1,
  "allocation_rebalance_frequency": "monthly"
}' | python -c 'import sys,json; print(json.load(sys.stdin)["job_id"])')
OPT_JOB_ID=$(printf '%s' "$OPT_JOB" | python -c 'import sys,json; print(json.load(sys.stdin)["job_id"])')
JOB=$(poll_job "$OPT_JOB_ID")
printf '%s' "$JOB" | python -c 'import sys,json; d=json.load(sys.stdin); r=d["result"]; print("status", d["status"], "ok", r and r.get("ok"), "error", r and r.get("error")); o=(r or {}).get("diagnostics",{}).get("optimization",{}); print("target/te", o.get("target_tracking_error"), o.get("ex_ante_tracking_error"), "ex_post", o.get("ex_post_tracking_error"), "decisions", o.get("rebalance_count"))'`,
      ts: `// 1) Save the layered portfolio (sleeves use the same code objects as the strategies)
const savedPortfolio = await api("/portfolio-library", {
  method: "POST",
  body: {
    name: "TSX 70/30 Layered Book",
    benchmark_symbol: "$SPTSX60TR.ca",
    compare_benchmark_symbols: [],
    sleeves: [
      { name: "TSX Momentum", code: alpha.code, symbols: null, universe_index: "S&P TSX 60", weight: 0.7, layer_type: "alpha" },
      { name: "TSX Core Beta", code: beta.code, symbols: null, universe_index: "S&P TSX 60", weight: 0.3, layer_type: "beta" },
    ],
  },
});
const portfolioId = savedPortfolio.id;
await api("/projects/" + projectId, { method: "PUT", body: { portfolio_ids: [portfolioId] } });

// Accounting sleeves: same name / code / weight / universe as the saved portfolio
const sleeves = savedPortfolio.sleeves.map((s) => ({
  name: s.name, code: s.code, symbols: s.symbols, universe_index: s.universe_index, weight: s.weight,
}));

// 2) Validation optimization job — records validation_optimization_* on the project
const optStart = await api("/accounting/optimize/start", {
  method: "POST",
  body: {
    name: "TSX 70/30 - Validation Optimization",
    sleeves,
    start: splits.validation.start,
    end: splits.validation.end,
    lookback_days: 0,
    rebalance_frequency: "daily",
    project_id: projectId,
    split_stage: "validation",
    optimize_mode: "target_te",
    target_tracking_error: 0.1,
    allocation_rebalance_frequency: "monthly",
  },
});
const optJob = await pollJob(optStart.job_id);
if (optJob.status === "error") throw new Error(optJob.error);
if (!optJob.result?.ok) throw new Error(optJob.result?.error ?? "optimization failed");
const opt = optJob.result.diagnostics.optimization;
console.log(opt.target_tracking_error, opt.ex_ante_tracking_error, opt.ex_post_tracking_error, opt.weight_history.length);

// Confirm the project recorded the Validation optimization
const afterOpt = await api("/projects/" + projectId);
console.log(afterOpt.validation_optimization_run_id, afterOpt.validation_optimization_mode, afterOpt.validation_optimization_target_tracking_error);`,
    },
    expect:
      "Job finishes `done` with `result.ok: true`. `result.diagnostics.optimization` includes `optimize_mode`, `target_tracking_error`, `ex_ante_tracking_error` (latest/avg/max), `ex_post_tracking_error`, `weight_history[]` (decision_date, execution_date, weights, estimation_start/end/observations, te_basis, reason), `initial/average/final/solved_sleeve_weights`, `sleeve_metrics`. GET /projects/{id} now shows `validation_optimization_run_id`, `validation_optimization_mode: \"target_te\"`, `validation_optimization_target_tracking_error: 0.1`, `validation_optimization_allocation_rebalance_frequency: \"monthly\"`.",
    caution:
      "Keep these exact Validation optimization settings — the optimized OOS route requires mode, target TE and allocation frequency to match the recorded values.",
  },
  {
    id: "e2e-5-freeze",
    number: "06",
    title: "Freeze the project (irreversible)",
    goal:
      "Lock the project and its linked artifacts and unlock the one-time OOS route choice. Freeze validates the layered setup: ≥1 linked alpha strategy, exactly 1 linked beta strategy, and a linked portfolio with alpha + beta sleeves and non-zero total weight.",
    details: [
      "Double-check GET /projects/{projectId}: strategy_ids includes the alpha and beta ids, portfolio_ids includes the layered portfolio, and status is still building.",
      "On success status becomes frozen, frozen_at is set, project/artifact edits and linked-artifact deletes return 409 forever, and non-OOS accounting runs with project_id are rejected. The project workspace itself can still be deleted (linked artifacts preserved).",
      "Freezing does not unlock general OOS data visibility — research notebook/explorer data stays capped at Validation end until the one-time OOS test is recorded.",
    ],
    snippet: {
      curl: `curl -s -X POST "$BASE/projects/$PROJECT_ID/freeze" | python -c 'import sys,json; d=json.load(sys.stdin); print(d.get("status"), d.get("frozen_at"), d.get("error") or d.get("detail"))'`,
      ts: `const frozen = await api("/projects/" + projectId + "/freeze", { method: "POST" });
console.log(frozen.status, frozen.frozen_at); // "frozen" + UTC timestamp`,
    },
    expect:
      "SavedProject with `status: \"frozen\"`, `frozen_at` set, `oos_evaluated: false`, `validation_optimization_run_id` still present. A 400 response means the freeze checklist failed and includes the exact reason.",
  },
  {
    id: "e2e-6-oos",
    number: "07",
    title: "Run the one-time OOS test — pick route A (fixed layers) or route B (walk-forward optimization)",
    goal:
      "Exactly one one-time OOS route may run on the saved linked layered portfolio. Both send `project_id` and `split_stage: \"oos\"` with start/end equal to splits.oos. Whichever succeeds first sets oos_evaluated=true, records the OOS run id, summary and framework, and locks the project forever.",
    details: [
      "Route A — fixed layers: POST /accounting/portfolio/start. Risk optimization is ignored/skipped for this route; no Validation optimization record is needed. Sleeves must match the saved linked layered portfolio. Records oos_framework \"fixed_layers\", oos_evaluation_kind \"portfolio\".",
      "Route B — walk-forward optimized OOS: POST /accounting/optimize/start with optimize_mode \"target_te\", target_tracking_error 0.1 and allocation_rebalance_frequency \"monthly\" exactly matching the recorded Validation optimization (otherwise rejected). Requires validation_optimization_run_id. Records oos_framework \"risk_optimization\".",
      "Sleeves must match the saved linked portfolio's signature (name, code, weight, symbols/universe_index) and the portfolio must contain alpha and beta sleeves. Single-strategy OOS is always rejected; repeat OOS runs are rejected; there is no reset or unfreeze.",
      "The snippet starts Route A. To run Route B instead, swap the URL to /accounting/optimize/start and add optimize_mode, target_tracking_error and allocation_rebalance_frequency to the body (shown in comments).",
    ],
    snippet: {
      curl: `# Route A: fixed-layer OOS on the saved linked layered portfolio (risk optimization ignored)
OOS_JOB=$(curl -s -X POST "$BASE/accounting/portfolio/start" -H "Content-Type: application/json" -d '{
  "name": "TSX 70/30 - OOS (fixed layers)",
  "sleeves": [
    {"name": "TSX Momentum", "code": "def on_rebalance(snapshot):\\n    return {}", "symbols": null, "universe_index": "S&P TSX 60", "weight": 0.7},
    {"name": "TSX Core Beta", "code": "def on_rebalance(snapshot):\\n    return {}", "symbols": null, "universe_index": "S&P TSX 60", "weight": 0.3}
  ],
  "start": "2026-07-22",
  "end": "2026-12-15",
  "lookback_days": 0,
  "rebalance_frequency": "daily",
  "project_id": "'"$PROJECT_ID"'",
  "split_stage": "oos"
}' | python -c 'import sys,json; print(json.load(sys.stdin)["job_id"])')
JOB=$(poll_job "$OOS_JOB")
printf '%s' "$JOB" | python -c 'import sys,json; d=json.load(sys.stdin); r=d["result"] or {}; print("status", d["status"], "ok", r.get("ok"), "error", r.get("error")); print("run_id", r.get("run_id"), "oos", (r.get("diagnostics") or {}).get("oos_evaluated"), (r.get("diagnostics") or {}).get("oos_framework"))'

# Route B (alternative — replace Route A entirely):
# POST $BASE/accounting/optimize/start with the SAME body plus these three keys:
#   "optimize_mode": "target_te",
#   "target_tracking_error": 0.1,
#   "allocation_rebalance_frequency": "monthly"`,
      ts: `// Route A: fixed-layer OOS job. The request sleeves match the saved portfolio.
const oosStart = await api("/accounting/portfolio/start", {
  method: "POST",
  body: {
    name: "TSX 70/30 - OOS (fixed layers)",
    sleeves,
    start: splits.oos.start,
    end: splits.oos.end,
    lookback_days: 0,
    rebalance_frequency: "daily",
    project_id: projectId,
    split_stage: "oos",
  },
});
const oosJob = await pollJob(oosStart.job_id);
if (oosJob.status === "error") throw new Error(oosJob.error);
if (!oosJob.result?.ok) throw new Error(oosJob.result?.error ?? "OOS run failed");
const oosRunId = oosJob.result.run_id;
console.log(oosRunId, oosJob.result.diagnostics.oos_evaluated, oosJob.result.diagnostics.oos_framework);

// Route B (alternative): same body via /accounting/optimize/start plus:
//   optimize_mode: "target_te",
//   target_tracking_error: 0.1,
//   allocation_rebalance_frequency: "monthly"
// which must exactly match the recorded Validation optimization settings.

// Confirm the project locked the one-time OOS evaluation
const finalProject = await api("/projects/" + projectId);
console.log(finalProject.oos_evaluated, finalProject.oos_framework, finalProject.oos_evaluation_run_id);`,
    },
    expect:
      "Polled job `status: \"done\"`, `result.ok: true`; `result.diagnostics.oos_evaluated: true`, `oos_evaluated_at`, `oos_evaluation_run_id` (= result.run_id), `oos_framework: \"fixed_layers\"` (Route A) or `\"risk_optimization\"` (Route B). GET /projects/{id} shows `oos_evaluated: true`, `oos_framework`, `oos_evaluation_kind`, `oos_evaluation_summary`. A repeat OOS attempt returns `ok: false` / rejected error: the test is one-time and the project is deploy-only.",
    caution:
      "The OOS test is one-time and irreversible. Test the exact sleeve signatures and (for Route B) validation-optimization settings before firing it. Any prior run touching OOS will already have locked it.",
  },
  {
    id: "e2e-7-finish",
    number: "08",
    title: "Inspect results, export artifacts & understand deploy / live status",
    goal:
      "Read the OOS run artifacts, download the report bundle, confirm the project's final state, and note how deployment relates to Live Paper while live deployment is under construction.",
    details: [
      "Every successful run is persisted as the latest run — starting another run replaces this OOS run and its holdings/ledger/events/trades. Export what you need before running anything else.",
      "GET /accounting/runs/{runId}/export?format=csv|excel|pdf&template=board_review|ic_pack|fact_sheet returns binary zip/xlsx/pdf downloads. MCP export_accounting_fact_sheet returns base64 instead.",
      "POST /projects/{projectId}/deploy is available for a frozen project with oos_evaluated=true and a linked portfolio: it sets status deployed and deployment {mode: \"ibkr_paper\", portfolio_id, deployed_at, oos_evaluation_run_id}. Live deployment is under construction — Project Home does not offer deploy, and Live Paper preview/risk/rebalance (plus agent confirm) reject any portfolio linked to a project that is not deployed. Treat deploy/live as compatibility-only gated paths.",
      "Agents/MCP can inspect saved libraries, projects, ML models and the latest accounting run/holdings/ledger/events/export; write tools and live tools are opt-in behind env flags and the live surface can only stage a pending action for human confirmation.",
    ],
    snippet: {
      curl: `# Final project state
curl -s "$BASE/projects/$PROJECT_ID"

# OOS run tabs
curl -s "$BASE/accounting/runs/$OOS_RUN_ID/holdings?date=2026-12-15"
curl -s "$BASE/accounting/runs/$OOS_RUN_ID/ledger?page=1&page_size=100"
curl -s "$BASE/accounting/runs/$OOS_RUN_ID/events"
curl -s "$BASE/accounting/runs/$OOS_RUN_ID/trades"

# Exports (binary)
curl -s -OJ "$BASE/accounting/runs/$OOS_RUN_ID/export?format=csv"
curl -s -OJ "$BASE/accounting/runs/$OOS_RUN_ID/export?format=excel"
curl -s -OJ "$BASE/accounting/runs/$OOS_RUN_ID/export?format=pdf&template=board_review"
curl -s -OJ "$BASE/accounting/runs/$OOS_RUN_ID/export?format=pdf&template=ic_pack"
curl -s -OJ "$BASE/accounting/runs/$OOS_RUN_ID/export?format=pdf&template=fact_sheet"

# Deploy is explicitly gated while live is under construction (UI hides it). If called:
# curl -s -X POST "$BASE/projects/$PROJECT_ID/deploy"
# Live preview/risk/rebalance reject portfolios linked to non-deployed projects:
# curl -s "$BASE/live/portfolios/$PF_ID/preview"`,
      ts: `const finalProject = await api("/projects/" + projectId);
console.log(finalProject.status, finalProject.oos_evaluated, finalProject.oos_framework);

const holdings = await api("/accounting/runs/" + oosRunId + "/holdings?date=" + splits.oos.end);
const ledger = await api("/accounting/runs/" + oosRunId + "/ledger?page=1&page_size=100");
const events = await api("/accounting/runs/" + oosRunId + "/events");
const trades = await api("/accounting/runs/" + oosRunId + "/trades");
console.log(holdings.positions.length, ledger.total, events.events.length, trades.fills.length);

// Download a PDF export (binary) as a blob
const exportRes = await fetch(API + "/accounting/runs/" + oosRunId + "/export?format=pdf&template=board_review");
if (!exportRes.ok) throw new Error("Export failed: HTTP " + exportRes.status);
const blob = await exportRes.blob();
const link = document.createElement("a");
link.href = URL.createObjectURL(blob);
link.download = "heimdall_" + oosRunId + "_board_review.pdf";
link.click();
URL.revokeObjectURL(link.href);

// Live paper endpoints remain paper-only/under construction:
// GET /live/portfolios/{portfolioId}/preview returns ok:false for non-deployed projects.`,
    },
    expect:
      "Final project: `status: \"frozen\"` (or `\"deployed\"` only if deploy was explicitly called), `oos_evaluated: true`, `oos_framework: \"fixed_layers\" | \"risk_optimization\"`, `oos_evaluation_run_id` set. Exports download as heimdall_<run_id>.zip / .xlsx / heimdall_<run_id>_<template>.pdf.",
  },
];

export const WALK_FORWARD_DIAGNOSTICS_JSON = j(OPTIMIZATION_DIAGNOSTICS_EXAMPLE);

export const SPLIT_LABELS = SPLITS;
