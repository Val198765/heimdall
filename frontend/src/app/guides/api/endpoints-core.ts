/* Endpoint catalog: quickstart, projects, research lab, strategy & portfolio libraries. */

import { ep, j, type EndpointDoc } from "./types";
import {
  ACCOUNTING_SLEEVES,
  BETA_STRATEGY_EXAMPLE,
  BETA_STRATEGY_ID,
  MOMENTUM_CODE,
  NOTEBOOK_ID,
  PORTFOLIO_EXAMPLE,
  PORTFOLIO_ID,
  PROJECT_CREATE_BODY,
  PROJECT_EXAMPLE,
  PROJECT_ID,
  RUN_ID,
  SETTINGS_EXAMPLE,
  SPLITS,
  STRATEGY_EXAMPLE,
  STRATEGY_ID,
} from "./fixtures";

const SETTINGS_FIELDS_NOTE =
  "Response is the full EngineSettings object; the example shows the commonly used fields. Reg-T margin internals, tax-rate fields, `agent_api_key` and `agent_base_url`/`agent_model` are also returned.";

/* --------------------------------------------------------------------------------------------
 * Quickstart & settings
 * ------------------------------------------------------------------------------------------ */

export const QUICKSTART_ENDPOINTS: EndpointDoc[] = [
  ep({
    method: "GET",
    path: "/health",
    summary: "Liveness probe — confirms the FastAPI backend is answering.",
    description:
      "No authentication, no database access. Use it as the first smoke test or a startup poll while Docker brings the backend up.",
    response: j({ status: "ok" }),
    notes: [
      "Interactive OpenAPI docs live at `http://localhost:8000/docs` (Swagger UI) whenever the backend is running.",
      "The frontend reads the base URL from `NEXT_PUBLIC_API_URL` (defaults to `http://localhost:8000/api`).",
    ],
  }),
  ep({
    method: "GET",
    path: "/settings",
    summary: "Read the global engine defaults persisted in backend/data/settings.json.",
    description:
      "One Settings object drives execution costs, cash/leverage limits, currency conversion, delisting handling, tax-lot defaults and the in-app Assistant provider for every accounting and live run. Pages and API requests send only code, universe and dates.",
    response: j(SETTINGS_EXAMPLE),
    responseNote: SETTINGS_FIELDS_NOTE,
    notes: [
      "Default values shown are returned when settings.json has never been saved.",
      "`GET /settings/risk-free-rate-status` reports whether the historical short-rate series overrides the flat `risk_free_rate` fallback.",
    ],
  }),
  ep({
    method: "PUT",
    path: "/settings",
    summary: "Replace the persisted global engine defaults (full object, not a partial merge).",
    description:
      "PUT validates the complete EngineSettings schema and writes it atomically. Because omitted keys fall back to schema defaults, fetch current settings, edit the fields you want, and send the whole object back. For a one-run override, set `STRATEGY_SETTINGS` (or uppercase constants such as `MAX_GROSS_LEVERAGE`) inside strategy code instead.",
    requestBody: j(SETTINGS_EXAMPLE),
    response: j(SETTINGS_EXAMPLE),
    responseNote: SETTINGS_FIELDS_NOTE,
    notes: [
      "There is no partial PATCH: sending `{ \"max_gross_leverage\": 1.2 }` alone resets every other field to its default.",
      "Leverage above 1x requires borrowing to be enabled (`allow_margin` and `allow_revolver`) to preserve the default 2% free-cash floor.",
      "The MCP `update_settings` write tool (opt-in) exposes a curated subset of fields and is audited.",
    ],
  }),
  ep({
    method: "GET",
    path: "/settings/risk-free-rate-status",
    summary: "Whether the historical %3MTCM short-rate series is synced, and its date coverage.",
    description:
      "Drives the Settings indicator for whether Sharpe/Sortino and financing use the historical Norgate short rate or the flat `risk_free_rate` setting.",
    response: j({
      synced: true,
      start_date: "2024-07-25",
      end_date: "2026-12-15",
      latest_rate_pct: 3.63,
    }),
    notes: [
      "`synced: false` with `null` coverage fields means every Sharpe/Sortino calculation and financing charge uses the flat `risk_free_rate` fallback.",
    ],
  }),
];

/* --------------------------------------------------------------------------------------------
 * Projects & lifecycle
 * ------------------------------------------------------------------------------------------ */

const FROZEN_AT = "2026-12-19T15:10:02.114+00:00";
const OOS_AT = "2026-12-19T15:24:41.903+00:00";
const VALIDATION_OPT_AT = "2026-12-19T15:02:18.440+00:00";

const PROJECT_LINKED_EXAMPLE = {
  ...PROJECT_EXAMPLE,
  current_step: "portfolio",
  notebook_ids: [NOTEBOOK_ID],
  strategy_ids: [STRATEGY_ID, BETA_STRATEGY_ID],
  portfolio_ids: [PORTFOLIO_ID],
  validation_optimization_run_id: RUN_ID,
  validation_optimization_at: VALIDATION_OPT_AT,
  validation_optimization_name: "S&P TSX 60 (2026-03-05..2026-07-21)",
  validation_optimization_summary: {
    initial_capital: 10000000.0,
    final_nav: 10392410.0,
    total_return: 0.039241,
    annualized_return: 0.089,
    sharpe: 0.62,
    max_drawdown: -0.072,
    trading_days: 96,
  },
  validation_optimization_mode: "target_te",
  validation_optimization_target_tracking_error: 0.1,
  validation_optimization_allocation_rebalance_frequency: "monthly",
  updated_at: VALIDATION_OPT_AT,
};

const PROJECT_FROZEN_EXAMPLE = {
  ...PROJECT_LINKED_EXAMPLE,
  status: "frozen",
  frozen_at: FROZEN_AT,
  updated_at: FROZEN_AT,
};

const PROJECT_OOS_EXAMPLE = {
  ...PROJECT_FROZEN_EXAMPLE,
  oos_evaluated: true,
  oos_evaluated_at: OOS_AT,
  oos_evaluation_run_id: RUN_ID,
  oos_evaluation_kind: "portfolio",
  oos_evaluation_name: "S&P TSX 60 (2026-07-22..2026-12-15)",
  oos_evaluation_summary: {
    initial_capital: 10000000.0,
    final_nav: 10513240.0,
    total_return: 0.051324,
    annualized_return: 0.1021,
    annualized_vol: 0.1315,
    sharpe: 0.776,
    sortino: 1.014,
    calmar: 0.84,
    max_drawdown: -0.061,
    trading_days: 102,
    fills: 48,
    rejected: 1,
  },
  oos_framework: "fixed_layers",
  updated_at: OOS_AT,
};

export const PROJECTS_ENDPOINTS: EndpointDoc[] = [
  ep({
    method: "GET",
    path: "/projects",
    summary: "List every saved project workspace, newest metadata included.",
    description:
      "Returns an array of SavedProject objects with lifecycle status, locked Train/Validation/OOS splits, linked notebook/strategy/portfolio ids, one-time OOS evaluation and deployment metadata.",
    response: j([PROJECT_EXAMPLE]),
    responseNote: "Array of SavedProject (one item shown).",
  }),
  ep({
    method: "POST",
    path: "/projects",
    summary: "Create a project workspace with immutable Train/Validation/OOS splits.",
    description:
      "The project is the durable thread linking research notebooks, saved strategies, layered portfolios and risk runs. Creation auto-splits the sample 60/20/20 when `splits` is omitted (`start`/`end` default to 2025-06-02..2026-12-15), or accepts explicit contiguous splits. `start` always mirrors `splits.train.start` and `end` mirrors `splits.oos.end`.",
    requestBody: j(PROJECT_CREATE_BODY),
    response: j(PROJECT_EXAMPLE),
    params: [
      { name: "name", in: "body", type: "string", required: true, note: "Non-empty display name." },
      {
        name: "splits",
        in: "body",
        type: "{train, validation, oos}",
        note: "Each window is {start, end} as YYYY-MM-DD. Windows must be contiguous: validation.start is the day after train.end; oos.start is the day after validation.end. Locked permanently at creation (sending it on PUT returns 409).",
      },
      {
        name: "start / end",
        in: "body",
        type: "string (date)",
        note: "Sample span used for the automatic 60/20/20 split when `splits` is omitted. Ignored for split boundaries once `splits` is supplied.",
      },
      {
        name: "universe_index / benchmark_symbol",
        in: "body",
        type: "string",
        note: "Project index universe (e.g. \"S&P TSX 60\") and benchmark symbol (default \"SPY\").",
      },
      {
        name: "description / notes",
        in: "body",
        type: "string",
        note: "Editable brief fields while the project is building.",
      },
      {
        name: "current_step",
        in: "body",
        type: "research | strategy | portfolio | risk | live",
        note: "Workflow step marker; defaults to \"research\".",
      },
      {
        name: "notebook_ids / strategy_ids / portfolio_ids",
        in: "body",
        type: "string[]",
        note: "Artifacts linked to this project (deduplicated). Over REST you link them explicitly after saving each artifact; the web UI links the active project automatically.",
      },
    ],
    notes: [
      "`id`, `created_at`, `updated_at` are server-assigned; lifecycle fields (`status`, `frozen_at`, `deployed_at`, `oos_*`, `validation_optimization_*`) are managed by the freeze/deploy/run endpoints — omit them.",
      "422 if splits are non-contiguous, out of order, or the sample covers fewer than 3 calendar days when auto-splitting.",
      "There is no endpoint to change dates afterwards: any PUT containing `start`, `end` or `splits` returns 409.",
    ],
  }),
  ep({
    method: "GET",
    path: "/projects/{project_id}",
    summary: "Fetch one project by id, including its current lifecycle and OOS state.",
    response: j(PROJECT_EXAMPLE),
    notes: ["404 `{\"detail\": \"Project not found\"}` when the id does not exist."],
  }),
  ep({
    method: "PUT",
    path: "/projects/{project_id}",
    summary: "Partially update a building project's brief, step, links and notes.",
    description:
      "Only fields present in the body change. Use this endpoint over REST to link saved artifacts to the project (`notebook_ids`, `strategy_ids`, `portfolio_ids`) because the library save endpoints do not take a project id. Frozen and deployed projects are immutable.",
    requestBody: j({
      notebook_ids: [NOTEBOOK_ID],
      strategy_ids: [STRATEGY_ID, BETA_STRATEGY_ID],
      portfolio_ids: [PORTFOLIO_ID],
      current_step: "portfolio",
    }),
    response: j({
      ...PROJECT_LINKED_EXAMPLE,
      status: "building",
      oos_evaluated: false,
      oos_evaluated_at: null,
      oos_evaluation_run_id: null,
      oos_evaluation_kind: null,
      oos_evaluation_name: null,
      oos_evaluation_summary: {},
      oos_framework: null,
    }),
    notes: [
      "Sending any of `start`, `end` or `splits` returns 409 `\"Project dates are set at creation and cannot be changed afterwards.\"` — even when the values are unchanged.",
      "Frozen/deployed project: 409 `\"Project is frozen and immutable; it is deploy-only.\"` (or `deployed`).",
      "404 when the project id is unknown.",
    ],
  }),
  ep({
    method: "DELETE",
    path: "/projects/{project_id}",
    summary: "Permanently delete a project workspace — allowed at any lifecycle status (linked artifacts are preserved).",
    description:
      "Deletes the project workspace record for a building, frozen or deployed project. Notebooks, strategies and portfolios referenced by the project stay in their libraries; deleting the project removes the frozen-project lock those artifacts inherited.",
    response: j({ ok: true }),
    notes: [
      "404 when the id does not exist.",
      "Linked notebooks/strategies/portfolios are not deleted by this route.",
    ],
  }),
  ep({
    method: "POST",
    path: "/projects/{project_id}/freeze",
    summary: "Freeze a fully layered project — irreversible; locks artifacts and unlocks the one-time OOS choice.",
    description:
      "Freeze validates that the project is fully layered: at least one linked alpha strategy, exactly one linked beta strategy, and at least one linked portfolio containing both alpha and beta sleeves with non-zero total weight. On success it sets `status: \"frozen\"` and `frozen_at`.",
    response: j(PROJECT_FROZEN_EXAMPLE),
    notes: [
      "400 with an actionable message when the checklist fails, e.g. `\"Freeze requires exactly one linked beta fund/strategy (found 0). Mark one strategy as beta and the rest as alpha.\"`, `\"Freeze requires a saved layered portfolio linked to the project...\"`, or `\"Project is already frozen; it cannot be frozen again.\"`.",
      "404 when the project id is unknown.",
      "After freeze: project PUT and linked notebook/strategy/portfolio PUT+DELETE return 409; non-OOS accounting runs with `project_id` are rejected; the one-time OOS route choice opens, but research data stays capped at Validation end until the OOS test is recorded. Project workspace DELETE still works (linked artifacts preserved).",
      "There is no unfreeze endpoint. Deploy does not unfreeze a project either.",
    ],
  }),
  ep({
    method: "POST",
    path: "/projects/{project_id}/deploy",
    summary: "Mark a frozen, OOS-evaluated project deployed to IBKR paper (status: deployed).",
    description:
      "Requires `status == \"frozen\"`, `oos_evaluated == true` and a linked portfolio. Sets `status: \"deployed\"`, `deployed_at` and `deployment` (`mode: \"ibkr_paper\"`, first linked portfolio id, OOS run id). Deployed projects remain immutable.",
    response: j({
      ...PROJECT_OOS_EXAMPLE,
      status: "deployed",
      deployed_at: OOS_AT,
      deployment: {
        mode: "ibkr_paper",
        portfolio_id: PORTFOLIO_ID,
        deployed_at: OOS_AT,
        oos_evaluation_run_id: RUN_ID,
      },
    }),
    notes: [
      "400 before OOS: `\"Run the one-time OOS portfolio test after freezing before deploying.\"` or while building `\"Freeze the project and complete its one-time OOS test before deploying.\"`.",
      "Live deployment is under construction: Project Home does not offer deploy, and `/api/live/portfolios/{id}/risk`, `/preview`, `/rebalance` (plus `/api/agent/confirm`) reject any portfolio linked to a project whose status is not `deployed`. Only deployed projects are eligible for paper endpoints.",
      "Paper only: the IBKR adapter refuses live-money ports (only 4002 Gateway, 7497 TWS, 4004 container socket are accepted).",
    ],
  }),
];

/* --------------------------------------------------------------------------------------------
 * Research Lab
 * ------------------------------------------------------------------------------------------ */

const NOTEBOOK_CELLS = [
  {
    id: "cell_intro",
    cell_type: "markdown",
    source:
      "## TSX momentum research\nFit on Train, tune on Validation. OOS data stays hidden until the project's one-time OOS test is recorded.",
  },
  {
    id: "cell_load",
    cell_type: "code",
    source:
      'members = data.index_members("S&P TSX 60")\nprint("Loaded", len(members), "members")\nmembers.head()',
  },
];

const NOTEBOOK_STORED_EXAMPLE = {
  id: NOTEBOOK_ID,
  title: "TSX Momentum Research",
  cells: NOTEBOOK_CELLS,
  created_at: "2026-12-19T14:05:22.019+00:00",
  updated_at: "2026-12-19T14:05:22.019+00:00",
};

const EXECUTE_CODE = [
  'members = data.index_members("S&P TSX 60")',
  'symbols = list(members["symbol"])[:20]',
  'bars = {s: data.bars(s, start="2025-06-02", end="2026-03-04", adjusted=True) for s in symbols}',
  'print("Loaded", len(bars), "symbols; OOS hidden until one-time test")',
  "members.head()",
].join("\n");

export const RESEARCH_ENDPOINTS: EndpointDoc[] = [
  ep({
    method: "GET",
    path: "/research/search",
    summary: "Search the live Norgate catalog (securities + index/watchlist names).",
    description:
      "Case-insensitive search over equities, delisted names, futures, FX, economic series and watchlists; backed by a bounded in-process cache (no local market-data files).",
    requestQuery: "q=RY&limit=5",
    response: j({
      securities: [
        {
          symbol: "RY.ca",
          name: "Royal Bank of Canada",
          database: "CA Equities",
          asset_class: "equity",
          delisted: false,
        },
      ],
      indices: [{ name: "S&P TSX 60", kind: "index" }],
    }),
    params: [
      { name: "q", in: "query", type: "string", note: "Search text (ticker or name). Empty returns indices only with `securities: []`." },
      { name: "limit", in: "query", type: "integer", note: "Default 30; clamped to 1..100." },
    ],
    notes: [
      "An empty query returns `{\"securities\": [], \"indices\": [...]}`.",
      "503 with `detail` when NDU is unreachable or the vendor call fails.",
      "For a lightweight ticker-only typeahead, use `GET /symbols?q=`.",
    ],
  }),
  ep({
    method: "GET",
    path: "/research/indices",
    summary: "List available index/watchlist names from NDU.",
    response: j({
      indices: [
        "Dow Jones Industrial Average",
        "Nasdaq 100",
        "Russell 1000",
        "Russell 2000",
        "S&P 500",
        "S&P TSX 60",
        "S&P TSX Composite",
      ],
    }),
    notes: ["A trailing \" Current & Past\" suffix is stripped from raw Norgate watchlist names."],
  }),
  ep({
    method: "GET",
    path: "/research/indices/{index_name}",
    summary: "Point-in-time constituents and membership additions/removals for an index.",
    description:
      "Returns current watchlist constituents, as-of constituents computed from Norgate Current & Past membership flags, and (when start < end and include_changes=true) additions/removals with the first session each membership flip occurred. URL-encode names with spaces or `&`, e.g. `S%26P%20TSX%2060`.",
    requestQuery: "start=2025-06-02&end=2026-03-04&project_id=a1b2c3d4e5f6",
    response: j({
      name: "S&P TSX 60",
      as_of: "2025-06-02",
      members: [
        { symbol: "RY.ca", name: "Royal Bank of Canada" },
        { symbol: "TD.ca", name: "Toronto-Dominion Bank" },
      ],
      member_count: 60,
      current_members: [
        { symbol: "RY.ca", name: "Royal Bank of Canada" },
        { symbol: "TD.ca", name: "Toronto-Dominion Bank" },
      ],
      current_member_count: 60,
      changes: {
        start: "2025-06-02",
        end: "2026-03-04",
        added: [{ symbol: "CSU.ca", name: "Constellation Software Inc.", date: "2025-12-22" }],
        removed: [{ symbol: "BAM.A.ca", name: "Brookfield Asset Management", date: "2025-11-03" }],
        added_count: 1,
        removed_count: 1,
      },
      roster_count: 74,
    }),
    params: [
      { name: "index_name", in: "path", type: "string", required: true, note: "Index/watchlist name, URL-encoded." },
      { name: "as_of", in: "query", type: "string (date)", note: "Point-in-time snapshot date; defaults to end (or the project cap when set)." },
      { name: "start / end", in: "query", type: "string (date)", note: "Window for membership changes; changes are computed only when both are set and start < end." },
      { name: "include_changes", in: "query", type: "boolean", note: "Default true." },
      { name: "project_id", in: "query", type: "string", note: "Applies the project's research data cap (Validation end while building or frozen before OOS is recorded) and clamps as_of/start/end so future constituents are never exposed." },
    ],
    notes: [
      "403 with `detail` when `as_of`, `start` or `end` is beyond the project data limit: \"...OOS data is locked until the project's one-time OOS test is recorded.\"",
      "Under a project cap, `current_members` mirrors the as-of members rather than today's live watchlist.",
      "404 unknown index; 503 NDU/vendor error.",
    ],
  }),
  ep({
    method: "GET",
    path: "/research/symbols/{symbol}",
    summary: "Instrument metadata, summary stats, chart series, recent bars, dividends and splits.",
    description:
      "Fetches live Norgate price history for one symbol into memory for the explorer snapshot. Defaults to the last ~760 calendar days; recent bars are capped at 60 rows, dividends at the last 20 events.",
    requestQuery: "start=2025-06-02&end=2026-03-04&limit=320",
    response: j({
      symbol: "RY.ca",
      name: "Royal Bank of Canada",
      asset_class: "equity",
      currency: "CAD",
      exchange: "TSX",
      domicile: "CA",
      is_continuous: false,
      point_value: 1.0,
      tick_size: 0.01,
      initial_margin: 0.0,
      summary: {
        last_price: 171.42,
        last_adj_close: 171.42,
        last_date: "2026-03-04",
        currency: "CAD",
        change_1d: 0.0042,
        return_30d: 0.0214,
        return_252d: 0.1231,
        annualized_vol_60d: 0.1442,
        avg_volume_30d: 6812345.0,
        high_52w: 178.91,
        low_52w: 141.08,
        dividend_count: 4,
        last_dividend: 1.42,
        rows: 760,
        first_date: "2024-10-01",
        last_bar_date: "2026-03-04",
      },
      chart: {
        dates: ["2026-03-03", "2026-03-04"],
        close: [170.7, 171.42],
        adj_close: [170.7, 171.42],
        volume: [6120000.0, 6540000.0],
      },
      recent_bars: [
        {
          date: "2026-03-04",
          open: 171.0,
          high: 172.1,
          low: 170.3,
          close: 171.42,
          adj_close: 171.42,
          volume: 6540000.0,
          dividend: 0.0,
          split_factor: 1.0,
        },
      ],
      dividends: [{ date: "2026-01-29", amount: 1.42 }],
      splits: [],
    }),
    params: [
      { name: "symbol", in: "path", type: "string", required: true, note: "Norgate symbol, e.g. `RY.ca`, `AAPL`, `&ES`." },
      { name: "start / end", in: "query", type: "string (date)", note: "History window. With `project_id` and no `end`, the end is clamped to the project's data cap." },
      { name: "limit", in: "query", type: "integer", note: "Chart series points, default 320, clamped to 10..2000." },
      { name: "project_id", in: "query", type: "string", note: "Applies the project's research data cap." },
    ],
    notes: [
      "400 invalid date; 403 date beyond the project cap; 404 no price history in range; 503 NDU/vendor error.",
    ],
  }),
  ep({
    method: "POST",
    path: "/research/execute",
    summary: "Execute one notebook code cell in the persistent in-memory Python kernel.",
    description:
      "Runs code with restricted builtins and injected `pd`, `np`, `data` (live Norgate helpers), `plot()` and `ml` (research ML framework). The last expression becomes a rich result (`table`, `chart`, `json`, `text`, `value` or `none`). Passing the same `session_id` keeps Python variables alive between calls; omitting it runs in a fresh ephemeral environment. Sessions are an in-memory LRU cache bounded to 64 entries.",
    requestBody: j({
      code: EXECUTE_CODE,
      session_id: "sess_tsx_01",
      project_id: PROJECT_ID,
    }),
    response: j({
      ok: true,
      stdout: "Loaded 20 symbols; OOS hidden until one-time test\n",
      error: null,
      result_type: "table",
      table: {
        columns: ["symbol", "name"],
        rows: [
          ["RY.ca", "Royal Bank of Canada"],
          ["TD.ca", "Toronto-Dominion Bank"],
        ],
        row_count: 60,
      },
      truncated: false,
      result: null,
    }),
    params: [
      { name: "code", in: "body", type: "string", note: "Python source for one cell. Empty/whitespace returns `{ok: true, result_type: \"none\"}`. No imports; injected names only." },
      { name: "session_id", in: "body", type: "string", note: "Kernel session id. Same id preserves variables; omit for an ephemeral environment." },
      { name: "project_id", in: "body", type: "string", note: "Binds the cell to a project's research data cap and ML API policy." },
    ],
    notes: [
      "Errors (syntax errors, exceptions, OOS-cap `PermissionError`) return HTTP 200 with `{\"ok\": false, \"error\": \"Type: message\"}` — check `ok`.",
      "While the project is building, and while frozen before its one-time OOS test is recorded, `data.*` loads are capped at Validation end; requesting dates at/after `splits.oos.start` raises `PermissionError`. Same for unknown `project_id`.",
      "In a frozen/deployed project context the executor swaps to the read-only ML API: `ml.load_model`/`ml.list_models` work, `ml.save_model` does not.",
      "DataFrame/Series results serialize as `{result_type: \"table\", table: {columns, rows, row_count}, truncated, result: null}` capped at 200 rows. `plot(...)` returns `{result_type: \"chart\", chart: {__chart__: true, title, kind, series: [...]}, result: null}`. `stdout` is capped at 30,000 characters.",
      "Only `pd`, `np`, `ml`, `data` and `plot` are injected; safe builtins exclude file/process/network access (single-operator trust model, not a hard OS sandbox).",
    ],
  }),
  ep({
    method: "POST",
    path: "/research/notebooks/{notebook_id}/kernel/reset",
    summary: "Clear the in-memory Python kernel variables for a notebook session.",
    response: j({ ok: true }),
    notes: ["No request body. The next `/research/execute` call with this session id starts from fresh variables."],
  }),
  ep({
    method: "GET",
    path: "/research/notebooks",
    summary: "List saved notebook summaries (id, title, timestamps, cell count).",
    response: j([
      {
        id: NOTEBOOK_ID,
        title: "TSX Momentum Research",
        updated_at: "2026-12-19T14:05:22.019+00:00",
        created_at: "2026-12-19T14:05:22.019+00:00",
        cell_count: 2,
      },
    ]),
  }),
  ep({
    method: "POST",
    path: "/research/notebooks",
    summary: "Create a notebook (omit id) or update an existing notebook (include id).",
    description:
      "Persists our own notes/code in backend/data/notebooks.json. Cells are stored as given; the web UI uses `{id, cell_type: \"code\" | \"markdown\", source, outputs?}`.",
    requestBody: j({
      title: "TSX Momentum Research",
      cells: NOTEBOOK_CELLS,
    }),
    response: j(NOTEBOOK_STORED_EXAMPLE),
    params: [
      { name: "id", in: "body", type: "string", note: "Omit to create (server generates a 12-hex id); include an existing id to update it." },
      { name: "title", in: "body", type: "string", note: "Defaults to \"Untitled Notebook\"." },
      { name: "cells", in: "body", type: "object[]", note: "Cell dicts; stored verbatim." },
    ],
    notes: [
      "Creating/updating a notebook does not auto-link it to a project over REST — PATCH the project links with `PUT /projects/{id}` (`notebook_ids`). The web UI links the active project automatically.",
      "Updating a notebook that belongs to a frozen/deployed project returns 409 `\"Notebook belongs to a frozen project and cannot be modified.\"`.",
    ],
  }),
  ep({
    method: "GET",
    path: "/research/notebooks/{notebook_id}",
    summary: "Fetch one full notebook document, including cells and saved outputs.",
    response: j(NOTEBOOK_STORED_EXAMPLE),
    notes: ["404 `unknown notebook '<id>'` when missing."],
  }),
  ep({
    method: "DELETE",
    path: "/research/notebooks/{notebook_id}",
    summary: "Delete a saved notebook.",
    response: j({ ok: true }),
    notes: [
      "409 `\"Notebook belongs to a frozen project and cannot be deleted.\"` when linked to a frozen/deployed project.",
      "404 when missing.",
    ],
  }),
];

/* --------------------------------------------------------------------------------------------
 * Strategy & portfolio libraries
 * ------------------------------------------------------------------------------------------ */

const STRATEGY_CREATE_BODY = {
  name: STRATEGY_EXAMPLE.name,
  code: MOMENTUM_CODE,
  symbols: null,
  universe_index: "S&P TSX 60",
  layer_type: "alpha",
};

const PORTFOLIO_CREATE_BODY = {
  name: PORTFOLIO_EXAMPLE.name,
  benchmark_symbol: PORTFOLIO_EXAMPLE.benchmark_symbol,
  compare_benchmark_symbols: PORTFOLIO_EXAMPLE.compare_benchmark_symbols,
  sleeves: PORTFOLIO_EXAMPLE.sleeves,
};

export const LIBRARY_ENDPOINTS: EndpointDoc[] = [
  ep({
    method: "GET",
    path: "/strategy-library",
    summary: "List saved strategies (seeded examples plus your own), each tagged alpha or beta.",
    description:
      "The library ships seeded with example strategies (including ML examples and a Beta Core fund) as ordinary editable entries. Each entry is a SavedStrategy: `{id, name, code, symbols | universe_index, layer_type}`.",
    response: j([STRATEGY_EXAMPLE]),
    responseNote: "Array of SavedStrategy (one item shown).",
  }),
  ep({
    method: "POST",
    path: "/strategy-library",
    summary: "Save a new strategy / fund to the library.",
    description:
      "Exactly one of `symbols` (non-empty fixed list) or `universe_index` (Norgate index/watchlist name, point-in-time constituents) is required. `layer_type` marks the fund role: `alpha` (active sleeve) or `beta` (the single market/passive core fund a project may have).",
    requestBody: j(STRATEGY_CREATE_BODY),
    response: j(STRATEGY_EXAMPLE),
    params: [
      { name: "name", in: "body", type: "string", required: true, note: "Display name." },
      { name: "code", in: "body", type: "string", required: true, note: "Python defining `on_rebalance(snapshot)`. May declare WARMUP_DAYS, REBALANCE_FREQUENCY, PARAMS and STRATEGY_SETTINGS." },
      { name: "symbols", in: "body", type: "string[] | null", note: "Fixed symbol universe. Must be set iff `universe_index` is not." },
      { name: "universe_index", in: "body", type: "string | null", note: "Index/watchlist universe, e.g. \"S&P TSX 60\"." },
      { name: "layer_type", in: "body", type: "alpha | beta", note: "Defaults to \"alpha\"." },
    ],
    notes: [
      "422 when both or neither of `symbols` / `universe_index` are provided.",
      "`id` is server-assigned (ignored if sent).",
      "Saving over REST does not attach the strategy to a project — link it with `PUT /projects/{id}` (`strategy_ids`). The web UI links the active project automatically.",
    ],
  }),
  ep({
    method: "PUT",
    path: "/strategy-library/{strategy_id}",
    summary: "Replace an existing saved strategy (full PUT, not a merge).",
    requestBody: j({ ...STRATEGY_CREATE_BODY, name: "TSX Momentum (Alpha) v2" }),
    response: j({ ...STRATEGY_EXAMPLE, name: "TSX Momentum (Alpha) v2" }),
    notes: [
      "409 `\"Strategy belongs to a frozen project and cannot be modified.\"` when linked to a frozen/deployed project.",
      "404 when the id does not exist; 422 when the universe-source rule is violated.",
    ],
  }),
  ep({
    method: "DELETE",
    path: "/strategy-library/{strategy_id}",
    summary: "Remove a strategy from the library.",
    response: j({ ok: true }),
    notes: [
      "409 `\"Strategy belongs to a frozen project and cannot be deleted.\"` when linked to a frozen/deployed project.",
      "404 when the id does not exist.",
    ],
  }),
  ep({
    method: "GET",
    path: "/portfolio-library",
    summary: "List saved portfolios (sleeves, allocations, layer roles, benchmark).",
    description:
      "Each SavedPortfolio holds `{id, name, benchmark_symbol, compare_benchmark_symbols, sleeves[]}`. A sleeve carries `{name, code, symbols | universe_index, weight, enforce_membership_eligibility, layer_type}`; a portfolio allows at most one `beta` sleeve.",
    response: j([PORTFOLIO_EXAMPLE]),
    responseNote: "Array of SavedPortfolio (one item shown).",
  }),
  ep({
    method: "POST",
    path: "/portfolio-library",
    summary: "Save a new layered portfolio to the library.",
    description:
      "A saved portfolio is the reusable set of sleeves and capital weights used by Portfolio & Layers, Risk & Optimization, one-time OOS runs and Live Paper. Sleeve weights do not have to sum to 1, but a portfolio linked for freeze needs alpha + beta sleeves with non-zero total weight.",
    requestBody: j(PORTFOLIO_CREATE_BODY),
    response: j(PORTFOLIO_EXAMPLE),
    params: [
      { name: "name", in: "body", type: "string", required: true, note: "Display name." },
      { name: "benchmark_symbol", in: "body", type: "string", required: true, note: "Primary benchmark/comparison symbol." },
      { name: "compare_benchmark_symbols", in: "body", type: "string[]", note: "Optional extra comparison symbols." },
      { name: "sleeves", in: "body", type: "object[]", required: true, note: "Each sleeve: {name, code, symbols | universe_index, weight, enforce_membership_eligibility?, layer_type?}. Exactly one of symbols/universe_index per sleeve." },
      { name: "sleeves[].layer_type", in: "body", type: "alpha | beta", note: "Defaults to \"alpha\". At most one beta layer is allowed per portfolio (the market/passive core)." },
      { name: "sleeves[].enforce_membership_eligibility", in: "body", type: "boolean", note: "Optional, default false; only meaningful with `universe_index`." },
      { name: "sleeves[].weight", in: "body", type: "number", required: true, note: "Capital allocation dial (0–2x in the UI). Total allocation may differ from 1." },
    ],
    notes: [
      "422 with `\"A portfolio can have at most one beta layer (the market/passive core)...\"` when more than one sleeve is tagged beta.",
      "`id` is server-assigned. Saving over REST does not link the portfolio to a project — link it with `PUT /projects/{id}` (`portfolio_ids`).",
      "One-time OOS runs must send sleeves whose signature (name, code, weight, symbols/universe_index) matches this saved portfolio and it must contain alpha + beta sleeves.",
    ],
  }),
  ep({
    method: "PUT",
    path: "/portfolio-library/{portfolio_id}",
    summary: "Replace an existing saved portfolio (full PUT, not a merge).",
    requestBody: j({
      ...PORTFOLIO_CREATE_BODY,
      sleeves: [
        { ...PORTFOLIO_EXAMPLE.sleeves[0], weight: 0.65 },
        { ...PORTFOLIO_EXAMPLE.sleeves[1], weight: 0.35 },
      ],
    }),
    response: j({
      ...PORTFOLIO_EXAMPLE,
      sleeves: [
        { ...PORTFOLIO_EXAMPLE.sleeves[0], weight: 0.65 },
        { ...PORTFOLIO_EXAMPLE.sleeves[1], weight: 0.35 },
      ],
    }),
    notes: [
      "409 `\"Portfolio belongs to a frozen project and cannot be modified.\"` when linked to a frozen/deployed project.",
      "404 when the id does not exist; 422 when the beta-sleeve or universe-source rule is violated.",
    ],
  }),
  ep({
    method: "DELETE",
    path: "/portfolio-library/{portfolio_id}",
    summary: "Remove a saved portfolio from the library.",
    response: j({ ok: true }),
    notes: [
      "409 `\"Portfolio belongs to a frozen project and cannot be deleted.\"` when linked to a frozen/deployed project.",
      "404 when the id does not exist.",
    ],
  }),
];

/* Keep a few shared fixtures referenced for downstream files without duplicating literals. */
export const SHARED_FIXTURE_REFS = {
  ACCOUNTING_SLEEVES,
  BETA_STRATEGY_EXAMPLE,
  BETA_STRATEGY_ID,
  SPLITS,
  STRATEGY_ID,
};
