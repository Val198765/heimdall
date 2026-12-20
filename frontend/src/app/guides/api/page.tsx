"use client";

import Link from "next/link";
import { useMemo, useState, type ReactNode } from "react";

import {
  ACCOUNTING_RUN_TABS,
  E2E_STEPS,
  EXPORT_FORMATS,
  HERO_CONVENTIONS,
  HTTP_STATUS_CASES,
  MCP_GROUPS,
  MCP_RESOURCES,
  OOS_GATE_MATRIX,
  RESEARCH_RESULT_TYPES,
  SECTIONS,
  TOTAL_ENDPOINTS,
  TROUBLESHOOTING,
  WALK_FORWARD_DIAGNOSTIC_FIELDS,
  WALK_FORWARD_DIAGNOSTICS_JSON,
  type TroubleshootingCase,
} from "./content";
import {
  API_BASE_DISPLAY,
  buildCurl,
  buildFetch,
  type EndpointDoc,
  type EndpointSection,
  type EndpointTag,
  type HttpMethod,
  type SectionId,
  type Workflow,
} from "./types";

/* --------------------------------------------------------------------------------------------
 * Styling tokens & small helpers
 * ------------------------------------------------------------------------------------------ */

type MethodFilter = "ALL" | HttpMethod;

const METHOD_FILTERS: MethodFilter[] = ["ALL", "GET", "POST", "PUT", "DELETE"];

const METHOD_STYLE: Record<HttpMethod, { background: string; color: string; borderColor: string }> = {
  GET: {
    background: "rgba(57, 135, 229, 0.16)",
    color: "var(--series-1)",
    borderColor: "rgba(57, 135, 229, 0.45)",
  },
  POST: {
    background: "rgba(12, 163, 12, 0.15)",
    color: "var(--status-good)",
    borderColor: "rgba(12, 163, 12, 0.42)",
  },
  PUT: {
    background: "rgba(250, 178, 25, 0.14)",
    color: "var(--status-warning)",
    borderColor: "rgba(250, 178, 25, 0.42)",
  },
  DELETE: {
    background: "rgba(230, 103, 103, 0.14)",
    color: "var(--status-critical)",
    borderColor: "rgba(230, 103, 103, 0.45)",
  },
};

const TAG_STYLE: Record<EndpointTag, { label: string; color: string; background: string; borderColor: string }> = {
  "under-construction": {
    label: "Under construction · deployed projects only",
    color: "var(--status-warning)",
    background: "rgba(250, 178, 25, 0.12)",
    borderColor: "rgba(250, 178, 25, 0.4)",
  },
  blocked: {
    label: "Blocked unless deployed",
    color: "var(--status-warning)",
    background: "rgba(250, 178, 25, 0.12)",
    borderColor: "rgba(250, 178, 25, 0.4)",
  },
  destructive: {
    label: "Destructive / irreversible",
    color: "var(--status-critical)",
    background: "rgba(230, 103, 103, 0.12)",
    borderColor: "rgba(230, 103, 103, 0.4)",
  },
  persists: {
    label: "Replaces latest run",
    color: "var(--series-4)",
    background: "rgba(201, 133, 0, 0.14)",
    borderColor: "rgba(201, 133, 0, 0.4)",
  },
  job: {
    label: "Async job",
    color: "var(--series-6)",
    background: "rgba(144, 133, 233, 0.14)",
    borderColor: "rgba(144, 133, 233, 0.4)",
  },
};

function tagLabelFor(ep: EndpointDoc): string | null {
  if (!ep.tag) return null;
  if (ep.path.endsWith("/deploy")) return "Compatibility · live under construction";
  return TAG_STYLE[ep.tag].label;
}

function scrollToId(id: string) {
  if (typeof document === "undefined") return;
  const el = document.getElementById(id);
  if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
}

function InlineCode({ text }: { text: string }) {
  const parts = text.split("`");
  return (
    <>
      {parts.map((part, index) =>
        index % 2 === 1 ? (
          <code
            key={index}
            className="tabular rounded px-0.5 text-[10.5px]"
            style={{ background: "var(--plane)", color: "var(--text-primary)" }}
          >
            {part}
          </code>
        ) : (
          <span key={index}>{part}</span>
        ),
      )}
    </>
  );
}

/* --------------------------------------------------------------------------------------------
 * Shared UI primitives
 * ------------------------------------------------------------------------------------------ */

function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const area = document.createElement("textarea");
        area.value = text;
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        document.execCommand("copy");
        document.body.removeChild(area);
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1400);
    } catch {
      setCopied(false);
    }
  }

  return (
    <button
      type="button"
      onClick={handleCopy}
      aria-label={copied ? "Copied" : label}
      className="shrink-0 rounded border px-2 py-0.5 text-[10px] font-medium transition-colors"
      style={{
        borderColor: copied ? "rgba(12, 163, 12, 0.5)" : "var(--border)",
        background: "var(--panel)",
        color: copied ? "var(--status-good)" : "var(--text-secondary)",
      }}
    >
      {copied ? "Copied ✓" : label}
    </button>
  );
}

function CodeBlock({
  title,
  code,
  language,
  maxHeight = 320,
}: {
  title: string;
  code: string;
  language?: string;
  maxHeight?: number;
}) {
  return (
    <div
      className="overflow-hidden rounded border"
      style={{ borderColor: "var(--border)", background: "var(--plane)" }}
    >
      <div
        className="flex items-center justify-between gap-2 border-b px-2.5 py-1.5"
        style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
      >
        <div className="flex min-w-0 items-center gap-2">
          <span className="truncate text-[10.5px] font-medium" style={{ color: "var(--text-secondary)" }}>
            {title}
          </span>
          {language && (
            <span
              className="tabular rounded px-1.5 py-0.5 text-[9px] uppercase tracking-wide"
              style={{ background: "var(--panel)", color: "var(--text-muted)" }}
            >
              {language}
            </span>
          )}
        </div>
        <CopyButton text={code} />
      </div>
      <pre
        className="tabular overflow-auto px-3 py-2.5 text-[10.5px] leading-relaxed"
        style={{ color: "var(--text-secondary)", maxHeight }}
      >
        <code>{code}</code>
      </pre>
    </div>
  );
}

function CodeTabs({
  curl,
  ts,
  title = "Request example",
}: {
  curl: string;
  ts: string;
  title?: string;
}) {
  const [tab, setTab] = useState<"curl" | "ts">("curl");
  const active = tab === "curl" ? curl : ts;

  return (
    <div
      className="overflow-hidden rounded border"
      style={{ borderColor: "var(--border)", background: "var(--plane)" }}
    >
      <div
        className="flex flex-wrap items-center justify-between gap-2 border-b px-2.5 py-1.5"
        style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
      >
        <div className="flex flex-wrap items-center gap-1">
          <span className="panel-label mr-1">{title}</span>
          {(["curl", "ts"] as const).map((option) => (
            <button
              key={option}
              type="button"
              onClick={() => setTab(option)}
              className="rounded px-2 py-0.5 text-[10px] font-medium transition-colors"
              style={{
                background: tab === option ? "var(--series-1)" : "transparent",
                color: tab === option ? "var(--plane)" : "var(--text-muted)",
              }}
            >
              {option === "curl" ? "cURL" : "TypeScript fetch"}
            </button>
          ))}
        </div>
        <CopyButton text={active} />
      </div>
      <pre
        className="tabular overflow-auto px-3 py-2.5 text-[10.5px] leading-relaxed"
        style={{ color: "var(--text-secondary)", maxHeight: 360 }}
      >
        <code>{active}</code>
      </pre>
    </div>
  );
}

function FlowDiagram({ workflow }: { workflow: Workflow }) {
  const tone = workflow.tone ?? "var(--series-1)";
  return (
    <div
      className="rounded border p-3"
      style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
    >
      <div className="flex items-center gap-2">
        <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: tone }} />
        <div className="text-[11.5px] font-semibold" style={{ color: tone }}>
          {workflow.title}
        </div>
      </div>
      <div className="mt-2.5 grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
        {workflow.steps.map((step, index) => (
          <div
            key={step.title}
            className="rounded border p-2.5"
            style={{ borderColor: "var(--border)", background: "var(--panel)" }}
          >
            <div className="flex items-center gap-2">
              <span
                className="tabular flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[9.5px] font-semibold"
                style={{ background: "var(--panel-raised)", color: tone }}
              >
                {String(index + 1).padStart(2, "0")}
              </span>
              <span className="text-[11.5px] font-semibold">
                <InlineCode text={step.title} />
              </span>
            </div>
            <div
              className="mt-1 text-[10.5px] leading-relaxed"
              style={{ color: "var(--text-secondary)" }}
            >
              <InlineCode text={step.detail} />
            </div>
            {step.code && (
              <pre
                className="tabular mt-1.5 overflow-x-auto rounded px-2 py-1 text-[10px]"
                style={{ background: "var(--plane)", color: "var(--text-secondary)" }}
              >
                {step.code}
              </pre>
            )}
          </div>
        ))}
      </div>
      {workflow.footnote && (
        <p className="mt-2 text-[10.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
          <InlineCode text={workflow.footnote} />
        </p>
      )}
    </div>
  );
}

function SubPanel({
  title,
  hint,
  tone,
  children,
}: {
  title: string;
  hint?: ReactNode;
  tone?: string;
  children: ReactNode;
}) {
  return (
    <div
      className="rounded border p-3"
      style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
    >
      <div className="mb-1.5 flex flex-wrap items-baseline justify-between gap-2">
        <div className="text-[11.5px] font-semibold" style={{ color: tone ?? "var(--text-primary)" }}>
          {title}
        </div>
        {hint && (
          <div className="text-[10px] leading-snug" style={{ color: "var(--text-muted)" }}>
            {hint}
          </div>
        )}
      </div>
      <div className="text-[11px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
        {children}
      </div>
    </div>
  );
}

function TableWrap({ children, minWidth = 620 }: { children: ReactNode; minWidth?: number }) {
  return (
    <div
      className="overflow-x-auto rounded border"
      style={{ borderColor: "var(--border)", background: "var(--plane)" }}
    >
      <table className="w-full border-collapse text-left text-[10.75px]" style={{ minWidth }}>
        {children}
      </table>
    </div>
  );
}

function TH({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <th
      className={`border-b px-2.5 py-1.5 align-top text-[9.5px] font-semibold uppercase tracking-wide ${className}`}
      style={{
        borderColor: "var(--border)",
        background: "var(--panel-raised)",
        color: "var(--text-muted)",
      }}
    >
      {children}
    </th>
  );
}

function TD({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <td
      className={`border-b px-2.5 py-1.5 align-top leading-relaxed ${className}`}
      style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}
    >
      {children}
    </td>
  );
}

/* --------------------------------------------------------------------------------------------
 * Endpoint card
 * ------------------------------------------------------------------------------------------ */

function EndpointCard({
  ep,
  open,
  onToggle,
}: {
  ep: EndpointDoc;
  open: boolean;
  onToggle: (id: string) => void;
}) {
  const method = METHOD_STYLE[ep.method];
  const tag = ep.tag ? TAG_STYLE[ep.tag] : null;
  const tagLabel = tagLabelFor(ep);
  const isDownload =
    ep.response.startsWith("Binary") || ep.response.startsWith("Text response");
  const tagWordBoundary = /^\w/.test(tagLabel ?? "") ? ` ${tagLabel}` : tagLabel ?? "";

  return (
    <div
      id={ep.id}
      className="rounded border"
      style={{
        borderColor: open ? "var(--border-strong)" : "var(--border)",
        background: "var(--panel-raised)",
        scrollMarginTop: 12,
      }}
    >
      <div className="flex items-start gap-2 px-3 py-2.5">
        <button
          type="button"
          onClick={() => onToggle(ep.id)}
          aria-expanded={open}
          className="flex min-w-0 flex-1 items-start gap-3 text-left"
        >
          <span
            className="tabular mt-0.5 inline-flex w-[52px] shrink-0 items-center justify-center rounded border px-1.5 py-0.5 text-[10px] font-semibold tracking-wide"
            style={{ background: method.background, color: method.color, borderColor: method.borderColor }}
          >
            {ep.method}
          </span>
          <span className="min-w-0 flex-1">
            <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <code
                className="tabular break-all text-[12px] font-semibold"
                style={{ color: "var(--text-primary)" }}
              >
                {ep.path}
              </code>
              {tag && (
                <span
                  className="rounded border px-1.5 py-0.5 text-[9.5px] font-medium"
                  style={{ background: tag.background, color: tag.color, borderColor: tag.borderColor }}
                >
                  {tagLabel}
                </span>
              )}
            </span>
            <span
              className="mt-1 block text-[11px] leading-snug"
              style={{ color: "var(--text-secondary)" }}
            >
              <InlineCode text={ep.summary} />
            </span>
          </span>
          <span
            className="mt-0.5 shrink-0 text-[11px]"
            style={{ color: open ? "var(--series-1)" : "var(--text-muted)" }}
            aria-hidden="true"
          >
            {open ? "▾" : "▸"}
          </span>
        </button>
        <a
          href={`#${ep.id}`}
          onClick={() => scrollToId(ep.id)}
          title={`Link to ${ep.method} ${ep.path}`}
          aria-label={`Link to ${ep.method}${tagWordBoundary} ${ep.path}`}
          className="mt-0.5 shrink-0 rounded px-1 text-[11px] no-underline"
          style={{ color: "var(--text-muted)" }}
        >
          #
        </a>
      </div>

      {open && (
        <div
          className="flex flex-col gap-2.5 border-t px-3 py-3"
          style={{ borderColor: "var(--border)", background: "var(--panel)" }}
        >
          {ep.description && (
            <p className="text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
              <InlineCode text={ep.description} />
            </p>
          )}

          {ep.params && ep.params.length > 0 && (
            <div>
              <div className="panel-label mb-1">Parameters &amp; fields</div>
              <TableWrap minWidth={600}>
                <thead>
                  <tr>
                    <TH>Name</TH>
                    <TH className="w-[62px]">In</TH>
                    <TH>Type</TH>
                    <TH>Notes</TH>
                  </tr>
                </thead>
                <tbody>
                  {ep.params.map((param) => (
                    <tr key={`${param.name}-${param.in ?? "body"}`}>
                      <TD>
                        <code className="tabular text-[10.5px]" style={{ color: "var(--text-primary)" }}>
                          {param.name}
                        </code>
                        {param.required && (
                          <span
                            className="ml-1.5 text-[9.5px] font-semibold"
                            style={{ color: "var(--status-warning)" }}
                          >
                            required
                          </span>
                        )}
                      </TD>
                      <TD>
                        <span className="tabular text-[10px]" style={{ color: "var(--text-muted)" }}>
                          {param.in ?? "body"}
                        </span>
                      </TD>
                      <TD>
                        <code className="tabular text-[10px]" style={{ color: "var(--series-1)" }}>
                          {param.type}
                        </code>
                      </TD>
                      <TD>
                        <InlineCode text={param.note} />
                      </TD>
                    </tr>
                  ))}
                </tbody>
              </TableWrap>
            </div>
          )}

          <div
            className={
              ep.requestBody
                ? "grid grid-cols-1 gap-2.5 lg:grid-cols-2"
                : "grid grid-cols-1 gap-2.5"
            }
          >
            {ep.requestBody && (
              <CodeBlock title="Request body" language="json" code={ep.requestBody} maxHeight={340} />
            )}
            <CodeBlock
              title={isDownload ? "Response (binary download)" : "Response JSON"}
              language={isDownload ? "binary" : "json"}
              code={ep.response}
              maxHeight={380}
            />
          </div>

          {ep.responseNote && (
            <p className="text-[10.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
              <InlineCode text={ep.responseNote} />
            </p>
          )}

          <CodeTabs curl={buildCurl(ep)} ts={buildFetch(ep)} />

          {ep.notes && ep.notes.length > 0 && (
            <div
              className="rounded border px-3 py-2"
              style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
            >
              <div className="panel-label mb-1">Behavior &amp; rules</div>
              <ul
                className="flex list-disc flex-col gap-1 pl-4 text-[11px] leading-relaxed"
                style={{ color: "var(--text-secondary)" }}
              >
                {ep.notes.map((note) => (
                  <li key={note}>
                    <InlineCode text={note} />
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/* --------------------------------------------------------------------------------------------
 * Section extras (how-it-works panels, tables, MCP catalog)
 * ------------------------------------------------------------------------------------------ */

const WALK_FORWARD_STEPS: Workflow = {
  title: "How walk-forward target tracking error works",
  tone: "var(--series-1)",
  steps: [
    {
      title: "Sleeve simulations",
      detail:
        "Each sleeve's strategy code runs standalone through the ledger engine on the full trading-day calendar (signal day T → T+1 close execution), producing ex-post sleeve return streams and a blend preview for execution setup.",
    },
    {
      title: "Decision calendar",
      detail:
        "Allocation decisions occur at every `allocation_rebalance_frequency` date (default monthly) across the sorted union trading-day calendar. The first decision seeds from the saved sleeve weights clipped to bounds and the gross cap.",
    },
    {
      title: "No-lookahead estimation",
      detail:
        "At each decision date T the optimizer uses only ex-post sleeve returns strictly before T (expanding window). Fewer than 5 observations keeps the prior weights (`reason: fallback_previous_weights`; first decision `initial_weights`).",
    },
    {
      title: "Objective & constraints",
      detail:
        "In `target_te` mode, daily Ledoit-Wolf shrinkage covariance of sleeves plus the common index total-return benchmark is annualized and solved to maximize expected return subject to expected ex-ante TE ≤ `target_tracking_error` within per-sleeve bounds and gross cap. Without a usable common benchmark/covariance it falls back to a total-volatility budget (`te_basis: portfolio_volatility`). `risk_aversion` instead maximizes mu·w − risk_aversion·w'Σw.",
    },
    {
      title: "Apply at T+1 close",
      detail:
        "The solved target weights for decision day T are applied on signal day T and execute at the next trading day's close; the blended book is simulated once through the ledger engine.",
    },
    {
      title: "Diagnostics & TE report",
      detail:
        "The result carries `diagnostics.optimization` (mirrored in `diagnostics.portfolio`): full `weight_history`, target / ex-ante latest-avg-max / realized ex-post TE vs benchmark, weight summaries, and per-sleeve metrics. Expected vs realized TE can differ slightly.",
    },
  ],
  footnote:
    "Validation optimize (building) records its run id, mode, target TE and allocation frequency on the project; the frozen one-time OOS optimize route requires those values to be matched exactly. Fixed-layer portfolio OOS skips optimization entirely.",
};

const DIAGNOSTIC_CARDS: { title: string; tone: string; text: string }[] = [
  {
    title: "diagnostics.warmup",
    tone: "var(--series-1)",
    text: "`requested_start`, `effective_start`, `data_coverage_start`, `warmup_days`, `start_adjusted`; portfolio/optimize runs also include per-sleeve resolutions in `sleeves`.",
  },
  {
    title: "diagnostics.execution_capacity",
    tone: "var(--series-2)",
    text: "Average/max gross exposure and average cash as % NAV, `orders_capped`, `residual_orders_expired`, `below_min_adv_rejections`, and `capacity_limited` (true when a trading strategy was materially under-invested by liquidity/capacity constraints).",
  },
  {
    title: "diagnostics.optimization",
    tone: "var(--series-3)",
    text: "Walk-forward TE diagnostics (see panel above): `weight_history[]`, ex-ante/realized TE, initial/average/final weights, `sleeve_metrics`, `te_basis`, `benchmark_symbol`, `optimize_mode`, `execution_timing`.",
  },
  {
    title: "diagnostics.portfolio",
    tone: "var(--series-4)",
    text: "Effective sleeve allocations and per-sleeve rebalance/trading day counts; for optimization runs also mirrors `diagnostics.optimization`.",
  },
  {
    title: "diagnostics.strategy_runner",
    tone: "var(--series-5)",
    text: "`elapsed_seconds`, `total_rebalance_days`, `empty_weight_days`, `effective_lookback_days` for the strategy code evaluation.",
  },
  {
    title: "diagnostics.research_window / OOS flags",
    tone: "var(--status-warning)",
    text: "`research_window: {project_id, split_stage}` when project-scoped. Successful OOS runs add `oos_evaluated: true`, `oos_evaluated_at`, `oos_evaluation_run_id` and `oos_framework` (`fixed_layers` or `risk_optimization`).",
  },
  {
    title: "diagnostics.benchmark & fx/rates",
    tone: "var(--series-6)",
    text: "`benchmark` metadata (symbol/name/kind) or `benchmark_error`; `policy_rate_symbols_used/missing`, `fx_symbols_used`, `futures_rolls`, `strategy_settings_overrides` and `run_save_error` when relevant.",
  },
];

function gateTone(value: string): string {
  if (value.startsWith("Allowed")) return "var(--status-good)";
  if (value.startsWith("One-time")) return "var(--series-1)";
  if (value.includes("building")) return "var(--text-secondary)";
  return "var(--status-critical)";
}

function MpcPanel() {
  const stdioConfig = JSON.stringify(
    {
      mcpServers: {
        heimdall: {
          command: "backend/.venv/Scripts/python.exe",
          args: ["-m", "app.mcp"],
          env: { PYTHONPATH: "backend" },
        },
      },
    },
    null,
    2,
  );
  const dockerConfig = JSON.stringify(
    {
      mcpServers: {
        heimdall: {
          command: "docker",
          args: ["compose", "exec", "-T", "backend", "python", "-m", "app.mcp"],
        },
      },
    },
    null,
    2,
  );

  return (
    <div className="mt-3 flex flex-col gap-3">
      <FlowDiagram
        workflow={{
          title: "Two-step human-in-the-loop live path (staging ≠ execution)",
          tone: "var(--status-warning)",
          steps: [
            {
              title: "Agent stages",
              detail:
                "MCP `preview_rebalance(portfolio_id, ...)` computes the exact trade list and writes a pending action (`origin: mcp`, 24h TTL, `idempotency_key` dedupe). It returns the pending action id — no orders are placed. Blocked for non-deployed linked projects.",
            },
            {
              title: "Human reviews",
              detail:
                "Pending Confirmations in `/live` and `/assistant` reads `GET /api/agent/pending` (newest first, `expired` flag) or `list_pending_actions`. The action can be dismissed via `POST /api/agent/pending/{id}/cancel`.",
            },
            {
              title: "Human confirms (race-safe)",
              detail:
                "`POST /api/agent/confirm {pending_action_id}` atomically claims the action, recomputes target weights and the trade list fresh against the current paper account, submits MOC/MKT orders and records the blotter entry. Confirmed actions cannot re-execute; failed submissions release back to pending.",
            },
            {
              title: "Verify & reconcile",
              detail:
                "Inspect working orders (`GET /live/orders`), local blotter + CSV export, broker-vs-blotter reconciliation (`GET /live/reconciliation`) and account/ex-post performance. `cancel_all_orders` is remove-only and audited.",
            },
          ],
          footnote:
            "There is deliberately no submit_rebalance MCP tool. Live deployment is under construction: portfolio risk/preview/rebalance and agent confirm reject portfolios linked to projects that are not deployed. Paper-only ports (4002, 7497, 4004).",
        }}
      />

      <div className="grid grid-cols-1 gap-2.5 lg:grid-cols-2">
        <SubPanel title="stdio transport — default, zero network" tone="var(--status-good)" hint="Local agent spawns the server">
          <p>
            <InlineCode text="From backend/: `python -m app.mcp` (Windows `.venv/Scripts/python`, macOS/Linux `.venv/bin/python`). In Docker: `docker compose exec -T backend python -m app.mcp` (the backend container need not serve HTTP; the agent spawns the server on demand)." />
          </p>
          <div className="mt-2">
            <CodeBlock title="MCP client config (native)" language="json" code={stdioConfig} maxHeight={200} />
          </div>
          <div className="mt-2">
            <CodeBlock title="MCP client config (Docker)" language="json" code={dockerConfig} maxHeight={160} />
          </div>
        </SubPanel>

        <SubPanel title="HTTP transport — optional, token-gated" tone="var(--series-1)" hint="Mounted at /mcp (outside /api)">
          <p>
            <InlineCode text="Only mounted when `HEIMDALL_MCP_ENABLE=true` and `HEIMDALL_MCP_TOKEN` is set in `backend/.env`. With an empty token the HTTP transport refuses to start; stdio remains available. Clients send `Authorization: Bearer <token>` to `http://localhost:8000/mcp`." />
          </p>
          <div className="mt-2">
            <CodeBlock
              title="backend/.env"
              language="bash"
              maxHeight={140}
              code={`HEIMDALL_MCP_ENABLE=true
HEIMDALL_MCP_TOKEN=<random bearer token>

# Gate optional tool groups (both default false):
HEIMDALL_MCP_ENABLE_WRITE_TOOLS=false
HEIMDALL_MCP_ENABLE_LIVE_TOOLS=false
HEIMDALL_MAX_CONCURRENT_JOBS=2`}
            />
          </div>
          <p className="mt-2">
            <InlineCode text="The token lives in backend/.env only — never expose it through a `NEXT_PUBLIC_*` variable. stdio is the recommended posture; HTTP is a network surface." />
          </p>
        </SubPanel>
      </div>

      <SubPanel
        title="Active MCP tool catalog"
        tone="var(--series-2)"
        hint="Thin adapters over the same handlers as REST — same OOS lock, dates and freeze rules"
      >
        <p>
          <InlineCode text='Heavy accounting compute runs as `run_accounting_backtest` (synchronous, persists the latest run) with holdings/ledger/events/export read tools on the latest run. The active compute surface is the authoritative accounting tools below. Errors return `{"error": ...}` (or `{"ok": false, "error", "error_code"}` for accounting runs) instead of raising.' />
        </p>
        <div className="mt-2.5 flex flex-col gap-2">
          {MCP_GROUPS.map((group) => (
            <div
              key={group.id}
              className="rounded border p-2.5"
              style={{ borderColor: "var(--border)", background: "var(--panel)" }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-[11.5px] font-semibold" style={{ color: group.tone }}>
                  {group.title}
                </div>
                <span
                  className="tabular rounded border px-1.5 py-0.5 text-[9.5px]"
                  style={{ borderColor: "var(--border)", background: "var(--panel-raised)", color: group.tone }}
                >
                  {group.gate}
                </span>
              </div>
              <p className="mt-1 text-[10.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                <InlineCode text={group.summary} />
              </p>
              <TableWrap minWidth={600}>
                <thead>
                  <tr>
                    <TH className="w-[38%]">Tool</TH>
                    <TH>Purpose &amp; rules</TH>
                  </tr>
                </thead>
                <tbody>
                  {group.tools.map((tool) => (
                    <tr key={tool.name}>
                      <TD>
                        <code className="tabular text-[10px]" style={{ color: "var(--text-primary)" }}>
                          {tool.name}
                        </code>
                      </TD>
                      <TD>
                        <InlineCode text={tool.note} />
                      </TD>
                    </tr>
                  ))}
                </tbody>
              </TableWrap>
            </div>
          ))}
        </div>
        <div className="mt-2.5 grid grid-cols-1 gap-2 md:grid-cols-2">
          <div className="rounded border p-2.5" style={{ borderColor: "var(--border)", background: "var(--panel)" }}>
            <div className="panel-label mb-1">Resources &amp; prompt</div>
            <ul className="flex flex-col gap-1 text-[10.5px]" style={{ color: "var(--text-secondary)" }}>
              {MCP_RESOURCES.map((resource) => (
                <li key={resource.uri}>
                  <code className="tabular" style={{ color: "var(--series-1)" }}>
                    {resource.uri}
                  </code>{" "}
                  — <InlineCode text={resource.note} />
                </li>
              ))}
              <li>
                <code className="tabular" style={{ color: "var(--series-1)" }}>
                  summarize-strategy(code)
                </code>{" "}
                prompt — explain a strategy&apos;s signal, weighting and risks before running it.
              </li>
            </ul>
          </div>
          <div className="rounded border p-2.5" style={{ borderColor: "var(--border)", background: "var(--panel)" }}>
            <div className="panel-label mb-1">Safety &amp; audit</div>
            <ul className="flex list-disc flex-col gap-1 pl-4 text-[10.5px]" style={{ color: "var(--text-secondary)" }}>
              <li>No MCP tool places, modifies, or submits orders. `cancel_all_orders` is remove-only and audited; `preview_rebalance` only stages a pending action.</li>
              <li>Write tools are opt-in (`HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true`); every accepted mutation appends to `backend/data/mcp_audit.jsonl`.</li>
              <li>Live tools are opt-in (`HEIMDALL_MCP_ENABLE_LIVE_TOOLS=true`); live reads and staging/removal only.</li>
              <li>Agents share the same immutable dates, one-time OOS lock, freeze/deploy rules, and 15-minute job ceiling as the UI.</li>
              <li>Single-operator localhost trust model; strategy/notebook code is bounded but not a hard OS sandbox. Simulated results only.</li>
            </ul>
          </div>
        </div>
      </SubPanel>
    </div>
  );
}

function SectionExtras({ sectionId }: { sectionId: SectionId }) {
  if (sectionId === "quickstart") {
    return (
      <div className="mt-3 flex flex-col gap-3">
        <SubPanel
          title="HTTP status codes & error shape"
          tone="var(--status-warning)"
          hint="CRUD routes raise HTTP errors with detail; compute routes return 200 + ok:false"
        >
          <TableWrap minWidth={720}>
            <thead>
              <tr>
                <TH className="w-[120px]">Status</TH>
                <TH className="w-[38%]">When it happens</TH>
                <TH>Response shape</TH>
              </tr>
            </thead>
            <tbody>
              {HTTP_STATUS_CASES.map((row) => (
                <tr key={row.status}>
                  <TD>
                    <code className="tabular text-[10.5px] font-semibold" style={{ color: row.tone }}>
                      {row.status}
                    </code>
                  </TD>
                  <TD>
                    <InlineCode text={row.when} />
                  </TD>
                  <TD>
                    <code className="tabular text-[10px]" style={{ color: "var(--text-secondary)" }}>
                      {row.shape}
                    </code>
                  </TD>
                </tr>
              ))}
            </tbody>
          </TableWrap>
          <p className="mt-2 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
            Compute routes (accounting backtests, portfolio runs, optimizer, research cell execution, live
            broker actions) answer HTTP 200 with an {"{"}ok, error{"}"} envelope so UIs can render messages
            inline. Malformed request bodies always fail FastAPI validation with 422 before handlers run.
          </p>
        </SubPanel>
      </div>
    );
  }

  if (sectionId === "projects") {
    return (
      <div className="mt-3 flex flex-col gap-3">
        <SubPanel
          title="OOS gate matrix — what project_id + split_stage allows"
          tone="var(--status-warning)"
          hint="Single-strategy OOS (/accounting/backtest/* with split_stage=oos) is always rejected"
        >
          <TableWrap minWidth={980}>
            <thead>
              <tr>
                <TH className="w-[150px]">Project status</TH>
                <TH>train</TH>
                <TH>validation</TH>
                <TH>Custom dates, end ≤ validation.end</TH>
                <TH>Custom or staged dates touching OOS</TH>
                <TH>Portfolio OOS (fixed layers)</TH>
                <TH>Optimize OOS (walk-forward)</TH>
              </tr>
            </thead>
            <tbody>
              {OOS_GATE_MATRIX.map((row) => (
                <tr key={row.status}>
                  <TD>
                    <code className="tabular text-[10.5px] font-semibold" style={{ color: "var(--text-primary)" }}>
                      {row.status}
                    </code>
                  </TD>
                  {[
                    row.train,
                    row.validation,
                    row.customBeforeOos,
                    row.customIntoTouchingOos,
                    row.portfolioOos,
                    row.optimizeOos,
                  ].map((cell, index) => (
                    <TD key={`${row.status}-${index}`}>
                      <span style={{ color: gateTone(cell) }}>{cell}</span>
                    </TD>
                  ))}
                </tr>
              ))}
            </tbody>
          </TableWrap>
          <ul className="mt-2 flex list-disc flex-col gap-1 pl-4 text-[10.5px]" style={{ color: "var(--text-secondary)" }}>
            <li>
              When <code className="tabular">split_stage</code> is supplied, request dates must exactly match
              that project split window; mismatches return ok:false with the expected window.
            </li>
            <li>
              Freeze checklist: at least one linked alpha strategy, exactly one linked beta strategy, and a
              linked layered portfolio with alpha + beta sleeves and non-zero total weight.
            </li>
            <li>
              Frozen/deployed projects lock brief edits, dates, links and linked artifacts forever (409);
              the project itself can only be deleted while building.
            </li>
            <li>
              Research data visibility stays capped at Validation end even after freeze — it opens for
              read-only inspection only once the one-time OOS test is recorded (oos_evaluated = true).
            </li>
          </ul>
        </SubPanel>
      </div>
    );
  }

  if (sectionId === "research") {
    return (
      <div className="mt-3 flex flex-col gap-3">
        <SubPanel
          title="How notebook execution & the project data cap work"
          tone="var(--series-1)"
          hint="Restricted in-process kernel; live Norgate data fetched per call, never cached to disk"
        >
          <ul className="flex list-disc flex-col gap-1.5 pl-4 text-[11px]" style={{ color: "var(--text-secondary)" }}>
            <li>
              <b>Injected names:</b> <code className="tabular">pd</code>, <code className="tabular">np</code>,{" "}
              <code className="tabular">ml</code>, <code className="tabular">data</code> and{" "}
              <code className="tabular">plot()</code>. Imports are blocked; safe builtins exclude file, process
              and network access. Cells run sequentially under one executor lock.
            </li>
            <li>
              <b>Persistent kernel:</b> pass the same <code className="tabular">session_id</code> across cells to
              keep variables (LRU bounded to 64 sessions, in-memory only). Omit it for an ephemeral run. Reset
              with <code className="tabular">POST /research/notebooks/{"{id}"}/kernel/reset</code>.
            </li>
            <li>
              <b>Rich results:</b> the last expression becomes a table, chart, JSON, text/value or none.{" "}
              <code className="tabular">stdout</code> is capped at 30,000 chars. Errors return HTTP 200 with{" "}
              <code className="tabular">{"{ok: false, error: \"Type: message\"}"}</code>.
            </li>
            <li>
              <b>Project cap (OOS discipline):</b> when a project is building, or frozen before its one-time OOS
              test is recorded, every <code className="tabular">data.*</code> access through{" "}
              <code className="tabular">project_id</code> is capped at Validation end. Requests at/after OOS
              start raise <code className="tabular">PermissionError</code>. Explorer routes with{" "}
              <code className="tabular">project_id</code> return 403 and clamp <code className="tabular">as_of</code>{" "}
              so future/current constituents are never leaked.
            </li>
            <li>
              <b>Frozen context:</b> executing in a frozen/deployed project context swaps in the read-only ML
              API (<code className="tabular">ml.load_model</code> / <code className="tabular">ml.list_models</code>);{" "}
              <code className="tabular">ml.save_model</code> is unavailable. Linked notebooks cannot be edited or
              deleted over REST (409).
            </li>
          </ul>
          <div className="mt-2.5">
            <div className="panel-label mb-1">Result types (research/execute)</div>
            <TableWrap minWidth={640}>
              <thead>
                <tr>
                  <TH className="w-[110px]">result_type</TH>
                  <TH>Payload shape</TH>
                </tr>
              </thead>
              <tbody>
                {RESEARCH_RESULT_TYPES.map((row) => (
                  <tr key={row.type}>
                    <TD>
                      <code className="tabular text-[10.5px]" style={{ color: "var(--series-1)" }}>
                        {row.type}
                      </code>
                    </TD>
                    <TD>
                      <code className="tabular text-[10px]">{row.shape}</code>
                    </TD>
                  </tr>
                ))}
              </tbody>
            </TableWrap>
          </div>
        </SubPanel>
      </div>
    );
  }

  if (sectionId === "libraries") {
    return (
      <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-2">
        <SubPanel title="Linking artifacts over REST" tone="var(--series-2)">
          Saving a strategy, notebook or portfolio through these library endpoints does not attach it to a
          project. Over REST, link the server-assigned ids explicitly with{" "}
          <code className="tabular">PUT /projects/{"{project_id}"}</code>:
          <ul className="mt-1.5 flex list-disc flex-col gap-1 pl-4">
            <li>
              <code className="tabular">notebook_ids</code> — Research Lab notebooks.
            </li>
            <li>
              <code className="tabular">strategy_ids</code> — must include ≥1 alpha and exactly 1 beta at freeze.
            </li>
            <li>
              <code className="tabular">portfolio_ids</code> — must include a layered portfolio with alpha + beta
              sleeves and non-zero total weight at freeze.
            </li>
          </ul>
          <p className="mt-1.5 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
            The web UI links the active project automatically when you save. Once the project is frozen or
            deployed, linked artifacts reject PUT/DELETE with 409 forever.
          </p>
        </SubPanel>
        <SubPanel title="Active library surface only" tone="var(--status-warning)">
          <p>
            <code className="tabular">/api/strategy-library</code> and{" "}
            <code className="tabular">/api/portfolio-library</code> are the active library endpoints. There is no
            separate strategy-run endpoint: strategies are executed through the accounting engine (
            <code className="tabular">/api/accounting/backtest/*</code>,{" "}
            <code className="tabular">/api/accounting/portfolio/*</code>,{" "}
            <code className="tabular">/api/accounting/optimize/*</code>), and multi-sleeve blends/optimizations
            are ledger simulations rather than weight-only previews.
          </p>
          <p className="mt-1.5">
            Strategy code may declare <code className="tabular">WARMUP_DAYS</code>,{" "}
            <code className="tabular">REBALANCE_FREQUENCY</code>, <code className="tabular">PARAMS</code> and{" "}
            <code className="tabular">STRATEGY_SETTINGS</code> (or uppercase constants) to override Settings for
            one run without persisting changes. Signal day N executes at day N+1 close; the first realized
            return is N+1 → N+2.
          </p>
        </SubPanel>
      </div>
    );
  }

  if (sectionId === "accounting") {
    return (
      <div className="mt-3 flex flex-col gap-3">
        <div className="rounded border p-3" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}>
          <FlowDiagram workflow={WALK_FORWARD_STEPS} />
          <details className="mt-2.5 rounded border" style={{ borderColor: "var(--border)" }}>
            <summary
              className="cursor-pointer px-3 py-2 text-[11px] font-medium"
              style={{ color: "var(--text-secondary)" }}
            >
              Complete diagnostics.optimization example (weight_history, sleeve_metrics, TE fields)
            </summary>
            <div className="border-t p-3" style={{ borderColor: "var(--border)" }}>
              <CodeBlock
                title="diagnostics.optimization"
                language="json"
                code={WALK_FORWARD_DIAGNOSTICS_JSON}
                maxHeight={380}
              />
              <div className="mt-2.5">
                <TableWrap minWidth={720}>
                  <thead>
                    <tr>
                      <TH className="w-[260px]">Field</TH>
                      <TH>Meaning</TH>
                    </tr>
                  </thead>
                  <tbody>
                    {WALK_FORWARD_DIAGNOSTIC_FIELDS.map((row) => (
                      <tr key={row.field}>
                        <TD>
                          <code className="tabular text-[10px]" style={{ color: "var(--text-primary)" }}>
                            {row.field}
                          </code>
                        </TD>
                        <TD>
                          <InlineCode text={row.meaning} />
                        </TD>
                      </tr>
                    ))}
                  </tbody>
                </TableWrap>
              </div>
            </div>
          </details>
        </div>

        <SubPanel
          title="Response diagnostics beyond weight_history"
          tone="var(--series-2)"
          hint="All diagnostics live under result.diagnostics; summary mirrors them"
        >
          <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
            {DIAGNOSTIC_CARDS.map((card) => (
              <div
                key={card.title}
                className="rounded border p-2.5"
                style={{ borderColor: "var(--border)", background: "var(--panel)" }}
              >
                <div className="text-[10.5px] font-semibold" style={{ color: card.tone }}>
                  <code className="tabular">{card.title}</code>
                </div>
                <div className="mt-1 text-[10.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                  <InlineCode text={card.text} />
                </div>
              </div>
            ))}
          </div>
        </SubPanel>

        <div className="grid grid-cols-1 gap-3 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
          <SubPanel
            title="Result tabs → endpoints"
            tone="var(--series-3)"
            hint="Only the latest run is retained; each successful run replaces previous artifacts"
          >
            <TableWrap minWidth={560}>
              <thead>
                <tr>
                  <TH className="w-[110px]">Tab</TH>
                  <TH>Data source &amp; contents</TH>
                </tr>
              </thead>
              <tbody>
                {ACCOUNTING_RUN_TABS.map((row) => (
                  <tr key={row.tab}>
                    <TD>
                      <span className="text-[10.5px] font-semibold" style={{ color: "var(--text-primary)" }}>
                        {row.tab}
                      </span>
                    </TD>
                    <TD>
                      <code className="tabular block text-[10px]" style={{ color: "var(--series-1)" }}>
                        {row.source}
                      </code>
                      <span className="mt-1 block">
                        <InlineCode text={row.detail} />
                      </span>
                    </TD>
                  </tr>
                ))}
              </tbody>
            </TableWrap>
          </SubPanel>

          <SubPanel
            title="Export download formats"
            tone="var(--series-4)"
            hint="GET /accounting/runs/{run_id}/export?format=&template="
          >
            <TableWrap minWidth={520}>
              <thead>
                <tr>
                  <TH>Format</TH>
                  <TH>Template</TH>
                  <TH>Filename &amp; contents</TH>
                </tr>
              </thead>
              <tbody>
                {EXPORT_FORMATS.map((row) => (
                  <tr key={`${row.format}-${row.template}`}>
                    <TD>
                      <code className="tabular text-[10.5px]" style={{ color: "var(--series-1)" }}>
                        {row.format}
                      </code>
                    </TD>
                    <TD>
                      <code className="tabular text-[10px]" style={{ color: "var(--text-secondary)" }}>
                        {row.template}
                      </code>
                    </TD>
                    <TD>
                      <code className="tabular block text-[10px]" style={{ color: "var(--text-primary)" }}>
                        {row.filename}
                      </code>
                      <span className="mt-0.5 block text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                        <InlineCode text={row.contents} />
                      </span>
                    </TD>
                  </tr>
                ))}
              </tbody>
            </TableWrap>
            <p className="mt-2 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
              JSON error responses use 404 for unknown runs, 422 for invalid format/template query values, and
              400/500 when the export cannot be built. PDF templates only apply when format=pdf.
            </p>
          </SubPanel>
        </div>
      </div>
    );
  }

  if (sectionId === "live") {
    return (
      <div className="mt-3 flex flex-col gap-3">
        <div
          className="rounded border p-3"
          style={{
            borderColor: "rgba(250, 178, 25, 0.4)",
            borderLeftWidth: 3,
            borderLeftColor: "var(--status-warning)",
            background: "var(--panel-raised)",
          }}
        >
          <div className="flex flex-wrap items-center gap-2">
            <span
              className="rounded border px-1.5 py-0.5 text-[9.5px] font-semibold uppercase tracking-wide"
              style={{
                borderColor: "rgba(250, 178, 25, 0.4)",
                background: "rgba(250, 178, 25, 0.12)",
                color: "var(--status-warning)",
              }}
            >
              Under construction
            </span>
            <span className="text-[11.5px] font-semibold">Paper-only · deployed projects only</span>
          </div>
          <ul className="mt-2 flex list-disc flex-col gap-1.5 pl-4 text-[11px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
            <li>
              <b>Blocked:</b> <code className="tabular">GET /live/portfolios/{"{id}"}/risk</code>,{" "}
              <code className="tabular">GET /live/portfolios/{"{id}"}/preview</code>,{" "}
              <code className="tabular">POST /live/portfolios/{"{id}"}/rebalance</code> and{" "}
              <code className="tabular">POST /agent/confirm</code> reject any portfolio linked to a project whose
              status is not <code className="tabular">deployed</code> (building or frozen), returning
              ok:false with the message <i>Live deployment is under construction and this portfolio is linked to
              project ... only deployed projects can use Live Paper. No orders were submitted.</i>
            </li>
            <li>
              <b>Deploy is compatibility-gated:</b> <code className="tabular">POST /projects/{"{id}"}/deploy</code>{" "}
              exists for a frozen + OOS-evaluated project but live deployment is under construction — Project Home
              does not offer deploy and the live portfolio actions above are the guarded compatibility surface.
              Treat them as blocked unless the project was explicitly marked deployed.
            </li>
            <li>
              <b>Paper only by construction:</b> the IBKR adapter accepts only paper ports (4002 Gateway, 7497
              TWS, 4004 container socket) and refuses live-money ports with PaperGuardError. MOC orders must be
              submitted before the exchange cutoff (~15:45–15:50 ET on NYSE).
            </li>
            <li>
              <b>Available paper reads:</b> account snapshot, outstanding orders, P&amp;L drivers, ex-post
              performance from recorded NAV history, read-only broker-vs-blotter reconciliation, local blotter +
              CSV export. <code className="tabular">POST /live/orders/cancel-all</code> is remove-only and affects
              every open order on the account (including other clients).
            </li>
            <li>
              <b>Human confirmation:</b> agents via MCP can only stage a preview as a pending action (24h TTL);
              only a human click on <code className="tabular">POST /api/agent/confirm</code> executes it,
              recomputed fresh and race-safe. No MCP tool can submit an order.
            </li>
          </ul>
        </div>
      </div>
    );
  }

  if (sectionId === "ml-models") {
    return (
      <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-2">
        <SubPanel title="Plain-JSON artifacts, no pickle, no REST write" tone="var(--series-2)">
          Artifacts are created only in Research Lab notebooks via{" "}
          <code className="tabular">ml.save_model(name, model, description=..., metrics=..., overwrite=False)</code>{" "}
          and stored in <code className="tabular">backend/data/ml_models.json</code>. Each record stores a
          feature spec, scaler statistics, coefficients, hyperparameters and optional validation metrics — never
          executable code. Strategy Console, OOS and live code load them read-only via{" "}
          <code className="tabular">ml.load_model(name_or_id)</code> (the strategy sandbox has no save_model).
        </SubPanel>
        <SubPanel title="Frozen projects &amp; deletion" tone="var(--status-warning)">
          Executing notebook code in a frozen/deployed project context uses the read-only ML API, so no model can
          be saved or overwritten from that context. REST mutations are limited to{" "}
          <code className="tabular">DELETE /ml-models/{"{identifier}"}</code> (by id or exact name); there is no
          REST create/update route. MCP exposes read-only <code className="tabular">list_ml_models</code> /{" "}
          <code className="tabular">get_ml_model</code> tools. Seeded strategy examples include ML strategies that
          load artifacts by name.
        </SubPanel>
      </div>
    );
  }

  if (sectionId === "market-data") {
    return (
      <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-2">
        <SubPanel title="Live Norgate data, no local cache" tone="var(--series-1)">
          Prices, membership, FX and rates are fetched per run from Norgate into memory and discarded. Only
          app-owned metadata (settings, libraries, notebooks, models, runs, ledger/blotter, audit logs) is stored.
          There are no cache-sync endpoints; <code className="tabular">GET /data-coverage</code> is a static empty
          compatibility shape (<code className="tabular">source: &quot;norgate_live&quot;</code>).
        </SubPanel>
        <SubPanel title="NDU offline behavior" tone="var(--status-warning)">
          <code className="tabular">GET /symbols</code> returns{" "}
          <code className="tabular">{"{symbols: []}"}</code> on vendor errors (and for empty/unsafe queries).{" "}
          <code className="tabular">GET /universes</code> falls back to a static known-universe list. Research
          routes return 503 with detail. Accounting routes return ok:false. Check{" "}
          <code className="tabular">GET /data-status/ndu</code>, then{" "}
          <code className="tabular">POST /data-status/ndu/start</code>; in Docker the Windows-host supervisor on
          :38890 must be running (docker_up.ps1 starts it).
        </SubPanel>
      </div>
    );
  }

  if (sectionId === "agent-mcp") {
    return <MpcPanel />;
  }

  return null;
}

/* --------------------------------------------------------------------------------------------
 * Troubleshooting & end-to-end panels
 * ------------------------------------------------------------------------------------------ */

function TroubleshootingPanel({
  items,
  openId,
  onToggle,
}: {
  items: TroubleshootingCase[];
  openId: string | null;
  onToggle: (id: string) => void;
}) {
  return (
    <div className="mt-3 flex flex-col gap-2">
      {items.map((item) => {
        const open = openId === item.id;
        return (
          <div
            key={item.id}
            id={item.id}
            className="rounded border"
            style={{ borderColor: open ? "var(--border-strong)" : "var(--border)", background: "var(--panel-raised)", scrollMarginTop: 12 }}
          >
            <button
              type="button"
              onClick={() => onToggle(item.id)}
              aria-expanded={open}
              className="flex w-full items-start justify-between gap-3 px-3 py-2.5 text-left"
            >
              <span className="flex min-w-0 items-start gap-2.5">
                <span
                  className="tabular mt-0.5 shrink-0 rounded border px-1.5 py-0.5 text-[9.5px] font-semibold"
                  style={{ borderColor: "var(--border)", background: "var(--panel)", color: item.tone }}
                >
                  {item.code}
                </span>
                <span className="text-[11.5px] font-medium leading-snug">{item.symptom}</span>
              </span>
              <span className="shrink-0 text-[11px]" style={{ color: open ? "var(--series-1)" : "var(--text-muted)" }} aria-hidden="true">
                {open ? "▾" : "▸"}
              </span>
            </button>
            {open && (
              <div
                className="flex flex-col gap-2 border-t px-3 py-2.5 text-[11px] leading-relaxed"
                style={{ borderColor: "var(--border)", background: "var(--panel)", color: "var(--text-secondary)" }}
              >
                <div>
                  <span className="panel-label mr-1.5">Cause</span>
                  <InlineCode text={item.cause} />
                </div>
                <div>
                  <div className="panel-label mb-1">How to resolve</div>
                  <ul className="flex list-disc flex-col gap-1 pl-4">
                    {item.fix.map((step) => (
                      <li key={step}>
                        <InlineCode text={step} />
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

function E2EPanel() {
  return (
    <div className="mt-3 flex flex-col gap-3">
      <div
        className="rounded border px-3 py-2.5 text-[11px] leading-relaxed"
        style={{ borderColor: "var(--border)", background: "var(--panel-raised)", color: "var(--text-secondary)" }}
      >
        <b style={{ color: "var(--series-1)" }}>Runbook conventions:</b> cURL snippets assume bash (single-quoted
        JSON bodies and <code className="tabular">python</code> for id extraction); TypeScript snippets reuse the{" "}
        <code className="tabular">api()</code> and <code className="tabular">pollJob()</code> helpers defined in
        step 01. Every step shows the expected response shape; full request/response bodies for each call live on
        the endpoint cards above. Values such as <code className="tabular">PROJECT_ID</code> and{" "}
        <code className="tabular">OOS_RUN_ID</code> come from earlier steps.
      </div>
      {E2E_STEPS.map((step) => (
        <div
          key={step.id}
          id={step.id}
          className="rounded border p-3"
          style={{ borderColor: "var(--border)", background: "var(--panel-raised)", scrollMarginTop: 12 }}
        >
          <div className="flex items-start gap-3">
            <span
              className="tabular mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold"
              style={{ background: "var(--panel)", color: "var(--series-1)", border: "1px solid var(--border)" }}
            >
              {step.number}
            </span>
            <div className="min-w-0 flex-1">
              <h3 className="text-[12.5px] font-semibold leading-snug" style={{ color: "var(--text-primary)" }}>
                {step.title}
              </h3>
              <p className="mt-1 text-[11px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                <InlineCode text={step.goal} />
              </p>
              <ul className="mt-2 flex list-disc flex-col gap-1 pl-4 text-[10.75px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                {step.details.map((detail) => (
                  <li key={detail}>
                    <InlineCode text={detail} />
                  </li>
                ))}
              </ul>
              <div className="mt-2.5">
                <CodeTabs title="Step example" curl={step.snippet.curl} ts={step.snippet.ts} />
              </div>
              <div
                className="mt-2 rounded border px-2.5 py-2 text-[10.75px] leading-relaxed"
                style={{ borderColor: "var(--border)", background: "var(--panel)", color: "var(--text-secondary)" }}
              >
                <b style={{ color: "var(--status-good)" }}>Expected → </b>
                <InlineCode text={step.expect} />
              </div>
              {step.caution && (
                <div
                  className="mt-1.5 rounded border px-2.5 py-2 text-[10.75px] leading-relaxed"
                  style={{
                    borderColor: "rgba(250, 178, 25, 0.35)",
                    background: "rgba(250, 178, 25, 0.06)",
                    color: "var(--text-secondary)",
                  }}
                >
                  <b style={{ color: "var(--status-warning)" }}>Caution → </b>
                  <InlineCode text={step.caution} />
                </div>
              )}
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

/* --------------------------------------------------------------------------------------------
 * Page
 * ------------------------------------------------------------------------------------------ */

export default function ApiGuidePage() {
  const [activeToc, setActiveToc] = useState<string>("quickstart");
  const [query, setQuery] = useState("");
  const [methodFilter, setMethodFilter] = useState<MethodFilter>("ALL");
  const [openMap, setOpenMap] = useState<Record<string, boolean>>({});
  const [bulkDefault, setBulkDefault] = useState<boolean | null>(null);
  const [openFaq, setOpenFaq] = useState<string | null>(TROUBLESHOOTING[0]?.id ?? null);

  const normalizedQuery = query.trim().toLowerCase();
  const isFiltering = normalizedQuery.length > 0 || methodFilter !== "ALL";

  const filteredSections = useMemo(() => {
    return SECTIONS.map((section) => {
      const endpoints = section.endpoints.filter((item) => {
        if (methodFilter !== "ALL" && item.method !== methodFilter) return false;
        if (!normalizedQuery) return true;
        const paramText = (item.params ?? [])
          .map((param) => `${param.name} ${param.in ?? "body"} ${param.type} ${param.note}`)
          .join(" ");
        const haystack = [
          item.method,
          item.path,
          item.summary,
          item.description ?? "",
          item.tag ?? "",
          ...(item.notes ?? []),
          paramText,
        ]
          .join(" ")
          .toLowerCase();
        return haystack.includes(normalizedQuery);
      });
      return { ...section, endpoints };
    }).filter((section) => section.endpoints.length > 0);
  }, [methodFilter, normalizedQuery]);

  const visibleCount = useMemo(
    () => filteredSections.reduce((total, section) => total + section.endpoints.length, 0),
    [filteredSections],
  );

  const troubleshootingMatches = useMemo(() => {
    if (!normalizedQuery) return [];
    return TROUBLESHOOTING.filter((item) =>
      [item.symptom, item.code, item.cause, ...item.fix, item.id].join(" ").toLowerCase().includes(normalizedQuery),
    );
  }, [normalizedQuery]);

  const autoOpen = isFiltering && visibleCount > 0 && visibleCount <= 4;
  const defaultOpen = bulkDefault ?? autoOpen;

  function clearTransient() {
    setOpenMap({});
    setBulkDefault(null);
  }

  function changeQuery(next: string) {
    setQuery(next);
    clearTransient();
  }

  function changeMethod(next: MethodFilter) {
    setMethodFilter(next);
    clearTransient();
  }

  function resetFilters() {
    setQuery("");
    setMethodFilter("ALL");
    clearTransient();
  }

  function toggleEndpoint(id: string) {
    const current = openMap[id] ?? defaultOpen;
    setOpenMap((prev) => ({ ...prev, [id]: !current }));
  }

  function expandAllVisible() {
    setOpenMap({});
    setBulkDefault(true);
  }

  function collapseAllVisible() {
    setOpenMap({});
    setBulkDefault(false);
  }

  function handleTocClick(id: string) {
    setActiveToc(id);
    if (isFiltering) {
      resetFilters();
      window.setTimeout(() => scrollToId(id), 90);
      return;
    }
    scrollToId(id);
  }

  function renderSearchControls() {
    return (
      <>
        <div className="relative">
          <input
            value={query}
            onChange={(event) => changeQuery(event.target.value)}
            placeholder="Search endpoints, paths, notes, errors…"
            aria-label="Search API reference"
            className="input pr-12 text-[11.5px]"
          />
          {query && (
            <button
              type="button"
              onClick={() => changeQuery("")}
              className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded px-1.5 py-0.5 text-[10px]"
              style={{ color: "var(--text-muted)" }}
            >
              Clear
            </button>
          )}
        </div>
        <div className="flex flex-wrap gap-1">
          {METHOD_FILTERS.map((method) => {
            const active = methodFilter === method;
            const style =
              method === "ALL"
                ? {
                    background: active ? "var(--series-1)" : "var(--panel-raised)",
                    color: active ? "var(--plane)" : "var(--text-secondary)",
                    borderColor: "var(--border)",
                  }
                : {
                    background: active ? METHOD_STYLE[method].background : "var(--panel-raised)",
                    color: active ? METHOD_STYLE[method].color : "var(--text-secondary)",
                    borderColor: active ? METHOD_STYLE[method].borderColor : "var(--border)",
                  };
            return (
              <button
                key={method}
                type="button"
                onClick={() => changeMethod(method)}
                aria-pressed={active}
                className="tabular rounded border px-2 py-0.5 text-[10px] font-medium transition-colors"
                style={style}
              >
                {method === "ALL" ? "All methods" : method}
              </button>
            );
          })}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-1.5 text-[10px]" style={{ color: "var(--text-muted)" }}>
          <span className="tabular">
            Showing {visibleCount} of {TOTAL_ENDPOINTS}
          </span>
          <div className="flex flex-wrap gap-1">
            <button
              type="button"
              onClick={expandAllVisible}
              className="rounded border px-1.5 py-0.5"
              style={{ borderColor: "var(--border)", background: "var(--panel-raised)", color: "var(--text-secondary)" }}
            >
              Expand all
            </button>
            <button
              type="button"
              onClick={collapseAllVisible}
              className="rounded border px-1.5 py-0.5"
              style={{ borderColor: "var(--border)", background: "var(--panel-raised)", color: "var(--text-secondary)" }}
            >
              Collapse all
            </button>
          </div>
        </div>
        {isFiltering && (
          <button
            type="button"
            onClick={resetFilters}
            className="w-full rounded border px-2 py-1 text-[10.5px]"
            style={{ borderColor: "var(--border)", background: "var(--panel-raised)", color: "var(--series-1)" }}
          >
            Clear search &amp; filters
          </button>
        )}
      </>
    );
  }

  function renderSection(section: EndpointSection, filtered: boolean) {
    const totalInSection = section.endpoints.length;
    return (
      <section
        key={filtered ? `filtered-${section.id}` : section.id}
        id={section.id}
        className="panel p-4"
        style={{ scrollMarginTop: 12 }}
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="panel-label">{section.eyebrow}</div>
            <h2 className="mt-0.5 text-[14px] font-semibold tracking-tight">{section.title}</h2>
          </div>
          {totalInSection > 0 && (
            <span
              className="tabular rounded px-2 py-0.5 text-[10px]"
              style={{ background: "var(--panel-raised)", color: "var(--text-muted)" }}
            >
              {filtered
                ? `${totalInSection} match${totalInSection === 1 ? "" : "es"}`
                : `${totalInSection} endpoints`}
            </span>
          )}
        </div>
        {!filtered && (
          <p className="mt-1.5 text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
            {section.summary}
          </p>
        )}

        {!filtered && section.workflows && section.workflows.length > 0 && (
          <div className="mt-3 flex flex-col gap-2.5">
            {section.workflows.map((workflow) => (
              <FlowDiagram key={workflow.title} workflow={workflow} />
            ))}
          </div>
        )}

        {!filtered && <SectionExtras sectionId={section.id} />}

        {section.id === "errors" && !filtered ? (
          <TroubleshootingPanel
            items={TROUBLESHOOTING}
            openId={openFaq}
            onToggle={(id) => setOpenFaq(openFaq === id ? null : id)}
          />
        ) : section.id === "e2e" && !filtered ? (
          <E2EPanel />
        ) : (
          <div className="mt-3 flex flex-col gap-2">
            {section.endpoints.map((item) => (
              <EndpointCard
                key={filtered ? `${item.id}-${normalizedQuery}-${methodFilter}` : item.id}
                ep={item}
                open={openMap[item.id] ?? defaultOpen}
                onToggle={toggleEndpoint}
              />
            ))}
          </div>
        )}
      </section>
    );
  }

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-4">
      {/* Breadcrumb + guide tabs */}
      <div className="panel flex flex-wrap items-center justify-between gap-2 p-2">
        <div className="flex flex-wrap items-center gap-1.5 text-[11.5px]">
          <Link
            href="/guides"
            className="rounded px-2 py-1 transition-colors"
            style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
          >
            ← Guides overview
          </Link>
          <Link
            href="/guides"
            className="rounded px-2.5 py-1 transition-colors"
            style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
          >
            Overview
          </Link>
          <Link
            href="/guides/examples"
            className="rounded px-2.5 py-1 transition-colors"
            style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
          >
            Functions &amp; examples
          </Link>
          <Link
            href="/guides/api"
            aria-current="page"
            className="rounded px-2.5 py-1 font-medium"
            style={{ background: "var(--series-1)", color: "var(--plane)" }}
          >
            API reference
          </Link>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <a
            href="http://localhost:8000/docs"
            target="_blank"
            rel="noreferrer"
            className="rounded px-2 py-1 text-[10.5px] transition-colors"
            style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
          >
            Swagger UI ↗
          </a>
          <Link
            href="/settings"
            className="rounded px-2 py-1 text-[10.5px] transition-colors"
            style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
          >
            Settings
          </Link>
          <Link
            href="/"
            className="rounded px-2 py-1 text-[10.5px] transition-colors"
            style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
          >
            Project Home
          </Link>
        </div>
      </div>

      {/* Hero */}
      <section className="panel overflow-hidden">
        <div
          className="border-b p-5"
          style={{
            borderColor: "var(--border)",
            background:
              "radial-gradient(1100px 320px at 0% 0%, rgba(57, 135, 229, 0.14), transparent 62%), radial-gradient(700px 220px at 100% 0%, rgba(25, 158, 112, 0.10), transparent 65%)",
          }}
        >
          <div className="flex flex-wrap items-start justify-between gap-5">
            <div className="min-w-0 max-w-2xl">
              <div className="panel-label mb-1.5">Guide · API reference</div>
              <h1 className="text-xl font-semibold tracking-tight">Build against the Heimdall API</h1>
              <p className="mt-2 text-[12.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                Production reference for the active local REST API and MCP server: {TOTAL_ENDPOINTS} endpoints
                across projects, Research Lab, libraries, the ledger accounting engine, Live Paper (paper only,
                under construction), ML artifacts, market-data status and agent confirmation — each with request
                and response JSON plus cURL and TypeScript fetch examples. Interactive OpenAPI docs are served at{" "}
                <code className="tabular">http://localhost:8000/docs</code>; deeper engine notes live in{" "}
                <code className="tabular">docs/API.md</code>, <code className="tabular">docs/ACCOUNTING.md</code>{" "}
                and <code className="tabular">docs/MCP.md</code>.
              </p>
              <div className="mt-4 flex flex-wrap items-center gap-2">
                <a href="http://localhost:8000/docs" target="_blank" rel="noreferrer" className="btn-primary">
                  Open Swagger UI ↗
                </a>
                <button
                  type="button"
                  onClick={() => handleTocClick("e2e")}
                  className="rounded border px-3 py-1.5 text-[11.5px]"
                  style={{ borderColor: "var(--border)", background: "var(--panel)", color: "var(--series-1)" }}
                >
                  Jump to end-to-end runbook
                </button>
                <button
                  type="button"
                  onClick={() => handleTocClick("errors")}
                  className="rounded border px-3 py-1.5 text-[11.5px]"
                  style={{ borderColor: "var(--border)", background: "var(--panel)", color: "var(--text-secondary)" }}
                >
                  Troubleshooting
                </button>
              </div>
              <div
                className="mt-3 flex flex-wrap items-center gap-2 rounded border px-2.5 py-2 text-[11px]"
                style={{ borderColor: "var(--border)", background: "var(--panel)" }}
              >
                <span className="panel-label">Base URL</span>
                <code className="tabular text-[11.5px]" style={{ color: "var(--series-1)" }}>
                  {API_BASE_DISPLAY}
                </code>
                <CopyButton text={API_BASE_DISPLAY} label="Copy base URL" />
                <span className="text-[10px] sm:ml-auto" style={{ color: "var(--text-muted)" }}>
                  Frontend override: <code className="tabular">NEXT_PUBLIC_API_URL</code>
                </span>
              </div>
            </div>

            <div
              className="w-full max-w-xs rounded border p-3 text-[11px]"
              style={{ borderColor: "var(--border)", background: "var(--panel)" }}
            >
              <div className="panel-label mb-2">At a glance</div>
              <div className="flex flex-col gap-2" style={{ color: "var(--text-secondary)" }}>
                <div>
                  <b style={{ color: "var(--series-1)" }}>Active surface only.</b> Only active endpoints are documented.
                  Only active authoritative accounting and lifecycle surfaces are documented here.
                </div>
                <div>
                  <b style={{ color: "var(--series-3)" }}>{TOTAL_ENDPOINTS} active endpoints</b> across {SECTIONS.length} guide sections. JSON
                  bodies are validated by FastAPI/Pydantic; interactive schemas are in Swagger at{" "}
                  <code className="tabular">/docs</code>.
                </div>
                <div>
                  <b style={{ color: "var(--series-6)" }}>MCP server</b> on stdio (<code className="tabular">python -m app.mcp</code>) plus opt-in
                  token-gated HTTP at <code className="tabular">/mcp</code>; write/live tools are gated and audited.
                </div>
                <div>
                  <b style={{ color: "var(--status-warning)" }}>Live Paper is under construction.</b> Portfolio risk/preview/rebalance and
                  agent confirmation are blocked unless the linked project is deployed; paper ports only.
                </div>
                <div>
                  <b style={{ color: "var(--status-critical)" }}>No auth on localhost REST.</b> Single-operator local tool; simulated
                  results are not investment advice.
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Conventions at a glance */}
        <div className="border-b p-4" style={{ borderColor: "var(--border)", background: "var(--panel)" }}>
          <div className="panel-label mb-2">Conventions at a glance</div>
          <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
            {HERO_CONVENTIONS.map((item) => (
              <div
                key={item.title}
                className="rounded border p-2.5"
                style={{ borderColor: "var(--border)", background: "var(--panel-raised)", borderTopWidth: 2, borderTopColor: item.tone }}
              >
                <div className="text-[11px] font-semibold" style={{ color: item.tone }}>
                  {item.title}
                </div>
                <div className="mt-1 text-[10.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                  <InlineCode text={item.body} />
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[244px_minmax(0,1fr)]">
        {/* Sidebar: search, filters, TOC */}
        <aside className="hidden xl:block">
          <div
            className="panel sticky top-0 flex max-h-[calc(100vh-16px)] flex-col gap-2 overflow-y-auto p-2"
            style={{ scrollMarginTop: 12 }}
          >
            {renderSearchControls()}
            <div className="border-t pt-2" style={{ borderColor: "var(--border)" }}>
              <div className="panel-label px-1.5 pb-1.5">On this page</div>
              <nav className="flex flex-col" aria-label="API guide sections">
                {SECTIONS.map((section) => {
                  const active = activeToc === section.id;
                  return (
                    <button
                      key={section.id}
                      type="button"
                      onClick={() => handleTocClick(section.id)}
                      className="flex items-center justify-between gap-2 px-2 py-1 text-left text-[11.5px] transition-colors"
                      style={{
                        color: active ? "var(--text-primary)" : "var(--text-muted)",
                        background: active ? "var(--panel-raised)" : "transparent",
                        borderLeft: active ? "2px solid var(--series-1)" : "2px solid transparent",
                      }}
                    >
                      <span className="min-w-0 leading-snug">{section.title.replace(/\s+—.*$/, "")}</span>
                      {section.endpoints.length > 0 && (
                        <span className="tabular shrink-0 text-[9.5px]" style={{ color: "var(--text-muted)" }}>
                          {section.endpoints.length}
                        </span>
                      )}
                    </button>
                  );
                })}
              </nav>
            </div>
            <div
              className="border-t px-2 pt-2 text-[10px] leading-snug"
              style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
            >
              Local base URL <code className="tabular">http://localhost:8000/api</code>. Simulation only — not investment advice. Live
              Paper is IBKR paper-only and under construction.
            </div>
          </div>
        </aside>

        {/* Content */}
        <div className="flex min-w-0 flex-col gap-4">
          {/* Mobile controls */}
          <div className="panel flex flex-col gap-2 p-2 xl:hidden">
            {renderSearchControls()}
            <div className="flex flex-wrap gap-1.5 border-t pt-2" style={{ borderColor: "var(--border)" }}>
              {SECTIONS.map((section) => (
                <button
                  key={section.id}
                  type="button"
                  onClick={() => handleTocClick(section.id)}
                  className="rounded px-2 py-1 text-[10.5px]"
                  style={{
                    background: activeToc === section.id ? "var(--series-1)" : "var(--panel-raised)",
                    color: activeToc === section.id ? "var(--plane)" : "var(--text-secondary)",
                  }}
                >
                  {section.title.replace(/\s+—.*$/, "")}
                </button>
              ))}
            </div>
          </div>

          {isFiltering ? (
            <>
              <div className="panel flex flex-wrap items-center justify-between gap-2 p-3">
                <div>
                  <div className="panel-label">Search results</div>
                  <div className="mt-0.5 text-[12px] font-semibold">
                    {visibleCount} endpoint{visibleCount === 1 ? "" : "s"} match
                    {normalizedQuery ? (
                      <>
                        {" "}for <span style={{ color: "var(--series-1)" }}>{query.trim()}</span>
                      </>
                    ) : null}
                    {methodFilter !== "ALL" ? ` · method ${methodFilter}` : ""}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={resetFilters}
                  className="rounded border px-2.5 py-1 text-[11px]"
                  style={{ borderColor: "var(--border)", background: "var(--panel-raised)", color: "var(--series-1)" }}
                >
                  Clear search &amp; filters
                </button>
              </div>

              {troubleshootingMatches.length > 0 && (
                <section className="panel p-4">
                  <div className="panel-label">Help · troubleshooting matches</div>
                  <h2 className="mt-0.5 text-[14px] font-semibold tracking-tight">
                    {troubleshootingMatches.length} troubleshooting entr
                    {troubleshootingMatches.length === 1 ? "y" : "ies"} match
                  </h2>
                  <TroubleshootingPanel
                    items={troubleshootingMatches}
                    openId={openFaq}
                    onToggle={(id) => setOpenFaq(openFaq === id ? null : id)}
                  />
                </section>
              )}

              {visibleCount === 0 && troubleshootingMatches.length === 0 && (
                <div className="panel p-6 text-center">
                  <div className="text-[12.5px] font-semibold">No endpoints or troubleshooting entries match your search.</div>
                  <p className="mx-auto mt-1.5 max-w-md text-[11px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                    Try a path fragment like <code className="tabular">accounting/jobs</code>, a method filter, a
                    status code like <code className="tabular">409</code>, or a concept like{" "}
                    <code className="tabular">OOS</code>, <code className="tabular">optimize</code> or{" "}
                    <code className="tabular">notebook</code>.
                  </p>
                  <button
                    type="button"
                    onClick={resetFilters}
                    className="mt-3 rounded border px-3 py-1.5 text-[11px]"
                    style={{ borderColor: "var(--border)", background: "var(--panel-raised)", color: "var(--series-1)" }}
                  >
                    Reset search &amp; filters
                  </button>
                </div>
              )}

              {filteredSections.map((section) => renderSection(section, true))}
            </>
          ) : (
            SECTIONS.map((section) => renderSection(section, false))
          )}

          <div
            className="panel flex flex-wrap items-center justify-between gap-2 p-3 text-[10.5px]"
            style={{ color: "var(--text-muted)" }}
          >
            <span>
              Heimdall API reference · {TOTAL_ENDPOINTS} active endpoints · local base URL{" "}
              <code className="tabular">http://localhost:8000/api</code> · simulation only, not investment advice.
            </span>
            <button
              type="button"
              onClick={() => {
                if (isFiltering) resetFilters();
                window.scrollTo({ top: 0, behavior: "smooth" });
              }}
              className="rounded border px-2 py-1 text-[10px]"
              style={{ borderColor: "var(--border)", background: "var(--panel-raised)", color: "var(--text-secondary)" }}
            >
              Back to top ↑
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
