"use client";

import Link from "next/link";
import { useMemo, useState, type ReactNode } from "react";

/* --------------------------------------------------------------------------------------------
 * Navigation & shared data
 * ------------------------------------------------------------------------------------------ */

type TocItem = { id: string; label: string };

const TOC: TocItem[] = [
  { id: "workflow", label: "Workflow" },
  { id: "lifecycle", label: "Dates, freeze & OOS" },
  { id: "concepts", label: "Core concepts" },
  { id: "glossary", label: "Glossary" },
  { id: "research", label: "Research & ML" },
  { id: "strategy", label: "Strategy Console" },
  { id: "portfolio", label: "Portfolio & Layers" },
  { id: "risk", label: "Risk & Optimization" },
  { id: "results", label: "Results & exports" },
  { id: "live", label: "Live Paper" },
  { id: "settings", label: "Settings & local setup" },
  { id: "agents", label: "MCP & agents" },
  { id: "cheatsheet", label: "Cheat sheet" },
  { id: "safety", label: "Governance & controls" },
  { id: "faq", label: "FAQ & troubleshooting" },
  { id: "reference", label: "Reference library" },
];

const GUIDE_TABS: { href: string; label: string; active?: boolean }[] = [
  { href: "/guides", label: "Overview", active: true },
  { href: "/guides/examples", label: "Functions & Examples" },
  { href: "/guides/api", label: "API & Examples" },
];

const QUICK_START: { number: string; title: string; href: string; blurb: string }[] = [
  {
    number: "01",
    title: "Create a project",
    href: "/",
    blurb: "Set the brief, benchmark and immutable Train / Validation / OOS dates.",
  },
  {
    number: "02",
    title: "Research & save",
    href: "/research",
    blurb: "Explore point-in-time data, run notebooks and fit ML models on Train/Validation.",
  },
  {
    number: "03",
    title: "Build & layer",
    href: "/strategies",
    blurb: "Save alpha and beta funds, then blend sleeves into a layered portfolio.",
  },
  {
    number: "04",
    title: "Freeze & evaluate once",
    href: "/portfolio",
    blurb: "Freeze the project, pick one one-time OOS route and keep the recorded result.",
  },
];

const WORKFLOW_STEPS: { number: string; label: string; href: string; blurb: string }[] = [
  {
    number: "01",
    label: "Research",
    href: "/research",
    blurb: "Explore Norgate data and point-in-time indices, then save the research notebook.",
  },
  {
    number: "02",
    label: "Strategy",
    href: "/strategies",
    blurb: "Turn ideas into saved Alpha/Beta funds and run ledger-backed backtests.",
  },
  {
    number: "03",
    label: "Portfolio & Layers",
    href: "/portfolio",
    blurb: "Layer alpha funds with the single beta core and simulate the whole book.",
  },
  {
    number: "04",
    label: "Risk & Optimization",
    href: "/risk",
    blurb: "Optimize sleeve allocations to an ex-ante target tracking error.",
  },
  {
    number: "05",
    label: "Live Paper",
    href: "/live",
    blurb: "Paper-account workspace; live deployment is under construction.",
  },
];

const QUICK_LINKS: { href: string; label: string }[] = [
  { href: "/", label: "Project Home" },
  { href: "/research", label: "Research" },
  { href: "/strategies", label: "Strategy" },
  { href: "/portfolio", label: "Portfolio" },
  { href: "/risk", label: "Risk" },
  { href: "/live", label: "Live Paper" },
  { href: "/settings", label: "Settings" },
];

type RoleId = "researcher" | "pm" | "api" | "agent";

type RolePath = {
  id: RoleId;
  label: string;
  summary: string;
  steps: { title: string; text: string; href?: string; hrefLabel?: string }[];
  note: string;
  snippet?: { label: string; code: string };
};

const ROLE_PATHS: RolePath[] = [
  {
    id: "researcher",
    label: "Researcher",
    summary: "Explore data, test features and save reproducible notebooks on Train and Validation windows.",
    steps: [
      {
        title: "Open a project",
        text: "Every artifact you save links to the active project, so dates and OOS caps follow you.",
        href: "/",
        hrefLabel: "Project Home",
      },
      {
        title: "Query point-in-time data",
        text: "Use Data Explorer or notebook cells with the data.* API for bars, universe members and index changes.",
        href: "/guides/examples",
        hrefLabel: "Functions & Examples",
      },
      {
        title: "Fit models without leakage",
        text: "Use ml.build_panel, CrossSectionalModel and save_model. Labels that spill past the training window are excluded.",
      },
      {
        title: "Save the notebook",
        text: "ML templates keep the OOS cell blocked until the one-time OOS test is recorded; frozen projects are read-only.",
      },
    ],
    note: "Explorer dates and notebook execution are capped at Validation end until the one-time OOS test is recorded.",
  },
  {
    id: "pm",
    label: "Portfolio manager",
    summary: "Turn validated research into a layered book, choose the OOS route deliberately and review the ledger.",
    steps: [
      {
        title: "Save Alpha and Beta funds",
        text: "Assign each strategy a role in Strategy Console. A project needs at least one alpha and exactly one beta fund to freeze.",
        href: "/strategies",
        hrefLabel: "Strategy Console",
      },
      {
        title: "Layer the portfolio",
        text: "Set sleeve dials (0–2x), keep alpha and beta roles intact and run the blended Train/Validation book.",
        href: "/portfolio",
        hrefLabel: "Portfolio & Layers",
      },
      {
        title: "Decide on optimization",
        text: "Optional: run a Validation optimization with the target TE you want to carry into OOS. Without a recorded Validation optimization, only fixed-layer OOS is available.",
        href: "/risk",
        hrefLabel: "Risk & Optimization",
      },
      {
        title: "Freeze once, evaluate once",
        text: "Freeze the project, run either fixed-layer OOS or walk-forward OOS Optimization, then review results and exports.",
      },
    ],
    note: "Whichever one-time OOS route succeeds first locks the project forever. There is no unfreeze or OOS reset.",
  },
  {
    id: "api",
    label: "API developer",
    summary: "Drive the same accounting engine, governance gates and exports programmatically over REST.",
    steps: [
      {
        title: "Check health and capabilities",
        text: "Backend runs on http://localhost:8000/api with Swagger at /docs. Probe accounting readiness before launching jobs.",
        href: "/guides/api",
        hrefLabel: "API & Examples",
      },
      {
        title: "Start an accounting job",
        text: "Use /api/accounting/backtest/start, /portfolio/start or /optimize/start, then poll /api/accounting/jobs/{job_id}.",
      },
      {
        title: "Read the persisted result",
        text: "Fetch /api/accounting/runs/{run_id} plus /holdings, /ledger, /events, /trades and /export.",
      },
      {
        title: "Respect project rules",
        text: "Pass project_id and split_stage (train | validation | oos). OOS runs must match the linked saved portfolio and freeze rules.",
      },
    ],
    note: "Only the latest run is retained; each successful run replaces the previous artifacts. Saved strategies and portfolios are the durable library.",
    snippet: {
      label: "Start a Validation accounting backtest",
      code: `curl -X POST http://localhost:8000/api/accounting/backtest/start \\
  -H "Content-Type: application/json" \\
  -d '{
    "code": "<on_rebalance code>",
    "symbols": ["SPY"],
    "start": "2020-01-01",
    "end": "2024-12-31",
    "project_id": "<project_id>",
    "split_stage": "validation"
  }'`,
    },
  },
  {
    id: "agent",
    label: "Agent",
    summary: "Connect an AI or coding agent to the accounting tools, with the same governance gates as the UI.",
    steps: [
      {
        title: "Spawn the MCP server over stdio",
        text: "Default transport has zero network surface: local agents spawn python -m app.mcp from backend/.",
      },
      {
        title: "Run accounting compute",
        text: "run_accounting_backtest starts and persists the latest run; read it with get_latest_accounting_run, get_accounting_holdings, get_accounting_ledger, get_accounting_events and export_accounting_fact_sheet.",
      },
      {
        title: "Opt in to writes separately",
        text: "Strategy, project-lifecycle and settings writes stay off unless HEIMDALL_MCP_ENABLE_WRITE_TOOLS is set; accepted mutations are audited.",
      },
      {
        title: "Stage live actions for humans",
        text: "With live tools enabled, preview_rebalance only stages a pending action. No agent tool can place, modify or submit an order.",
      },
    ],
    note: "HTTP transport at /mcp is optional and token-gated. Agents share immutable dates, the OOS lock and freeze rules.",
    snippet: {
      label: "stdio MCP launch",
      code: `cd backend
python -m app.mcp

# or from the repo root with Docker:
docker compose exec -T backend python -m app.mcp`,
    },
  },
];

type Concept = {
  id: string;
  title: string;
  tone: string;
  summary: string;
  detail: string;
};

const CONCEPTS: Concept[] = [
  {
    id: "pit",
    title: "Point-in-time data",
    tone: "var(--series-1)",
    summary: "Universes and index membership reflect the signal date, not today.",
    detail:
      "With a point-in-time index universe, snapshot.bars contains that day's actual constituents and departed names disappear from the snapshot. Index views show constituents as of a date plus additions and removals with effective dates. Market data is fetched per run from Norgate into memory and discarded; no local market-data store exists.",
  },
  {
    id: "t1",
    title: "Signal T → T+1 close",
    tone: "var(--series-2)",
    summary: "Decisions made after day N data executes at day N+1 close.",
    detail:
      "on_rebalance receives bars through the signal day N only. Target weights execute at day N+1's close auction, so the first realized return is N+1 → N+2. The strategy never sees future bars, and portfolio and optimizer runs use the same signal-to-execution calendar.",
  },
  {
    id: "shares",
    title: "Whole-share accounting",
    tone: "var(--series-3)",
    summary: "Target weights are intentions; trades are whole shares and integer futures.",
    detail:
      "Small positions and high-priced shares round to whole shares; futures trade in integer contracts sized by point value. Auction fills include spread, slippage, impact, commissions and ADV participation caps. Orders clipped by capacity can expire and appear under Rejections & Execution Exceptions.",
  },
  {
    id: "ledger",
    title: "Double-entry ledger",
    tone: "var(--series-4)",
    summary: "Every run posts cash, collateral, positions, FX and costs to one journal.",
    detail:
      "Each run produces a paginated double-entry journal, daily holdings with cash by currency (operating, restricted collateral, parked, futures margin and free cash), corporate-action events, trial balance and an accounting identity check. Every result tab and export reads from this same ledger-backed simulation.",
  },
  {
    id: "te",
    title: "Walk-forward TE optimization",
    tone: "var(--series-6)",
    summary: "Ex-ante target tracking error with allocations re-estimated from past data only.",
    detail:
      "Sleeve return histories come from the ledger engine. On each allocation decision date, weights are re-estimated using only ex-post sleeve returns strictly before that date, then applied at T+1 close with no lookahead. The run reports weight history, per-sleeve diagnostics and realized ex-post TE, which can differ slightly from the ex-ante target.",
  },
  {
    id: "ml",
    title: "ML artifacts",
    tone: "var(--series-5)",
    summary: "Models are plain-JSON files, not pickles, loaded read-only by strategies.",
    detail:
      "Notebooks build leak-free panels and cross-sectional models, then save a JSON artifact with feature spec, scaler, coefficients, hyperparameters and metrics. Strategy Console, OOS and live code can load models read-only; only notebooks can save them, and saving model files is locked for frozen projects.",
  },
];

type GlossaryTerm = {
  id: string;
  term: string;
  group: string;
  short: string;
  detail: string;
};

const GLOSSARY: GlossaryTerm[] = [
  {
    id: "alpha-beta",
    term: "Alpha vs beta fund",
    group: "Roles",
    short: "Alpha funds pursue active return; the single beta fund is the passive market core.",
    detail:
      "Saved strategies carry a layer_type of alpha or beta. Freezing needs at least one linked alpha fund, exactly one linked beta fund and a layered portfolio with both sleeve types. A portfolio allows at most one beta sleeve.",
  },
  {
    id: "sleeve",
    term: "Sleeve",
    group: "Portfolio",
    short: "One strategy's allocation inside a layered portfolio, keeping its alpha or beta role.",
    detail:
      "Each sleeve has editable dials (0–2x slider plus numeric input); total allocation is displayed and does not have to sum to 1. A frozen project's fixed-layer OOS runs the saved sleeves and weights unchanged.",
  },
  {
    id: "pit",
    term: "Point-in-time universe",
    group: "Data",
    short: "Universe membership as of the signal date, not today's constituents.",
    detail:
      "With universe_index, snapshot.bars contains that day's actual index members across the whole index plus an automatic index benchmark; departed names disappear from the snapshot. Index details also show additions and removals with effective dates.",
  },
  {
    id: "t1",
    term: "T+1 close",
    group: "Execution",
    short: "Signal on day N executes at day N+1's close auction; first realized return is N+1 → N+2.",
    detail:
      "on_rebalance sees bars through signal day N only. Positive weights are long and negative weights short; fills happen at the next day's close auction, not at the signal-day close.",
  },
  {
    id: "whole-share",
    term: "Whole-share accounting",
    group: "Accounting",
    short: "Target weights are intentions; trades are whole shares and integer futures contracts.",
    detail:
      "Small positions and high-priced shares round, and futures size by point value. Fills include auction spread, slippage, impact, commissions and ADV participation caps; clipped orders can expire and appear under Rejections & Execution Exceptions.",
  },
  {
    id: "exante-expost",
    term: "Ex-ante vs ex-post tracking error",
    group: "Risk",
    short:
      "Ex-ante TE is the optimizer's forward-looking constraint; ex-post TE is realized against the benchmark afterward.",
    detail:
      "The optimizer limits expected ex-ante TE at each decision using prior returns. The completed run reports realized ex-post TE from the simulated benchmark comparison, which can differ slightly from the ex-ante target.",
  },
  {
    id: "te-basis",
    term: "te_basis",
    group: "Risk",
    short:
      "Which risk basis the optimizer constrained on the latest decision: benchmark_tracking_error or portfolio_volatility.",
    detail:
      "benchmark_tracking_error constrains expected ex-ante TE vs the common index benchmark using prior sleeve and benchmark returns. If no common benchmark or covariance is available at a decision, it falls back to portfolio_volatility (total-volatility budgeting) for that decision; run diagnostics report the basis used.",
  },
  {
    id: "ic-breadth",
    term: "IC, breadth & IR",
    group: "Diagnostics",
    short:
      "Per-sleeve diagnostics: approximate IC, breadth, effective breadth, implied/realized IR and active risk.",
    detail:
      "Breadth is roughly active positions × 252 and overstates daily rebalancing; effective breadth discounts serial correlation. Implied IR is an estimate from the allocation inputs, while realized IR and active risk come from the simulated sleeve history. Read them alongside the full weight history, not as guarantees.",
  },
  {
    id: "cash",
    term: "Cash buckets",
    group: "Accounting",
    short:
      "Operating + Parked + Restricted collateral = Total cash; Free/available = Operating + Parked; futures margin is tracked separately.",
    detail:
      "Operating cash is unrestricted cash outside subaccounts; restricted cash is per-short collateral; parked cash is swept and liquid; free cash (operating + parked) is available for trading; total cash includes restricted collateral. Futures margin cash is held per contract and shown separately, with per-subaccount rows and definitions on Daily Holdings.",
  },
  {
    id: "lifecycle",
    term: "Project lifecycle",
    group: "Governance",
    short: "building → frozen → deployed; frozen and deployed projects are immutable forever.",
    detail:
      "building: editable brief, links and artifacts, Train/Validation only. frozen: brief, dates, links and linked artifacts locked; one one-time OOS route remains runnable. deployed: one-time OOS recorded with its framework; still frozen forever. There is no unfreeze or OOS reset.",
  },
  {
    id: "oos-framework",
    term: "oos_framework",
    group: "Governance",
    short: "fixed_layers or risk_optimization — the framework recorded when the one-time OOS test succeeds.",
    detail:
      "Fixed-layer OOS from Portfolio & Layers records fixed_layers and skips risk optimization. Walk-forward OOS Optimization from Risk & Optimization records risk_optimization and requires a Validation optimization recorded before freeze.",
  },
  {
    id: "oos-route",
    term: "One-time OOS route",
    group: "Governance",
    short: "After freeze, run either fixed-layer OOS or walk-forward OOS Optimization exactly once.",
    detail:
      "Fixed-layer OOS works for any frozen project with a valid layered portfolio. Optimized OOS exists only when a Validation optimization was recorded; it reuses the recorded target TE, mode and allocation frequency. Whichever route succeeds first locks the project forever. Strategy Console never offers OOS.",
  },
  {
    id: "run-id",
    term: "run_id & latest-run-only",
    group: "Results",
    short: "Each successful accounting run persists a run_id, but it replaces the previous latest run.",
    detail:
      "There is no run-history archive. Export any report you want to keep before rerunning; saved strategies, portfolios and projects are the durable library, and rerunning a saved artifact reproduces results.",
  },
];

const FAQ_CATEGORIES = [
  "All",
  "Governance",
  "Data & runs",
  "Research & ML",
  "Live",
  "Setup",
] as const;
type FaqCategory = (typeof FAQ_CATEGORIES)[number];

type Faq = { id: string; category: Exclude<FaqCategory, "All">; q: string; a: string };

const FAQS: Faq[] = [
  {
    id: "oos-locked",
    category: "Governance",
    q: "The OOS window is disabled or I get a project workflow error.",
    a: "That is the governance gate. While a project is building—and while frozen before its one-time OOS test is recorded—OOS data is hidden everywhere (accounting, notebooks/explorer, strategies, portfolio, optimization) and access is capped at Validation end. Finish Train/Validation work, layer the portfolio and freeze, then choose one one-time OOS route: fixed layer weights in Portfolio & Layers (risk optimization is skipped), or walk-forward OOS Optimization in Risk & Optimization if a Validation optimization was recorded before freezing. Whichever runs first locks the project forever.",
  },
  {
    id: "freeze-disabled",
    category: "Governance",
    q: "The Freeze project button is disabled.",
    a: "Freeze needs at least one linked alpha fund, exactly one linked beta fund, and a linked layered portfolio containing alpha and beta sleeves with non-zero total weight. Save strategies with the right Alpha/Beta role and the layered portfolio while the project is active so they link automatically.",
  },
  {
    id: "oos-opt-unavailable",
    category: "Governance",
    q: "The optimized one-time OOS button is unavailable.",
    a: "OOS Optimization requires a completed Validation optimization recorded on the project before freeze. After freeze, it reuses that recorded mode, target TE and allocation frequency across the OOS window. Without the record, fixed-layer OOS in Portfolio & Layers still works and skips optimization.",
  },
  {
    id: "edit-locked",
    category: "Governance",
    q: "I cannot edit a strategy, notebook or portfolio anymore.",
    a: "It is linked to a frozen or deployed project, or the active project is frozen. Freezing permanently locks the project brief, links and linked artifacts (409 on edits/deletes). Linked notebooks and strategies are read-only with disabled controls, not-allowed cursor/tooltips, and frozen project notebooks cannot execute or save ML models. The project workspace itself can still be deleted (linked artifacts remain in the library). There is no unfreeze or OOS reset.",
  },
  {
    id: "live-disabled",
    category: "Live",
    q: "The live Submit Rebalance button is disabled.",
    a: "Live deployment is under construction: Live Paper preview, rebalance and confirm are disabled for any portfolio linked to a project that is not deployed (including frozen projects), with disabled not-allowed controls and backend rejection. When live is re-enabled, type confirm trades to enable Submit Rebalance (Paper); agent-staged rebalances must be confirmed in Pending Confirmations before the 24h expiry.",
  },
  {
    id: "health-red",
    category: "Setup",
    q: "The NDU or IB GATEWAY status dot is red.",
    a: "NDU: click Start NDU in the header (in Docker, the host supervisor on :38890 must be running; docker_up.ps1 starts it). IB Gateway: check the paper credentials in .env, open noVNC at http://localhost:6080/ to accept a 2FA prompt, and if the Gateway says the version is unsupported pull ibgateway and recreate the service.",
  },
  {
    id: "warmup",
    category: "Data & runs",
    q: "A run starts later than requested or says Warmup start adjusted.",
    a: "The strategy declared WARMUP_DAYS more history than the data source covers before your start date. The engine moves the effective start to data_coverage_start + warmup so trading begins with real history instead of a flat prefix. Lower WARMUP_DAYS or pick a later start.",
  },
  {
    id: "capacity",
    category: "Data & runs",
    q: "A result is flat or low-exposure with a Liquidity / capacity limited banner.",
    a: "Orders were clipped by the ADV participation cap, residuals expired, or names fell below the minimum ADV filter. Check Rejections & Execution Exceptions, then adjust AUM, participation/ADV settings or residual carry, or choose a more liquid universe.",
  },
  {
    id: "permission-oos",
    category: "Governance",
    q: "I get PermissionError when a request touches OOS data.",
    a: "That is the project data cap. OOS data is hidden and rejected everywhere while building, and it is still hidden while frozen until the one-time OOS test is recorded — freezing alone does not lift the cap. Only a successful one-time OOS run on the saved layered portfolio (fixed layers, or walk-forward optimization when a Validation optimization was recorded) records the OOS result and lifts the cap.",
  },
  {
    id: "oos-retry",
    category: "Governance",
    q: "My one-time OOS run failed — is the project locked?",
    a: "No. A failed OOS run records nothing on the project and can be retried. Only a successful OOS completion records the result and oos_framework (fixed_layers or risk_optimization) and locks the project forever; there is no unfreeze or OOS reset after success.",
  },
  {
    id: "date-window",
    category: "Data & runs",
    q: "I get a date-window mismatch, split_stage requires project_id, or an exactly-one-of symbols | universe_index error.",
    a: "With split_stage set, start and end must exactly match the project's split window from GET /api/projects/{id} (omit split_stage for custom Train/Validation dates while building). split_stage also requires project_id, and every strategy or sleeve request must provide exactly one of symbols or universe_index.",
  },
  {
    id: "notebook-limits",
    category: "Research & ML",
    q: "A notebook kernel is stuck, or table output was truncated.",
    a: "Reset a kernel session with POST /api/research/notebooks/{notebook_id}/kernel/reset; the in-memory LRU kernel holds at most 64 sessions. Tables render the first 200 rows with a truncated flag and stdout is capped at 30,000 characters. There is no hard kill for hung code, so avoid unbounded loops in notebook and strategy code.",
  },
  {
    id: "ndu-capability",
    category: "Setup",
    q: "How do I check NDU reachability, entitlement or data capabilities?",
    a: "The header NDU dot and Start NDU control confirm reachability; GET /api/data-status/ndu reports NDU status and GET /api/accounting/capabilities runs a read-only probe of what the local Norgate subscription or trial currently exposes. GET /api/data-coverage shows the cached coverage window. If NDU is unreachable or a requested database is not entitled, runs fail with a data error — fix NDU or choose covered data.",
  },
  {
    id: "ml-overwrite",
    category: "Research & ML",
    q: "ml.save_model says a model with that name already exists.",
    a: "Pass overwrite=True to replace the existing artifact, or choose a new name. Saving model files is only available in notebooks while the project is active; frozen-project notebook execution and ML model saves are locked. Strategy Console, OOS and live strategy code can load models read-only.",
  },
  {
    id: "leverage",
    category: "Data & runs",
    q: "A leverage setting warns, or margin borrowing is rejected above 1x.",
    a: "Leverage above 1x warns unless both allow_margin and allow_revolver are enabled in Settings. Borrowing can exceed 1x within max_gross_leverage while preserving the independent free-cash floor (default 2%).",
  },
  {
    id: "latest-run",
    category: "Data & runs",
    q: "My previous result disappeared after I ran again.",
    a: "Only the latest accounting run is retained; each successful run replaces the previous latest artifacts and run_id. Export any CSV, Excel or PDF report you want to keep before rerunning. Saved strategies, portfolios and projects are the durable library; there is no run-history archive.",
  },
  {
    id: "live-blocked",
    category: "Live",
    q: "Live preview or rebalance is blocked for my portfolio.",
    a: "While live deployment is under construction, preview, rebalance and confirm are rejected for any portfolio linked to a project whose status is not deployed (including building and frozen projects), with disabled not-allowed controls and backend rejection. No IBKR orders are placed; only an explicitly deployed project could reach the paper account when live is re-enabled.",
  },
];

const RESULT_TABS: { title: string; text: string }[] = [
  {
    title: "Summary",
    text: "KPI tiles, ex-post risk/return stats, sleeve allocation, NAV vs benchmark, P&L attribution, balance-sheet reconciliation and Rejections & Execution Exceptions.",
  },
  {
    title: "Daily Holdings",
    text: "Positions and cash by currency: operating, restricted collateral, parked, futures margin, free/available and total cash, plus per-subaccount rows and definitions.",
  },
  {
    title: "Events / Corporate Actions",
    text: "Dividends, splits, short sales/covers, borrow accruals, futures rolls, delisting and index-removal exits, and daily margin borrow/repayment summaries.",
  },
  {
    title: "Ledger",
    text: "Paginated double-entry journal filterable by date and account prefix, showing debit and credit postings.",
  },
  {
    title: "Trades",
    text: "Fills with auction price, bps, participation and commission, plus Rejected Orders with reasons.",
  },
];

const EXPORTS: { label: string; hint: string }[] = [
  {
    label: "CSV zip",
    hint: "Summary, NAV, returns, exposure, holdings, cash, events, fills, rejected, ledger, trial balance, benchmark",
  },
  { label: "Excel", hint: "Multi-sheet workbook" },
  { label: "PDF Board Review", hint: "Full 10-page Board / IC review" },
  { label: "PDF IC Pack", hint: "Condensed 4-page pack" },
  { label: "PDF Fact Sheet", hint: "Dense 1-page Investor / LP fact sheet" },
];

const DOCS: { path: string; blurb: string }[] = [
  { path: "docs/USER_GUIDE.md", blurb: "Full human operator manual — every page, workflow and FAQ." },
  { path: "docs/AGENT_GUIDE.md", blurb: "AI/coding agents and MCP clients: transports, tools, safety, config." },
  { path: "docs/MCP.md", blurb: "MCP server transports, gating phases, Docker registration." },
  { path: "docs/API.md", blurb: "REST endpoints, request/response shapes, exports." },
  { path: "docs/ML_FRAMEWORK.md", blurb: "ml helpers, cross-sectional models, JSON model artifacts." },
  { path: "docs/ACCOUNTING.md", blurb: "Double-entry ledger, execution, cash/shorts/futures, Norgate." },
  { path: "docs/WRITING_STRATEGIES.md", blurb: "How to write and optimize on_rebalance code." },
  { path: "docs/FUNCTIONS_EXAMPLES.md", blurb: "Sandbox/API function reference, worked examples and code-performance best practices." },
];

/* --------------------------------------------------------------------------------------------
 * Small UI primitives
 * ------------------------------------------------------------------------------------------ */

function jumpTo(id: string, onSelect?: (id: string) => void) {
  onSelect?.(id);
  if (typeof document === "undefined") return;
  const el = document.getElementById(id);
  if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  }

  return (
    <button
      type="button"
      onClick={copy}
      className="rounded border px-2 py-0.5 text-[10.5px] transition-colors"
      style={{
        borderColor: "var(--border)",
        background: "var(--panel-raised)",
        color: copied ? "var(--status-good)" : "var(--text-secondary)",
      }}
      aria-label="Copy code"
    >
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

function CodeBlock({
  label,
  code,
  tone = "var(--series-1)",
}: {
  label?: string;
  code: string;
  tone?: string;
}) {
  return (
    <div className="overflow-hidden rounded border" style={{ borderColor: "var(--border)", background: "var(--plane)" }}>
      {label && (
        <div
          className="flex items-center justify-between gap-3 border-b px-3 py-2"
          style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
        >
          <span className="text-[11px] font-medium" style={{ color: tone }}>
            {label}
          </span>
          <CopyButton text={code} />
        </div>
      )}
      <pre className="tabular overflow-x-auto px-3 py-3 text-[11px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
        {code}
      </pre>
    </div>
  );
}

function Section({
  id,
  eyebrow,
  title,
  description,
  action,
  children,
}: {
  id: string;
  eyebrow: string;
  title: string;
  description?: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section id={id} className="panel p-5" style={{ scrollMarginTop: 12 }}>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="panel-label">{eyebrow}</div>
          <h2 className="mt-1 text-[17px] font-semibold tracking-tight">{title}</h2>
          {description && (
            <p className="mt-1.5 max-w-2xl text-[12.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
              {description}
            </p>
          )}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

function Card({
  title,
  tone = "var(--series-1)",
  children,
}: {
  title: string;
  tone?: string;
  children: ReactNode;
}) {
  return (
    <div
      className="rounded border p-4"
      style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
    >
      <div className="mb-1.5 text-[12px] font-semibold" style={{ color: tone }}>
        {title}
      </div>
      <div className="text-[12px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
        {children}
      </div>
    </div>
  );
}

function Disclosure({
  title,
  hint,
  defaultOpen = false,
  children,
}: {
  title: string;
  hint?: string;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="rounded border" style={{ borderColor: "var(--border)" }}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left"
      >
        <span className="min-w-0">
          <span className="block text-[12.5px] font-medium">{title}</span>
          {hint && (
            <span className="mt-0.5 block text-[11.5px]" style={{ color: "var(--text-muted)" }}>
              {hint}
            </span>
          )}
        </span>
        <span className="text-[12px]" style={{ color: open ? "var(--series-1)" : "var(--text-muted)" }}>
          {open ? "▾" : "▸"}
        </span>
      </button>
      {open && (
        <div className="border-t px-4 py-4" style={{ borderColor: "var(--border)" }}>
          {children}
        </div>
      )}
    </div>
  );
}

function FaqItem({
  index,
  faq,
  open,
  onToggle,
}: {
  index: number;
  faq: Faq;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <div className="rounded border" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}>
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left"
      >
        <span className="flex min-w-0 items-baseline gap-2.5">
          <span className="tabular text-[10.5px]" style={{ color: "var(--text-muted)" }}>
            {String(index + 1).padStart(2, "0")}
          </span>
          <span className="text-[12.5px] font-medium">{faq.q}</span>
        </span>
        <span className="text-[12px]" style={{ color: open ? "var(--series-1)" : "var(--text-muted)" }}>
          {open ? "▾" : "▸"}
        </span>
      </button>
      {open && (
        <div
          className="border-t px-4 py-3 text-[12px] leading-relaxed"
          style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}
        >
          {faq.a}
        </div>
      )}
    </div>
  );
}

/* --------------------------------------------------------------------------------------------
 * Page
 * ------------------------------------------------------------------------------------------ */

export default function GuidesPage() {
  const [activeToc, setActiveToc] = useState<string>("workflow");
  const [role, setRole] = useState<RoleId>("researcher");
  const [openConcept, setOpenConcept] = useState<string | null>("pit");
  const [openGlossary, setOpenGlossary] = useState<string | null>("alpha-beta");
  const [faqQuery, setFaqQuery] = useState<string>("");
  const [faqCategory, setFaqCategory] = useState<FaqCategory>("All");
  const [openFaq, setOpenFaq] = useState<string | null>("oos-locked");

  const activeRole = ROLE_PATHS.find((r) => r.id === role) ?? ROLE_PATHS[0];

  const filteredFaqs = useMemo(() => {
    const q = faqQuery.trim().toLowerCase();
    return FAQS.filter((f) => {
      const matchesCategory = faqCategory === "All" || f.category === faqCategory;
      const matchesQuery = !q || f.q.toLowerCase().includes(q) || f.a.toLowerCase().includes(q);
      return matchesCategory && matchesQuery;
    });
  }, [faqQuery, faqCategory]);

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-5 pb-10">
      {/* Top document tabs */}
      <header className="panel flex flex-wrap items-center justify-between gap-3 px-3 py-2">
        <div className="flex flex-wrap items-center gap-3">
          <span className="panel-label px-1.5">Heimdall guides</span>
          <nav
            className="flex flex-wrap items-center gap-1 rounded border p-1"
            style={{ borderColor: "var(--border)", background: "var(--plane)" }}
            aria-label="Guide sections"
          >
            {GUIDE_TABS.map((tab) => (
              <Link
                key={tab.href}
                href={tab.href}
                aria-current={tab.active ? "page" : undefined}
                className="rounded px-3 py-1.5 text-[11.5px] font-medium transition-colors"
                style={{
                  background: tab.active ? "var(--panel-raised)" : "transparent",
                  color: tab.active ? "var(--text-primary)" : "var(--text-secondary)",
                  boxShadow: tab.active ? "inset 0 -2px 0 var(--series-1)" : undefined,
                }}
              >
                {tab.label}
              </Link>
            ))}
          </nav>
        </div>
        <Link href="/" className="px-1.5 text-[11.5px]" style={{ color: "var(--series-1)" }}>
          Open Project Home →
        </Link>
      </header>

      {/* Hero */}
      <section className="panel overflow-hidden">
        <div
          className="p-6 md:p-8"
          style={{
            borderBottom: "1px solid var(--border)",
            background:
              "radial-gradient(1100px 340px at 0% 0%, rgba(57, 135, 229, 0.14), transparent 62%), radial-gradient(700px 240px at 100% 0%, rgba(217, 89, 38, 0.08), transparent 65%)",
          }}
        >
          <div className="flex flex-wrap items-start justify-between gap-6">
            <div className="min-w-0 max-w-2xl">
              <div className="panel-label mb-2">Documentation & overview</div>
              <h1 className="text-2xl font-semibold tracking-tight md:text-[30px] md:leading-tight">
                From research idea to governed paper portfolio.
              </h1>
              <p className="mt-3 text-[13px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                Heimdall connects one project through immutable Train / Validation / OOS dates, a
                ledger-backed whole-share accounting engine and a single one-time OOS evaluation.
                Use this overview to navigate every page; open the tabs above for the function
                reference and API examples.
              </p>
              <div className="mt-5 flex flex-wrap items-center gap-2">
                <Link href="/" className="btn-primary">
                  Open Project Home →
                </Link>
                <Link
                  href="/research"
                  className="rounded border px-3 py-1.5 text-[11.5px]"
                  style={{ borderColor: "var(--border)", background: "var(--panel)", color: "var(--series-1)" }}
                >
                  Start with Research
                </Link>
                <Link
                  href="/guides/examples"
                  className="rounded border px-3 py-1.5 text-[11.5px]"
                  style={{ borderColor: "var(--border)", background: "var(--panel)", color: "var(--series-1)" }}
                >
                  Functions &amp; Examples →
                </Link>
                <Link
                  href="/guides/api"
                  className="rounded border px-3 py-1.5 text-[11.5px]"
                  style={{ borderColor: "var(--border)", background: "var(--panel)", color: "var(--series-1)" }}
                >
                  API &amp; Examples →
                </Link>
              </div>
            </div>
            <div
              className="w-full max-w-xs rounded border p-4 text-[11.5px]"
              style={{ borderColor: "var(--border)", background: "var(--panel)" }}
            >
              <div className="panel-label mb-2.5">At a glance</div>
              <div className="flex flex-col gap-2.5" style={{ color: "var(--text-secondary)" }}>
                <div className="flex items-start gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: "var(--status-good)" }} />
                  <span>Header dots show NDU and IB Gateway health; Start NDU appears when NDU is down.</span>
                </div>
                <div className="flex items-start gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: "var(--status-warning)" }} />
                  <span>OOS data stays hidden until freeze unlocks one one-time OOS route; the first run locks the project.</span>
                </div>
                <div className="flex items-start gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: "var(--series-1)" }} />
                  <span>Every result is whole-share, ledger-backed accounting with cash, collateral, FX and costs.</span>
                </div>
                <div className="flex items-start gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: "var(--series-2)" }} />
                  <span>Live Paper is paper-only and under construction; live controls are blocked for non-deployed projects.</span>
                </div>
              </div>
            </div>
          </div>

          {/* Quick start */}
          <div className="mt-6 border-t pt-5" style={{ borderColor: "var(--border)" }}>
            <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
              <div className="panel-label">Quick start</div>
              <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                Four steps from blank project to recorded OOS result
              </span>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
              {QUICK_START.map((step) => (
                <Link
                  key={step.number}
                  href={step.href}
                  className="rounded border p-4 transition-colors"
                  style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="tabular text-[10.5px] font-semibold" style={{ color: "var(--series-1)" }}>
                      {step.number}
                    </span>
                    <span className="text-[11px]" style={{ color: "var(--series-1)" }}>
                      Open →
                    </span>
                  </div>
                  <div className="mt-1.5 text-[12.5px] font-semibold">{step.title}</div>
                  <div className="mt-1 text-[11.5px] leading-snug" style={{ color: "var(--text-muted)" }}>
                    {step.blurb}
                  </div>
                </Link>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* Role-based paths */}
      <section id="roles" className="panel p-5" style={{ scrollMarginTop: 12 }}>
        <div className="mb-4">
          <div className="panel-label">Role-based paths</div>
          <h2 className="mt-1 text-[17px] font-semibold tracking-tight">Start where your work begins</h2>
        </div>
        <div
          className="flex flex-wrap gap-1 rounded border p-1"
          style={{ borderColor: "var(--border)", background: "var(--plane)" }}
          role="tablist"
          aria-label="Role paths"
        >
          {ROLE_PATHS.map((r) => {
            const selected = r.id === role;
            return (
              <button
                key={r.id}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setRole(r.id)}
                className="rounded px-3 py-1.5 text-[11.5px] font-medium transition-colors"
                style={{
                  background: selected ? "var(--panel-raised)" : "transparent",
                  color: selected ? "var(--text-primary)" : "var(--text-secondary)",
                  boxShadow: selected ? "inset 0 -2px 0 var(--series-1)" : undefined,
                }}
              >
                {r.label}
              </button>
            );
          })}
        </div>
        <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,0.85fr)]">
          <div>
            <p className="text-[12.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
              {activeRole.summary}
            </p>
            <div className="mt-3 flex flex-col gap-2">
              {activeRole.steps.map((step, i) => (
                <div
                  key={step.title}
                  className="flex gap-3 rounded border p-3"
                  style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
                >
                  <span
                    className="tabular mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold"
                    style={{ background: "var(--plane)", color: "var(--series-1)" }}
                  >
                    {i + 1}
                  </span>
                  <div className="min-w-0">
                    <div className="text-[12px] font-semibold">
                      {step.title}
                      {step.href && (
                        <>
                          {" "}
                          <Link href={step.href} className="text-[11.5px] font-normal" style={{ color: "var(--series-1)" }}>
                            {step.hrefLabel ?? "Open"} →
                          </Link>
                        </>
                      )}
                    </div>
                    <div className="mt-0.5 text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                      {step.text}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>
          <div className="flex flex-col gap-3">
            {activeRole.snippet && (
              <CodeBlock label={activeRole.snippet.label} code={activeRole.snippet.code} />
            )}
            <div
              className="rounded border p-4 text-[11.5px] leading-relaxed"
              style={{ borderColor: "var(--border)", background: "var(--plane)", color: "var(--text-secondary)" }}
            >
              <div className="panel-label mb-1.5">Good to know</div>
              {activeRole.note}
            </div>
          </div>
        </div>
      </section>

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-[220px_minmax(0,1fr)]">
        {/* Table of contents */}
        <aside className="hidden xl:block">
          <div className="panel sticky top-2 p-2">
            <div className="panel-label px-2 pb-2 pt-1">On this page</div>
            <nav className="flex flex-col gap-0.5">
              {TOC.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => jumpTo(item.id, setActiveToc)}
                  className="block rounded-r px-2.5 py-1.5 text-left text-[11.5px] transition-colors"
                  style={{
                    color: activeToc === item.id ? "var(--text-primary)" : "var(--text-muted)",
                    background: activeToc === item.id ? "var(--panel-raised)" : "transparent",
                    borderLeft:
                      activeToc === item.id ? "2px solid var(--series-1)" : "2px solid transparent",
                  }}
                >
                  {item.label}
                </button>
              ))}
            </nav>
            <div
              className="mt-2 border-t px-2 pt-2.5 text-[10.5px] leading-snug"
              style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
            >
              Simulation only — not investment advice. Live Paper is IBKR paper-only.
            </div>
            <div className="mt-3 flex flex-wrap gap-1.5 px-2 pb-1">
              {QUICK_LINKS.map((l) => (
                <Link
                  key={l.href}
                  href={l.href}
                  className="rounded px-2 py-1 text-[10.5px] transition-colors"
                  style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
                >
                  {l.label}
                </Link>
              ))}
            </div>
          </div>
        </aside>

        {/* Content */}
        <div className="flex min-w-0 flex-col gap-5">
          {/* Mobile TOC */}
          <div className="panel flex gap-1.5 overflow-x-auto p-2 xl:hidden">
            {TOC.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => jumpTo(item.id, setActiveToc)}
                className="shrink-0 rounded px-2.5 py-1 text-[10.5px] whitespace-nowrap"
                style={{
                  background: activeToc === item.id ? "var(--series-1)" : "var(--panel-raised)",
                  color: activeToc === item.id ? "var(--plane)" : "var(--text-secondary)",
                }}
              >
                {item.label}
              </button>
            ))}
          </div>

          <Section
            id="workflow"
            eyebrow="01 · Workspace"
            title="Project Home and the five-step workflow"
            description="Create a project from the sidebar (+ New project) with a name, objective, index universe, benchmark and four immutable date boundaries. Saving a notebook, strategy or portfolio while a project is active links it automatically."
            action={
              <Link href="/" className="text-[11.5px]" style={{ color: "var(--series-1)" }}>
                Open Project Home →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-5">
              {WORKFLOW_STEPS.map((step) => (
                <Link
                  key={step.number}
                  href={step.href}
                  className="rounded border p-4 transition-colors"
                  style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
                >
                  <div className="tabular text-[10.5px] font-semibold" style={{ color: "var(--series-1)" }}>
                    {step.number}
                  </div>
                  <div className="mt-1 text-[12.5px] font-semibold">{step.label}</div>
                  <div className="mt-1 text-[11.5px] leading-snug" style={{ color: "var(--text-muted)" }}>
                    {step.blurb}
                  </div>
                  <div className="mt-2.5 text-[11px]" style={{ color: "var(--series-1)" }}>
                    Open step →
                  </div>
                </Link>
              ))}
            </div>
            <div
              className="mt-4 rounded border px-4 py-3 text-[12px] leading-relaxed"
              style={{ borderColor: "var(--border)", background: "var(--plane)", color: "var(--text-secondary)" }}
            >
              <b>Project Home</b> holds the editable brief (while building), the locked date cards, a
              lifecycle checklist, linked notebooks/strategies/portfolios and Delete (only while
              building; type the project name to confirm; linked artifacts are preserved). The sidebar
              marks a step complete once the project has a linked artifact for it, and Live deployment
              is a disabled under-construction notice rather than an action.
            </div>
          </Section>

          <Section
            id="lifecycle"
            eyebrow="02 · Research integrity"
            title="Dates, freeze rules and the one-time OOS routes"
            description="Four inputs — Beginning, Gate 1 (Validation starts), Gate 2 (OOS starts) and End of OOS — derive contiguous windows with no overlaps or gaps. Dates lock permanently at creation."
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
              {[
                {
                  title: "Train",
                  tone: "var(--series-1)",
                  range: "Beginning → day before Gate 1",
                  use: "Fit models and research features.",
                },
                {
                  title: "Validation",
                  tone: "var(--series-2)",
                  range: "Gate 1 → day before Gate 2",
                  use: "Compare variants, tune hyperparameters and record an optional optimization.",
                },
                {
                  title: "OOS test (one-time)",
                  tone: "var(--status-warning)",
                  range: "Gate 2 → End of OOS",
                  use: "Hidden until the one-time OOS test is recorded; one test only.",
                },
              ].map((w) => (
                <div
                  key={w.title}
                  className="rounded border p-4"
                  style={{ borderColor: "var(--border)", borderTopWidth: 2, borderTopColor: w.tone }}
                >
                  <div className="text-[12.5px] font-semibold" style={{ color: w.tone }}>
                    {w.title}
                  </div>
                  <div className="tabular mt-1.5 text-[11.5px]">{w.range}</div>
                  <div className="mt-1.5 text-[11.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                    {w.use}
                  </div>
                </div>
              ))}
            </div>

            <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2">
              <Card title="Fixed-layer OOS · closes in Portfolio & Layers" tone="var(--series-1)">
                After freeze, run the saved layered portfolio on the OOS window with a confirmation
                prompt. Sleeve weights stay exactly as saved and risk optimization is skipped. Works
                for any frozen project with a valid layered portfolio, even when no Validation
                optimization was recorded.
              </Card>
              <Card title="Walk-forward OOS Optimization · closes in Risk & Optimization" tone="var(--status-warning)">
                Available after freeze only if a completed Validation optimization was recorded on the
                project before freezing. It reuses the recorded target TE, mode and allocation frequency
                across the OOS window. If none was recorded, this route is unavailable.
              </Card>
            </div>
            <p className="mt-3 text-[11.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
              Strategy Console never offers an OOS window. Success records the framework (fixed layers
              or risk_optimization) permanently; there is no unfreeze or OOS reset.
            </p>

            <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-3">
              {[
                {
                  title: "building",
                  tone: "var(--series-1)",
                  text: "Editable brief, links and artifacts. Train/Validation runs only; OOS hidden everywhere.",
                },
                {
                  title: "frozen",
                  tone: "var(--status-warning)",
                  text: "Project and linked artifacts locked forever (project workspace can still be deleted; linked artifacts remain). Only one one-time OOS route is runnable.",
                },
                {
                  title: "deployed",
                  tone: "var(--status-good)",
                  text: "OOS recorded with its framework; frozen forever. Live deployment is under construction.",
                },
              ].map((s) => (
                <div
                  key={s.title}
                  className="rounded border p-4"
                  style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
                >
                  <div className="text-[11px] font-semibold uppercase tracking-wide" style={{ color: s.tone }}>
                    {s.title}
                  </div>
                  <div className="mt-1.5 text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                    {s.text}
                  </div>
                </div>
              ))}
            </div>

            <div className="mt-4 grid grid-cols-1 gap-3 lg:grid-cols-2">
              <div className="rounded border p-4" style={{ borderColor: "var(--border)" }}>
                <div className="panel-label mb-2.5">Freeze checklist</div>
                <div className="flex flex-col gap-2 text-[12px]" style={{ color: "var(--text-secondary)" }}>
                  <div className="flex items-start gap-2">
                    <span style={{ color: "var(--status-good)" }}>✓</span>
                    <span>
                      At least <b>1 linked alpha fund</b> (strategy with layer type Alpha).
                    </span>
                  </div>
                  <div className="flex items-start gap-2">
                    <span style={{ color: "var(--status-good)" }}>✓</span>
                    <span>
                      <b>Exactly 1 linked beta fund</b> (the market/passive core).
                    </span>
                  </div>
                  <div className="flex items-start gap-2">
                    <span style={{ color: "var(--status-good)" }}>✓</span>
                    <span>
                      A linked <b>layered portfolio</b> with at least one alpha sleeve and one beta
                      sleeve, non-zero total weight.
                    </span>
                  </div>
                </div>
              </div>
              <div className="rounded border p-4" style={{ borderColor: "var(--status-warning)" }}>
                <div className="panel-label mb-2.5" style={{ color: "var(--status-warning)" }}>
                  Locked once frozen
                </div>
                <ul
                  className="flex list-disc flex-col gap-1.5 pl-4 text-[11.5px] leading-relaxed"
                  style={{ color: "var(--text-secondary)" }}
                >
                  <li>Project brief, dates and links cannot be changed.</li>
                  <li>Linked notebooks, strategies and portfolios cannot be edited or deleted.</li>
                  <li>Non-OOS strategy, portfolio and optimization runs are rejected as deploy-only; the project workspace can still be deleted (linked artifacts remain unlocked in the library).</li>
                  <li>Linked artifacts are read-only in the UI with not-allowed cursor/tooltips; notebook execution and ML save_model are locked for frozen projects.</li>
                  <li>While building, accounting runs on/after OOS start are rejected, notebook execution is capped at Validation end and the explorer rejects dates past Validation end.</li>
                </ul>
              </div>
            </div>
          </Section>

          <Section
            id="concepts"
            eyebrow="03 · Mental model"
            title="Core concepts in plain language"
            description="Expand any concept for the detail that matters when reading a run or debugging a result."
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              {CONCEPTS.map((c) => {
                const open = openConcept === c.id;
                return (
                  <div
                    key={c.id}
                    className="rounded border"
                    style={{ borderColor: open ? c.tone : "var(--border)", background: "var(--panel-raised)" }}
                  >
                    <button
                      type="button"
                      onClick={() => setOpenConcept(open ? null : c.id)}
                      aria-expanded={open}
                      className="flex w-full items-start justify-between gap-3 p-4 text-left"
                    >
                      <span className="min-w-0">
                        <span className="block text-[12.5px] font-semibold" style={{ color: c.tone }}>
                          {c.title}
                        </span>
                        <span className="mt-1 block text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                          {c.summary}
                        </span>
                      </span>
                      <span className="mt-0.5 text-[12px]" style={{ color: open ? c.tone : "var(--text-muted)" }}>
                        {open ? "▾" : "▸"}
                      </span>
                    </button>
                    {open && (
                      <div
                        className="border-t px-4 py-3 text-[11.5px] leading-relaxed"
                        style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}
                      >
                        {c.detail}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </Section>

          <Section
            id="glossary"
            eyebrow="04 · Vocabulary"
            title="Glossary"
            description="Select a chip to open its definition. Terms match the labels used in results, diagnostics and API responses."
          >
            <div className="flex flex-wrap gap-1.5">
              {GLOSSARY.map((item) => {
                const open = openGlossary === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setOpenGlossary(open ? null : item.id)}
                    aria-expanded={open}
                    className="rounded-full border px-3 py-1.5 text-[11.5px] transition-colors"
                    style={{
                      borderColor: open ? "var(--series-1)" : "var(--border)",
                      background: open ? "var(--panel-raised)" : "var(--plane)",
                      color: open ? "var(--text-primary)" : "var(--text-secondary)",
                    }}
                  >
                    <span className="tabular text-[10px]" style={{ color: "var(--text-muted)" }}>
                      {item.group}
                    </span>{" "}
                    <span className="font-medium">{item.term}</span>
                  </button>
                );
              })}
            </div>
            {GLOSSARY.filter((item) => item.id === openGlossary).map((item) => (
              <div
                key={item.id}
                className="mt-4 rounded border p-4"
                style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
              >
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <div className="text-[13px] font-semibold" style={{ color: "var(--series-1)" }}>
                    {item.term}
                  </div>
                  <span className="panel-label">{item.group}</span>
                </div>
                <p className="mt-1.5 text-[12px] leading-relaxed" style={{ color: "var(--text-primary)" }}>
                  {item.short}
                </p>
                <p className="mt-2 text-[12px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                  {item.detail}
                </p>
              </div>
            ))}
            {!openGlossary && (
              <p className="mt-4 text-[11.5px]" style={{ color: "var(--text-muted)" }}>
                No term selected — pick any chip above to expand its definition.
              </p>
            )}
          </Section>

          <Section
            id="research"
            eyebrow="05 · Step 01"
            title="Research Lab and the ML framework"
            action={
              <Link href="/research" className="text-[11.5px]" style={{ color: "var(--series-1)" }}>
                Open Research Lab →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <Card title="Data Explorer">
                Search the live Norgate catalog (indices/watchlists, equities, futures, FX, economic
                series). Security snapshots show metadata, summary stats, adjusted-close chart, recent
                bars and dividends/splits; index views show point-in-time constituents as of a date plus
                additions/removals with effective dates. <b>+ Notebook cell</b> inserts ready
                data-loading code. Explorer dates are capped at Validation end until the one-time OOS
                test is recorded.
              </Card>
              <Card title="Notebook">
                Jupyter-style code and markdown cells with Run / Run all, persistent in-memory kernel
                variables and rendered stdout, errors, tables, charts and JSON. Available:{" "}
                <code className="tabular">pd</code>, <code className="tabular">np</code>,{" "}
                <code className="tabular">data.bars / index_members / index_details / search / instrument / indices</code>,{" "}
                <code className="tabular">plot()</code> and <code className="tabular">ml</code>. Saving
                with an active project links the notebook automatically. <b>ML template</b> creates a
                Train → Validation notebook whose separate OOS cell stays blocked until the one-time OOS
                test is recorded. Frozen project notebooks are read-only, and execution/save_model are
                locked.
              </Card>
            </div>
            <div className="mt-3 rounded border p-4" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}>
              <div className="panel-label mb-2.5">ML helpers and saved model artifacts</div>
              <div className="grid grid-cols-1 gap-3 text-[12px] leading-relaxed md:grid-cols-2" style={{ color: "var(--text-secondary)" }}>
                <div>
                  <code className="tabular">ml.build_panel(bars, feature_windows=..., label_horizon=...)</code>{" "}
                  builds leak-free features (momentum, volatility, MA gaps, volume trend) with labels
                  excluded when they spill past the training window.{" "}
                  <code className="tabular">ml.RidgeRegressor</code> and{" "}
                  <code className="tabular">ml.LogisticClassifier</code> plug into{" "}
                  <code className="tabular">ml.CrossSectionalModel</code> for fit / evaluate (IC, rank
                  IC, hit rate) / weights (long-only or long/short, optional dollar-neutral).
                </div>
                <div>
                  <code className="tabular">ml.save_model(...)</code> in notebooks writes a plain-JSON
                  artifact (no pickle): feature spec, scaler, coefficients, hyperparameters, metrics.{" "}
                  <code className="tabular">ml.load_model(...)</code> is read-only in Strategy Console,
                  OOS and live code (the strategy sandbox has no save_model). Read/delete via{" "}
                  <code className="tabular">/api/ml-models</code> or MCP. Three ML examples plus Beta
                  Core are seeded in the strategy library.
                </div>
              </div>
            </div>
            <div className="mt-3 text-[11.5px]" style={{ color: "var(--text-muted)" }}>
              Function signatures and notebook recipes:{" "}
              <Link href="/guides/examples" className="font-medium" style={{ color: "var(--series-1)" }}>
                Functions &amp; Examples →
              </Link>
            </div>
          </Section>

          <Section
            id="strategy"
            eyebrow="06 · Step 02"
            title="Strategy Console"
            action={
              <Link href="/strategies" className="text-[11.5px]" style={{ color: "var(--series-1)" }}>
                Open Strategy Console →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <ul
                className="flex list-disc flex-col gap-2 pl-5 text-[12px] leading-relaxed"
                style={{ color: "var(--text-secondary)" }}
              >
                <li>
                  Save/load/delete named strategies with an <b>Alpha fund</b> or <b>Beta fund</b> role;
                  saving links to the active project.
                </li>
                <li>
                  Choose the default <b>point-in-time index universe</b> (whole index plus automatic
                  index benchmark) or <b>fixed symbols</b> as an advanced/custom list.
                </li>
                <li>
                  Pick the project <b>Train</b> or <b>Validation</b> window (OOS disabled here), run the
                  ledger-backed accounting backtest as a background job with progress, then inspect the
                  result tabs.
                </li>
                <li>
                  Execution, cash, leverage, shorting, futures and delisting defaults come from Settings;
                  code can override for one run with{" "}
                  <code className="tabular">STRATEGY_SETTINGS</code> or uppercase constants, and declare{" "}
                  <code className="tabular">WARMUP_DAYS</code> / <code className="tabular">REBALANCE_FREQUENCY</code>.
                </li>
                <li>
                  The library ships seeded examples including ML strategies and Beta Core. Only the
                  latest run is kept — rerun a saved strategy to reproduce. Frozen projects or frozen
                  strategy artifacts lock the page read-only with controls disabled.
                </li>
              </ul>
              <div className="flex flex-col gap-3">
                <CodeBlock
                  label="The strategy contract"
                  code={`def on_rebalance(snapshot):
    # snapshot.as_of = signal day N
    # snapshot.bars[symbol] = history through N only
    symbols = sorted(snapshot.bars.keys())
    if not symbols:
        return {}            # 100% cash
    w = 1.0 / len(symbols)
    return {s: w for s in symbols}`}
                />
                <p className="text-[11.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                  Signal on day N executes at day N+1&apos;s close auction; first realized return is
                  N+1 → N+2. Positive weights are long, negative weights short; whole shares and integer
                  futures only. More detail in{" "}
                  <Link href="/guides/examples" className="font-medium" style={{ color: "var(--series-1)" }}>
                    Functions &amp; Examples
                  </Link>{" "}
                  and <code className="tabular">docs/WRITING_STRATEGIES.md</code>.
                </p>
              </div>
            </div>
          </Section>

          <Section
            id="portfolio"
            eyebrow="07 · Step 03"
            title="Portfolio & Layers"
            action={
              <Link href="/portfolio" className="text-[11.5px]" style={{ color: "var(--series-1)" }}>
                Open Portfolio &amp; Layers →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
              <Card title="Assemble the book">
                Add sleeves with <b>+ Add project strategies</b> or from the library. Each sleeve keeps
                its <b>alpha</b> (blue) or <b>beta</b> (orange) role, and a portfolio allows at most one
                beta sleeve.
              </Card>
              <Card title="Set allocations" tone="var(--series-2)">
                Use the 0–2x slider plus numeric input per sleeve. Total allocation is displayed and does
                not have to sum to 1. Save/load/delete portfolios; saving links to the active project.
              </Card>
              <Card title="Run Train, Validation and one-time OOS" tone="var(--status-warning)">
                While building, run the blended ledger portfolio on Train or Validation. After freeze,
                editing locks and this page can run the one-time fixed-layer OOS on the saved layered
                portfolio with a confirmation prompt — risk optimization is skipped for that route.
              </Card>
            </div>
            <p className="mt-3 text-[11.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
              The optimized walk-forward OOS route lives in Risk &amp; Optimization; whichever one-time
              route runs first locks the project forever.
            </p>
          </Section>

          <Section
            id="risk"
            eyebrow="08 · Step 04"
            title="Risk & Optimization"
            action={
              <Link href="/risk" className="text-[11.5px]" style={{ color: "var(--series-1)" }}>
                Open Risk &amp; Optimization →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <Card title="Walk-forward ex-ante target tracking error">
                Select a saved portfolio (the project-linked one is preferred), pick Train or
                Validation dates, set <b>Target tracking error (%) — ex-ante</b> and click{" "}
                <b>Optimize &amp; Run</b>. Sleeve return histories come from the ledger engine on the
                full trading-day calendar (signal T → T+1 close). Allocations are re-estimated at every
                allocation rebalance using only ex-post sleeve returns strictly before that decision
                date (no lookahead), then applied at T+1 close. Each decision limits expected ex-ante TE
                vs the common index benchmark. Results report full weight history (chart + table),
                per-sleeve diagnostics (IC, breadth, effective breadth, implied/realized IR, active
                risk) and realized ex-post TE, which can differ slightly.
              </Card>
              <Card title="Validation → one-time OOS Optimization" tone="var(--status-warning)">
                A Validation optimization records its run id, mode, target TE and allocation frequency
                on the project. After freezing, if that record exists, Risk &amp; Optimization offers{" "}
                <b>Run one-time OOS Optimization</b> using the walk-forward framework throughout the
                OOS window. It is one-time and locks the project forever with framework{" "}
                <code className="tabular">risk_optimization</code>. If no Validation optimization was
                recorded before freeze, optimized OOS is unavailable; fixed-layer OOS in Portfolio &amp;
                Layers still runs and skips optimization.
              </Card>
            </div>
          </Section>

          <Section
            id="results"
            eyebrow="09 · Output"
            title="Result tabs, ledger and exports"
            description="Every successful accounting run persists a run_id and replaces the previous latest run (no run-history archive; saved strategies and portfolios are the durable library). Exports are also available via the REST API and MCP."
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
              {RESULT_TABS.map((tab) => (
                <Card key={tab.title} title={tab.title}>
                  {tab.text}
                </Card>
              ))}
            </div>
            <div className="mt-4 rounded border p-4" style={{ borderColor: "var(--border)" }}>
              <div className="panel-label mb-2.5">Exports from the result toolbar</div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-5">
                {EXPORTS.map((exp) => (
                  <div
                    key={exp.label}
                    className="rounded border px-3 py-2.5"
                    style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
                    title={exp.hint}
                  >
                    <div className="text-[11.5px] font-medium" style={{ color: "var(--series-1)" }}>
                      {exp.label}
                    </div>
                    <div className="mt-1 text-[10.5px] leading-snug" style={{ color: "var(--text-muted)" }}>
                      {exp.hint}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </Section>

          <Section
            id="live"
            eyebrow="10 · Step 05"
            title="Live Paper — under construction"
            description="Live deployment is under construction. Preview, rebalance and confirm are blocked for any portfolio linked to a project that is not deployed (including frozen projects), with disabled controls and backend rejection."
            action={
              <Link href="/live" className="text-[11.5px]" style={{ color: "var(--series-1)" }}>
                Open Live Paper →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,0.85fr)]">
              <div className="flex flex-col gap-2.5">
                {[
                  [
                    "1",
                    "Connect and monitor",
                    "Account tiles (Net Liquidation, Cash, Buying Power, daily/unrealized/realized P&L, Excess Liquidity, cushion), positions, P&L drivers, open orders and realized ex-post performance vs a benchmark from recorded NAV history.",
                  ],
                  [
                    "2",
                    "Preview a rebalance",
                    "Select the project-linked portfolio and click Preview. Ex-ante risk shows forecast vol, tracking error, beta, VaR and CVaR. Rebalance Impact shows turnover, estimated cost, gross/net before → after, a weight-change waterfall and the exact trade list (MOC equities, MKT futures/FX).",
                  ],
                  [
                    "3",
                    "Submit with confirmation (blocked now)",
                    "For a portfolio linked to a non-deployed project the controls are disabled with not-allowed cursor/tooltips and the backend rejects the request. When live is re-enabled, type confirm trades to enable Submit Rebalance (Paper). No orders are placed today.",
                  ],
                  [
                    "4",
                    "Verify and reconcile",
                    "Outstanding Orders lists open orders (Cancel All Orders needs the confirmation phrase before the ~15:45 ET cutoff); Trade Blotter keeps an append-only audit trail with CSV export; Broker vs Blotter Reconciliation is read-only and checks positions, executions and commissions.",
                  ],
                ].map(([n, title, text]) => (
                  <div
                    key={n}
                    className="flex gap-3 rounded border p-3.5"
                    style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
                  >
                    <span
                      className="tabular mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold"
                      style={{ background: "var(--plane)", color: "var(--series-1)" }}
                    >
                      {n}
                    </span>
                    <div>
                      <div className="text-[12px] font-semibold">{title}</div>
                      <div className="mt-1 text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                        {text}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
              <div className="flex flex-col gap-3">
                <Card title="Pending Confirmations (from agent)">
                  Agent/MCP previews are staged here rather than executed. A human clicks{" "}
                  <b>Confirm &amp; Submit (Paper)</b> (recomputed fresh, race-safe) or Dismiss; staged
                  actions expire after 24h. No agent tool can place orders.
                </Card>
                <Card title="Paper-only by construction" tone="var(--status-good)">
                  The IBKR adapter only accepts paper ports (4002 Gateway, 7497 TWS, 4004 container
                  socket) and refuses live-money ports. Market-on-close orders must be submitted before
                  the exchange cutoff.
                </Card>
              </div>
            </div>
          </Section>

          <Section
            id="settings"
            eyebrow="11 · Defaults & setup"
            title="Settings and local services"
            description="One place for all engine defaults. Settings are stored in backend/data/settings.json; NDU status and Start NDU live in the top status bar."
            action={
              <Link href="/settings" className="text-[11.5px]" style={{ color: "var(--series-1)" }}>
                Open Settings →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
              <Card title="Portfolio defaults">
                Base currency, initial capital (AUM), rebalance frequency (daily/weekly/monthly), minimum
                cash floor (default 2% independent free-cash floor) and max gross leverage.
              </Card>
              <Card title="Execution & filters" tone="var(--series-2)">
                Max % of ADV per day, ADV window, auction spread, slippage, impact, per-share/min/futures
                commissions, minimum price and ADV filters, residual carry and expiry.
              </Card>
              <Card title="Cash, FX & financing" tone="var(--status-good)">
                Cash-parking spread, margin spread, FX spread, flat policy-rate fallback, MER, margin
                borrowing and revolver toggles, auto-repay, cash sweep, 102% short collateral ratio,
                borrow fee, policy-rate and FX symbol maps.
              </Card>
              <Card title="Futures & roll">
                Contract offset (0 = front, 1 = next deferred, ...) and roll days before expiry/first
                notice for continuous aliases such as &amp;ES.
              </Card>
              <Card title="Delisting handling" tone="var(--status-warning)">
                Grace sessions before liquidation and liquidation haircut in bps.
              </Card>
              <Card title="Per-run overrides" tone="var(--status-critical)">
                Strategy code can declare STRATEGY_SETTINGS (or uppercase constants) to override settings
                for one run without changing global defaults. Leverage above 1x warns unless both margin
                and revolver are enabled.
              </Card>
            </div>

            <div className="mt-4">
              <Disclosure title="Running locally: startup & health" hint="One-shot launcher, service ports and health checks">
                <div className="grid grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]">
                  <div className="flex flex-col gap-3">
                    <CodeBlock
                      label="Windows one-shot launcher"
                      code={`powershell -ExecutionPolicy Bypass -File scripts\\setup\\docker_up.ps1`}
                    />
                    <p className="text-[11.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                      Starts Docker Desktop if needed, ensures the host NDU supervisor on :38890, runs
                      docker compose up -d (no rebuild unless -Build), then polls and prints health.
                      Options: -Build, -TimeoutSec, -SkipNduSupervisor.
                    </p>
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {[
                      ["Web UI", "http://localhost:3000", "Every page shares the sidebar project context."],
                      ["API health", "GET :8000/api/health", "Backend on :8000/api; Swagger at /docs."],
                      ["NDU", "host :38889", "Norgate Data Updater on Windows; containers reach host.docker.internal."],
                      ["Paper gateway", "noVNC :6080", "IB Gateway paper API on :4002 (container :4004). Password = IBKR_VNC_PASSWORD."],
                    ].map(([label, value, hint]) => (
                      <Card key={label} title={label} tone="var(--text-muted)">
                        <div className="tabular text-[12px] font-medium" style={{ color: "var(--text-primary)" }}>
                          {value}
                        </div>
                        <div className="mt-1 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                          {hint}
                        </div>
                      </Card>
                    ))}
                  </div>
                </div>
                <p className="mt-3 text-[11.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                  Header checks: green <b style={{ color: "var(--status-good)" }}>NDU</b> and{" "}
                  <b style={{ color: "var(--status-good)" }}>IB GATEWAY</b> dots (with the paper account
                  id), Refresh and an Auto-refresh toggle (20s while the tab is visible). NDU status is{" "}
                  <code className="tabular">GET /api/data-status/ndu</code>; the paper account is{" "}
                  <code className="tabular">GET /api/live/account</code>. Market data is fetched per run
                  from Norgate into memory and discarded. App state lives in{" "}
                  <code className="tabular">/app/data</code> (Docker volume{" "}
                  <code className="tabular">backend_data</code>).
                </p>
              </Disclosure>
            </div>
          </Section>

          <Section
            id="agents"
            eyebrow="12 · Automation"
            title="MCP and AI agents"
            action={
              <Link href="/guides/api" className="text-[11.5px]" style={{ color: "var(--series-1)" }}>
                API &amp; Examples →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <Card title="Transports">
                <b>stdio</b> is the default and has zero network surface: local agents spawn{" "}
                <code className="tabular">python -m app.mcp</code> from backend/ (or{" "}
                <code className="tabular">docker compose exec -T backend python -m app.mcp</code>).{" "}
                <b>HTTP</b> is optional and token-gated at <code className="tabular">/mcp</code> when{" "}
                <code className="tabular">HEIMDALL_MCP_ENABLE=true</code> and a bearer token are set in
                backend/.env.
              </Card>
              <Card title="Accounting compute tools" tone="var(--series-2)">
                <code className="tabular">run_accounting_backtest</code> starts and persists the latest
                run; read it with{" "}
                <code className="tabular">get_latest_accounting_run</code>,{" "}
                <code className="tabular">get_accounting_holdings</code>,{" "}
                <code className="tabular">get_accounting_ledger</code>,{" "}
                <code className="tabular">get_accounting_events</code> and{" "}
                <code className="tabular">export_accounting_fact_sheet</code>. Read helpers cover
                strategies, portfolios, projects, ML models, settings, data coverage, universes and
                symbol search.
              </Card>
              <Card title="Gating & audit" tone="var(--status-warning)">
                Read/compute tools are always available. Write tools (strategies, project lifecycle,
                update_settings) are opt-in behind HEIMDALL_MCP_ENABLE_WRITE_TOOLS and every accepted
                mutation is appended to backend/data/mcp_audit.jsonl. Live tools are opt-in behind
                HEIMDALL_MCP_ENABLE_LIVE_TOOLS; preview_rebalance only stages a pending action for human
                confirmation. The /assistant page uses the same tools and is gated by
                NEXT_PUBLIC_AGENT_ENABLED.
              </Card>
              <Card title="Human-in-the-loop boundary" tone="var(--status-good)">
                No agent tool can place, modify or submit orders (cancel_all_orders is remove-only and
                audited). Agents share the same OOS lock, immutable dates and freeze/deploy rules as the
                UI. Details: <b>docs/AGENT_GUIDE.md</b> and <b>docs/MCP.md</b>.
              </Card>
            </div>
          </Section>

          <Section
            id="cheatsheet"
            eyebrow="13 · Quick reference"
            title="Cheat sheet"
            description="The ports, status indicators, confirmation phrases and storage paths you need most often."
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
              <Card title="URLs & ports">
                <div className="flex flex-col gap-1.5">
                  <div><span className="tabular text-[11.5px]" style={{ color: "var(--text-primary)" }}>localhost:3000</span> — Web UI</div>
                  <div><span className="tabular text-[11.5px]" style={{ color: "var(--text-primary)" }}>:8000/api</span> — backend (Swagger at <span className="tabular">/docs</span>)</div>
                  <div><span className="tabular text-[11.5px]" style={{ color: "var(--text-primary)" }}>host :38889</span> — NDU (supervisor :38890)</div>
                  <div><span className="tabular text-[11.5px]" style={{ color: "var(--text-primary)" }}>noVNC :6080</span> — IB Gateway paper API :4002 (container :4004, TWS :7497)</div>
                </div>
              </Card>
              <Card title="Status dots & health" tone="var(--status-good)">
                <div className="flex flex-col gap-1.5">
                  <div>Top bar shows <b style={{ color: "var(--status-good)" }}>NDU</b> and <b style={{ color: "var(--status-good)" }}>IB GATEWAY</b> dots, the paper account id, Refresh and Auto-refresh (20s while visible).</div>
                  <div>Start NDU appears when NDU is down. Health checks: <span className="tabular">GET /api/health</span>, <span className="tabular">/api/data-status/ndu</span>, <span className="tabular">/api/live/account</span>.</div>
                </div>
              </Card>
              <Card title="Confirmation phrases" tone="var(--status-warning)">
                <div className="flex flex-col gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="inline-flex items-center gap-1.5 rounded border px-2 py-1" style={{ borderColor: "var(--border)", background: "var(--plane)" }}>
                      <code className="tabular text-[11px]">confirm trades</code>
                      <CopyButton text="confirm trades" />
                    </span>
                    <span className="text-[11px]">Submit Rebalance (Paper)</span>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="inline-flex items-center gap-1.5 rounded border px-2 py-1" style={{ borderColor: "var(--border)", background: "var(--plane)" }}>
                      <code className="tabular text-[11px]">cancel orders</code>
                      <CopyButton text="cancel orders" />
                    </span>
                    <span className="text-[11px]">Cancel All Orders</span>
                  </div>
                  <div>Delete project: type the <b>exact project name</b> to confirm (any lifecycle status; linked artifacts are preserved).</div>
                </div>
              </Card>
              <Card title="State & data" tone="var(--series-2)">
                <div className="flex flex-col gap-1.5">
                  <div>App state lives in <span className="tabular">backend/data</span>, mounted as <span className="tabular">/app/data</span> in Docker (volume <span className="tabular">backend_data</span>).</div>
                  <div>Market data is fetched per run from Norgate into memory and discarded — no local market-data store.</div>
                  <div>Only the latest accounting run is kept; export before rerunning.</div>
                </div>
              </Card>
            </div>
            <div className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded border px-4 py-3" style={{ borderColor: "var(--border)", background: "var(--plane)" }}>
              <span className="text-[11.5px]" style={{ color: "var(--text-muted)" }}>
                Need signatures, recipes or request/response examples?
              </span>
              <div className="flex flex-wrap gap-3 text-[11.5px]">
                <Link href="/guides/examples" style={{ color: "var(--series-1)" }}>
                  Functions &amp; Examples →
                </Link>
                <Link href="/guides/api" style={{ color: "var(--series-1)" }}>
                  API &amp; Examples →
                </Link>
              </div>
            </div>
          </Section>

          <Section
            id="safety"
            eyebrow="14 · Guardrails"
            title="Governance & controls"
            description="Active safety controls and environment flags. Defaults are off or local-only unless noted."
          >
            <div className="rounded border p-4" style={{ borderColor: "var(--border)", background: "var(--plane)" }}>
              <div className="panel-label mb-3">Environment flags (backend/.env)</div>
              <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
                {[
                  ["HEIMDALL_MCP_ENABLE", "Optional token-gated HTTP MCP transport at /mcp; off by default, stdio stays local and tokenless."],
                  ["HEIMDALL_MCP_TOKEN", "Bearer token for the HTTP MCP transport; the HTTP app refuses to start without it."],
                  ["HEIMDALL_MCP_ENABLE_WRITE_TOOLS", "Opt-in strategy, project-lifecycle and update_settings tools; every accepted mutation is audited."],
                  ["HEIMDALL_MCP_ENABLE_LIVE_TOOLS", "Opt-in live reads plus preview_rebalance and list_pending_actions staging — never order placement."],
                  ["HEIMDALL_MAX_CONCURRENT_JOBS", "Cap on parallel background compute jobs (default 2); extra jobs wait for a free slot."],
                  ["HEIMDALL_AGENT_*", "Provider defaults for the /assistant chat (API key, base URL, model); Settings overrides them and NEXT_PUBLIC_AGENT_ENABLED gates the page."],
                ].map(([flag, text]) => (
                  <div key={flag} className="rounded border px-3 py-2.5" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}>
                    <code className="tabular text-[11px]" style={{ color: "var(--series-1)" }}>{flag}</code>
                    <div className="mt-1 text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                      {text}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
              {[
                [
                  "Paper port guard",
                  "The IBKR adapter accepts only paper ports (4002 Gateway, 7497 TWS, 4004 container) and refuses live-money ports. Under construction, preview/rebalance/confirm are blocked for any portfolio linked to a non-deployed project, so no IBKR orders are placed today.",
                ],
                [
                  "No agent order placement",
                  "No agent or MCP tool can place, modify or submit orders. preview_rebalance only stages a pending action; cancel_all_orders is remove-only and audited; human confirmations happen in the UI and are recomputed fresh.",
                ],
                [
                  "Audit, blotter & expiry",
                  "Accepted write mutations append to backend/data/mcp_audit.jsonl. Trade Blotter is append-only with CSV export, and staged pending actions expire after 24h and execute at most once on confirmation.",
                ],
                [
                  "No persistent vendor data",
                  "Prices, membership, FX and rates are fetched per run in memory and discarded. Only app-owned settings, strategies, notebooks, ledger/blotter and JSON model artifacts are stored.",
                ],
                [
                  "Research integrity",
                  "Locked contiguous dates, OOS hidden in every step until the one-time OOS test is recorded, one-time OOS via fixed-layer Portfolio OOS or walk-forward Risk Optimization (Validation record required), no reset/unfreeze, frozen linked artifacts cannot be edited (project workspace can still be deleted), live blocked for undeployed portfolios.",
                ],
                [
                  "Whole shares, limits & disclaimer",
                  "No fractional shares; auction fills include spread, slippage, impact, commissions and ADV caps. Strategy code has trimmed builtins, a wall-clock deadline between days and job limits, not a hard process sandbox. Backtests are simulated, not advice.",
                ],
              ].map(([title, text]) => (
                <Card key={title} title={title}>
                  {text}
                </Card>
              ))}
            </div>
          </Section>

          <Section
            id="faq"
            eyebrow="15 · Help"
            title="Searchable FAQ and troubleshooting"
            description="Filter by topic or search the questions and answers. More detail and edge cases are in docs/USER_GUIDE.md §14."
          >
            <div className="flex flex-col gap-3">
              <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
                <div className="flex flex-wrap gap-1.5">
                  {FAQ_CATEGORIES.map((cat) => {
                    const selected = faqCategory === cat;
                    const count =
                      cat === "All" ? FAQS.length : FAQS.filter((f) => f.category === cat).length;
                    return (
                      <button
                        key={cat}
                        type="button"
                        onClick={() => setFaqCategory(cat)}
                        aria-pressed={selected}
                        className="rounded border px-2.5 py-1 text-[11px] transition-colors"
                        style={{
                          borderColor: selected ? "var(--series-1)" : "var(--border)",
                          background: selected ? "var(--panel-raised)" : "transparent",
                          color: selected ? "var(--text-primary)" : "var(--text-secondary)",
                        }}
                      >
                        {cat}{" "}
                        <span className="tabular text-[10px]" style={{ color: "var(--text-muted)" }}>
                          {count}
                        </span>
                      </button>
                    );
                  })}
                </div>
                <div className="relative w-full md:max-w-xs">
                  <input
                    type="search"
                    className="input"
                    value={faqQuery}
                    onChange={(e) => setFaqQuery(e.target.value)}
                    placeholder="Search FAQ…"
                    aria-label="Search FAQ"
                  />
                </div>
              </div>

              <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                Showing {filteredFaqs.length} of {FAQS.length} entries
              </div>

              {filteredFaqs.length === 0 ? (
                <div
                  className="rounded border px-4 py-6 text-center text-[12px]"
                  style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
                >
                  No matching questions. Try a different search or category.
                </div>
              ) : (
                <div className="flex flex-col gap-2">
                  {filteredFaqs.map((f, i) => (
                    <FaqItem
                      key={f.id}
                      index={i}
                      faq={f}
                      open={openFaq === f.id}
                      onToggle={() => setOpenFaq(openFaq === f.id ? null : f.id)}
                    />
                  ))}
                </div>
              )}
            </div>
            <p className="mt-3 text-[11px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
              If the IB Gateway reports an outdated version, run{" "}
              <code className="tabular">docker compose pull ibgateway</code> then recreate{" "}
              <code className="tabular">ibgateway</code> and <code className="tabular">novnc</code>.
            </p>
          </Section>

          {/* Reference docs */}
          <section id="reference" className="panel p-5" style={{ scrollMarginTop: 12 }}>
            <div className="panel-label">16 · Reference library</div>
            <h2 className="mt-1 text-[17px] font-semibold tracking-tight">Repository documentation</h2>
            <p className="mt-1.5 max-w-2xl text-[12.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
              Detailed manuals, contracts and examples live in the repository docs.
            </p>
            <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2">
              {DOCS.map((d) => (
                <div
                  key={d.path}
                  className="rounded border px-4 py-3"
                  style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
                >
                  <code className="tabular text-[11.5px]" style={{ color: "var(--series-1)" }}>
                    {d.path}
                  </code>
                  <div className="mt-1 text-[11.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                    {d.blurb}
                  </div>
                </div>
              ))}
            </div>
            <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t pt-4" style={{ borderColor: "var(--border)" }}>
              <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                Simulation only — not investment advice.
              </span>
              <div className="flex flex-wrap gap-3 text-[11.5px]">
                <Link href="/guides/examples" style={{ color: "var(--series-1)" }}>
                  Functions &amp; Examples →
                </Link>
                <Link href="/guides/api" style={{ color: "var(--series-1)" }}>
                  API &amp; Examples →
                </Link>
              </div>
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
