"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";

type TocItem = { id: string; label: string };

const TOC: TocItem[] = [
  { id: "startup", label: "Startup & health" },
  { id: "workflow", label: "5-step workflow" },
  { id: "dates", label: "Dates & OOS lock" },
  { id: "freeze", label: "Freeze, OOS & deploy" },
  { id: "research", label: "Research Lab & ML" },
  { id: "strategy", label: "Strategy Console" },
  { id: "portfolio", label: "Portfolio & Layers" },
  { id: "risk", label: "Risk & Optimization" },
  { id: "live", label: "Live Paper" },
  { id: "results", label: "Results & exports" },
  { id: "settings", label: "Settings" },
  { id: "agents", label: "MCP & agents" },
  { id: "governance", label: "Safety & governance" },
  { id: "faq", label: "Troubleshooting / FAQ" },
];

const STEPS: {
  number: string;
  label: string;
  href: string;
  blurb: string;
}[] = [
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
    blurb: "Turn the idea into saved alpha/beta funds and run ledger-backed backtests.",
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
    blurb: "Optimize sleeve allocations to a target tracking error and re-simulate.",
  },
  {
    number: "05",
    label: "Live Paper",
    href: "/live",
    blurb: "Preview and reconcile the portfolio against the IBKR paper account.",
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
  { href: "/guides/examples", label: "Functions & Examples" },
];

const FAQS: { q: string; a: string }[] = [
  {
    q: "The OOS window is disabled or I get a project workflow error.",
    a: "That is the governance gate. While a project is building—and while frozen before its one-time OOS test is recorded—OOS data is hidden everywhere (accounting, notebooks/explorer, strategies, portfolio, optimization) and access is capped at Validation end. Finish Train/Validation work, layer the portfolio, freeze the project, then choose one one-time OOS route: fixed layer weights in Portfolio & Layers (risk optimization ignored), or walk-forward OOS Optimization in Risk & Optimization if a Validation optimization was recorded before freezing. Whichever runs first locks the project forever.",
  },
  {
    q: "The Freeze project button is disabled.",
    a: "Freeze needs at least one linked alpha fund, exactly one linked beta fund, and a linked portfolio containing alpha and beta sleeves with non-zero total weight. Save strategies with the right Alpha/Beta role and the layered portfolio while the project is active so they link automatically.",
  },
  {
    q: "The NDU or IB GATEWAY status dot is red.",
    a: "NDU: click Start NDU in the header (in Docker, the host supervisor on :38890 must be running; docker_up.ps1 starts it). IB Gateway: check the paper credentials in .env, open noVNC at http://localhost:6080/ to accept a 2FA prompt, and if the Gateway says the version is unsupported pull ibgateway and recreate the service.",
  },
  {
    q: "A run starts later than requested or says Warmup start adjusted.",
    a: "The strategy declared WARMUP_DAYS more history than the data source covers before your start date. The engine moves the effective start to data_coverage_start + warmup so trading begins with real history instead of a flat prefix. Lower WARMUP_DAYS or pick a later start.",
  },
  {
    q: "A result is flat or low-exposure with a Liquidity / capacity limited banner.",
    a: "Orders were clipped by the ADV participation cap, residuals expired, or names fell below the minimum ADV filter. Check Rejections & Execution Exceptions, then adjust AUM, participation/ADV settings or residual carry, or choose a more liquid universe.",
  },
  {
    q: "I cannot edit a strategy, notebook or portfolio anymore.",
    a: "It is linked to a frozen or deployed project (or the active project is frozen). Freezing permanently locks the project brief, links and linked artifacts (409 on edits/deletes); linked notebooks and strategies are read-only with disabled controls, not-allowed cursor/tooltips, and frozen project notebooks cannot execute or save ML models. Frozen/deployed projects also cannot be deleted. There is no unfreeze or OOS reset.",
  },
  {
    q: "The live Submit Rebalance button is disabled.",
    a: "Live deployment is under construction: Live Paper preview/rebalance/confirm is disabled for any portfolio linked to a project that is not deployed (including frozen projects), with a not-allowed cursor/tooltip and backend rejection. When live is re-enabled, type confirm trades in the confirmation field to enable Submit Rebalance (Paper); agent-staged rebalances must be confirmed in Pending Confirmations before the 24h expiry.",
  },
];

function jumpTo(id: string, onSelect?: (id: string) => void) {
  onSelect?.(id);
  if (typeof document === "undefined") return;
  const el = document.getElementById(id);
  if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
}

function Section({
  id,
  eyebrow,
  title,
  action,
  children,
}: {
  id: string;
  eyebrow: string;
  title: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section id={id} className="panel p-4" style={{ scrollMarginTop: 12 }}>
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="panel-label">{eyebrow}</div>
          <h2 className="mt-0.5 text-[14px] font-semibold tracking-tight">{title}</h2>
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
      className="rounded border p-3"
      style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
    >
      <div className="mb-1.5 text-[11.5px] font-semibold" style={{ color: tone }}>
        {title}
      </div>
      <div className="text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
        {children}
      </div>
    </div>
  );
}

function FaqItem({
  index,
  question,
  answer,
  open,
  onToggle,
}: {
  index: number;
  question: string;
  answer: string;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <div className="rounded border" style={{ borderColor: "var(--border)" }}>
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-[12px]"
      >
        <span className="flex items-baseline gap-2">
          <span className="tabular text-[10px]" style={{ color: "var(--text-muted)" }}>
            {String(index + 1).padStart(2, "0")}
          </span>
          <span className="font-medium">{question}</span>
        </span>
        <span style={{ color: open ? "var(--series-1)" : "var(--text-muted)" }}>
          {open ? "▾" : "▸"}
        </span>
      </button>
      {open && (
        <div
          className="border-t px-3 py-2.5 text-[11.5px] leading-relaxed"
          style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}
        >
          {answer}
        </div>
      )}
    </div>
  );
}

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

export default function GuidesPage() {
  const [active, setActive] = useState<string>("startup");
  const [openFaq, setOpenFaq] = useState<number | null>(0);

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-4">
      {/* Hero */}
      <section className="panel overflow-hidden">
        <div
          className="border-b p-5"
          style={{
            borderColor: "var(--border)",
            background:
              "radial-gradient(1100px 320px at 0% 0%, rgba(57, 135, 229, 0.14), transparent 62%), radial-gradient(700px 220px at 100% 0%, rgba(217, 89, 38, 0.08), transparent 65%)",
          }}
        >
          <div className="flex flex-wrap items-start justify-between gap-5">
            <div className="min-w-0 max-w-2xl">
              <div className="panel-label mb-1.5">User guide</div>
              <h1 className="text-xl font-semibold tracking-tight">
                Everything from research idea to paper trading
              </h1>
              <p className="mt-2 text-[12.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                Heimdall links one project through a five-step workflow — Research → Strategy →
                Portfolio &amp; Layers → Risk &amp; Optimization → Live Paper — with immutable
                Train / Validation / OOS dates and a whole-share, ledger-backed accounting engine
                underneath every run. Use this page to navigate the system; the full manual lives
                in <code className="tabular">docs/USER_GUIDE.md</code>.
              </p>
              <div className="mt-4 flex flex-wrap items-center gap-2">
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
                  href="/settings"
                  className="rounded border px-3 py-1.5 text-[11.5px]"
                  style={{ borderColor: "var(--border)", background: "var(--panel)", color: "var(--text-secondary)" }}
                >
                  Engine Settings
                </Link>
              </div>
            </div>
            <div className="w-full max-w-xs rounded border p-3 text-[11px]" style={{ borderColor: "var(--border)", background: "var(--panel)" }}>
              <div className="panel-label mb-2">At a glance</div>
              <div className="flex flex-col gap-2" style={{ color: "var(--text-secondary)" }}>
                <div className="flex items-start gap-2">
                  <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: "var(--status-good)" }} />
                  <span>Top status bar shows NDU and IB Gateway health; Start NDU appears when NDU is down.</span>
                </div>
                <div className="flex items-start gap-2">
                  <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: "var(--status-warning)" }} />
                  <span>OOS data stays hidden in every step until the one-time OOS test is recorded; freeze unlocks the one-time OOS route choice.</span>
                </div>
                <div className="flex items-start gap-2">
                  <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: "var(--series-1)" }} />
                  <span>Every result is whole-share ledger accounting with cash, collateral, FX and costs.</span>
                </div>
                <div className="flex items-start gap-2">
                  <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: "var(--series-2)" }} />
                  <span>Live trading connects to IBKR paper accounts only; an agent can stage a rebalance, never submit it.</span>
                </div>
              </div>
            </div>
          </div>
          <div className="mt-4 flex flex-wrap gap-1.5">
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
      </section>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[210px_minmax(0,1fr)]">
        {/* Table of contents */}
        <aside className="hidden xl:block">
          <div className="panel sticky top-0 p-2">
            <div className="panel-label px-2 pb-1.5 pt-1">On this page</div>
            <nav className="flex flex-col">
              {TOC.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => jumpTo(item.id, setActive)}
                  className="block px-2 py-1 text-left text-[11.5px] transition-colors"
                  style={{
                    color: active === item.id ? "var(--text-primary)" : "var(--text-muted)",
                    background: active === item.id ? "var(--panel-raised)" : "transparent",
                    borderLeft:
                      active === item.id ? "2px solid var(--series-1)" : "2px solid transparent",
                  }}
                >
                  {item.label}
                </button>
              ))}
            </nav>
            <div
              className="mt-2 border-t px-2 pt-2 text-[10px] leading-snug"
              style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}
            >
              Simulation only — not investment advice. Live Paper is IBKR paper-only.
            </div>
          </div>
        </aside>

        {/* Content */}
        <div className="flex min-w-0 flex-col gap-4">
          {/* Mobile TOC */}
          <div className="panel flex flex-wrap gap-1.5 p-2 xl:hidden">
            {TOC.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => jumpTo(item.id, setActive)}
                className="rounded px-2 py-1 text-[10.5px]"
                style={{
                  background: active === item.id ? "var(--series-1)" : "var(--panel-raised)",
                  color: active === item.id ? "var(--plane)" : "var(--text-secondary)",
                }}
              >
                {item.label}
              </button>
            ))}
          </div>

          <Section id="startup" eyebrow="01 · Boot" title="Startup & health">
            <div className="rounded border p-3" style={{ borderColor: "var(--border)", background: "var(--plane)" }}>
              <div className="panel-label mb-1">Windows one-shot launcher</div>
              <code className="tabular block overflow-x-auto text-[11px]" style={{ color: "var(--text-secondary)" }}>
                powershell -ExecutionPolicy Bypass -File scripts\setup\docker_up.ps1
              </code>
              <p className="mt-1.5 text-[10.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                Starts Docker Desktop if needed, ensures the host NDU supervisor on :38890, runs
                docker compose up -d (no rebuild unless -Build), then polls and prints health.
                Options: -Build, -TimeoutSec, -SkipNduSupervisor.
              </p>
            </div>
            <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-4">
              {[
                ["Web UI", "http://localhost:3000", "Start here; every page shares the sidebar project context."],
                ["API health", "GET :8000/api/health", "Backend on http://localhost:8000/api; Swagger at /docs."],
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
            <p className="mt-3 text-[11px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
              Health checks: the header shows green <b style={{ color: "var(--status-good)" }}>NDU</b> and{" "}
              <b style={{ color: "var(--status-good)" }}>IB GATEWAY</b> dots (with the paper account id), a
              Refresh control and an Auto-refresh toggle (20s while the tab is visible). NDU status is
              {" "}<code className="tabular">GET /api/data-status/ndu</code>; the paper account is{" "}
              <code className="tabular">GET /api/live/account</code>. Market data is fetched per run from
              Norgate into memory and discarded — no local market-data store exists. App state lives in
              {" "}<code className="tabular">/app/data</code> (Docker volume <code className="tabular">backend_data</code>).
            </p>
          </Section>

          <Section
            id="workflow"
            eyebrow="02 · Project workspace"
            title="Project Home and the five-step workflow"
            action={
              <Link href="/" className="text-[11px]" style={{ color: "var(--series-1)" }}>
                Open Project Home →
              </Link>
            }
          >
            <p className="mb-3 text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
              Create a project from the sidebar (<b>+ New project</b>) with a name, objective, index
              universe, benchmark and four immutable date boundaries. Saving a notebook, strategy or
              portfolio while a project is active links it to that project automatically. The sidebar
              marks a workflow step complete (✓) once the project has a linked artifact for it, and the
              project page shows a <b>Continue: next step →</b> button.
            </p>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-5">
              {STEPS.map((step) => (
                <Link
                  key={step.number}
                  href={step.href}
                  className="rounded border p-3 transition-colors"
                  style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}
                >
                  <div className="tabular text-[10px] font-semibold" style={{ color: "var(--series-1)" }}>
                    {step.number}
                  </div>
                  <div className="mt-0.5 text-[12px] font-semibold">{step.label}</div>
                  <div className="mt-1 text-[10.5px] leading-snug" style={{ color: "var(--text-muted)" }}>
                    {step.blurb}
                  </div>
                  <div className="mt-2 text-[10.5px]" style={{ color: "var(--series-1)" }}>
                    Open step →
                  </div>
                </Link>
              ))}
            </div>
            <div className="mt-3 rounded border px-3 py-2 text-[11px] leading-relaxed" style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}>
              <b>Project Home</b> holds the editable brief (while building), the locked date cards, a
              lifecycle checklist, the linked notebooks/strategies/portfolios and the Delete button
              (available only while building; type the project name to confirm; linked artifacts are
              preserved). Live deployment is under construction, so the deploy action is a disabled
              notice rather than a button.
            </div>
          </Section>

          <Section id="dates" eyebrow="03 · Research integrity" title="Date boundaries and the OOS lock">
            <div className="grid grid-cols-1 gap-2 md:grid-cols-3">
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
                  use: "Compare variants and tune hyperparameters.",
                },
                {
                  title: "OOS test (one-time)",
                  tone: "var(--status-warning)",
                  range: "Gate 2 → End of OOS",
                  use: "Hidden until the one-time OOS test is recorded; one test only.",
                },
              ].map((w) => (
                <div key={w.title} className="rounded border p-3" style={{ borderColor: "var(--border)", borderTopWidth: 2, borderTopColor: w.tone }}>
                  <div className="text-[11.5px] font-semibold" style={{ color: w.tone }}>
                    {w.title}
                  </div>
                  <div className="tabular mt-1 text-[11px]">{w.range}</div>
                  <div className="mt-1 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                    {w.use}
                  </div>
                </div>
              ))}
            </div>
            <ul className="mt-3 flex list-disc flex-col gap-1.5 pl-5 text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
              <li>
                Four inputs — <b>Beginning</b>, <b>Gate 1 (Validation starts)</b>, <b>Gate 2 (OOS starts)</b>,{" "}
                <b>End of OOS</b> — derive contiguous windows with no overlaps or gaps; an Auto-split
                60/20/20 helper fills the gates from the overall span. Dates are locked permanently at
                creation.
              </li>
              <li>
                While <b>building</b>, OOS data is hidden and inaccessible everywhere: accounting runs
                are rejected on/after OOS start, notebook execution is capped at Validation end, and the
                Research Lab explorer rejects requests beyond Validation end.
              </li>
              <li>
                Strategy Console never offers an OOS window. Portfolio &amp; Layers shows the fixed-layer
                OOS after freeze; Risk &amp; Optimization shows the one-time OOS Optimization after freeze
                only when a Validation optimization run was recorded. Both use the saved layered
                portfolio.
              </li>
            </ul>
          </Section>

          <Section
            id="freeze"
            eyebrow="04 · Lifecycle"
            title="Freeze, one-time OOS and locked lifecycle"
            action={
              <Link href="/portfolio" className="text-[11px]" style={{ color: "var(--series-1)" }}>
                Portfolio &amp; Layers →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-2 md:grid-cols-3">
              {[
                {
                  title: "building",
                  tone: "var(--series-1)",
                  text: "Editable brief, links and artifacts. Train/Validation runs only; OOS hidden in every step.",
                },
                {
                  title: "frozen",
                  tone: "var(--status-warning)",
                  text: "Project, linked notebooks/strategies/portfolios locked forever (read-only, not deletable). Only one one-time OOS route is runnable.",
                },
                {
                  title: "deployed",
                  tone: "var(--status-good)",
                  text: "OOS recorded with framework (fixed layers or walk-forward risk optimization); frozen forever. Live deployment is under construction.",
                },
              ].map((s) => (
                <div key={s.title} className="rounded border p-3" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}>
                  <div className="text-[11px] font-semibold uppercase tracking-wide" style={{ color: s.tone }}>
                    {s.title}
                  </div>
                  <div className="mt-1 text-[10.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                    {s.text}
                  </div>
                </div>
              ))}
            </div>
            <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-2">
              <div className="rounded border p-3" style={{ borderColor: "var(--border)" }}>
                <div className="panel-label mb-2">Freeze checklist</div>
                <div className="flex flex-col gap-1.5 text-[11.5px]" style={{ color: "var(--text-secondary)" }}>
                  <div className="flex items-start gap-2">
                    <span style={{ color: "var(--status-good)" }}>✓</span>
                    <span>At least <b>1 linked alpha fund</b> (strategy with layer type Alpha).</span>
                  </div>
                  <div className="flex items-start gap-2">
                    <span style={{ color: "var(--status-good)" }}>✓</span>
                    <span><b>Exactly 1 linked beta fund</b> (the market/passive core).</span>
                  </div>
                  <div className="flex items-start gap-2">
                    <span style={{ color: "var(--status-good)" }}>✓</span>
                    <span>A linked <b>layered portfolio</b> with at least one alpha sleeve and one beta sleeve, non-zero total weight.</span>
                  </div>
                </div>
                <p className="mt-2 text-[10.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                  After freeze, choose one one-time OOS route: fixed layer weights in Portfolio &amp;
                  Layers (risk optimization ignored), or walk-forward OOS Optimization in Risk &amp;
                  Optimization if a Validation optimization run was recorded first. Success records the
                  OOS result and framework permanently (no reset/unfreeze). Live deployment is under
                  construction — the deploy button is a disabled notice and live actions for undeployed
                  portfolios are blocked.
                </p>
              </div>
              <div className="rounded border p-3" style={{ borderColor: "var(--status-warning)" }}>
                <div className="panel-label mb-2" style={{ color: "var(--status-warning)" }}>
                  Locked once frozen
                </div>
                <ul className="flex list-disc flex-col gap-1 pl-4 text-[11px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                  <li>Project brief, dates and links cannot be changed.</li>
                  <li>Linked notebooks, strategies and portfolios cannot be edited or deleted.</li>
                  <li>Strategy, portfolio (non-OOS) and optimization runs are rejected as deploy-only; the project cannot be deleted.</li>
                  <li>Linked notebooks/strategies/portfolios are read-only in the UI with not-allowed cursor/tooltips; notebook execution and ML save_model are locked for frozen projects.</li>
                  <li>If no Validation optimization was recorded before freeze, the optimized OOS route is unavailable; fixed-layer OOS still works.</li>
                </ul>
              </div>
            </div>
          </Section>

          <Section
            id="research"
            eyebrow="05 · Step 01"
            title="Research Lab and the AI/ML framework"
            action={
              <Link href="/research" className="text-[11px]" style={{ color: "var(--series-1)" }}>
                Open Research Lab →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <Card title="Data Explorer">
                Search the live Norgate catalog (indices/watchlists, equities, futures, FX, economic
                series). A security snapshot shows metadata, summary stats, adjusted-close chart,
                recent bars and dividends/splits; an index view shows point-in-time constituents as of a
                date plus additions/removals with effective dates. <b>+ Notebook cell</b> inserts ready
                data-loading code. Until the one-time OOS test is recorded, explorer dates are capped at Validation end.
              </Card>
              <Card title="Notebook">
                Jupyter-style code and markdown cells with Run / Run all, persistent in-memory kernel
                variables, and rendered stdout, errors, tables, charts and JSON. Available:{" "}
                <code className="tabular">pd</code>, <code className="tabular">np</code>,{" "}
                <code className="tabular">data.bars / index_members / index_details / search / instrument / indices</code>,{" "}
                <code className="tabular">plot()</code> and <code className="tabular">ml</code>. Saving with
                an active project links the notebook automatically. <b>ML template</b> creates a
                Train → Validation notebook whose separate OOS cell stays blocked until the one-time OOS test is recorded. For a frozen project the notebook is read-only and cell execution/ML save_model are locked.
              </Card>
            </div>
            <div className="mt-3 rounded border p-3" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}>
              <div className="panel-label mb-2">ML helpers and saved model artifacts</div>
              <div className="grid grid-cols-1 gap-2 text-[11px] leading-relaxed md:grid-cols-2" style={{ color: "var(--text-secondary)" }}>
                <div>
                  <code className="tabular">ml.build_panel(bars, feature_windows=..., label_horizon=...)</code>{" "}
                  builds leak-free features (momentum, volatility, MA gaps, volume trend) with labels
                  excluded when they spill past the training window.{" "}
                  <code className="tabular">ml.RidgeRegressor</code> and{" "}
                  <code className="tabular">ml.LogisticClassifier</code> plug into{" "}
                  <code className="tabular">ml.CrossSectionalModel</code> for fit / evaluate (IC, rank IC,
                  hit rate) / weights (long-only or long/short, optional dollar-neutral).
                </div>
                <div>
                  <code className="tabular">ml.save_model(...)</code> in notebooks writes a plain-JSON
                  artifact (no pickle): feature spec, scaler, coefficients, hyperparameters, metrics.{" "}
                  <code className="tabular">ml.load_model(...)</code> is read-only in Strategy Console, OOS
                  and live code (the strategy sandbox has no save_model). Read/delete via{" "}
                  <code className="tabular">/api/ml-models</code> or MCP. Three ML examples plus Beta Core
                  are seeded in the strategy library.
                </div>
              </div>
            </div>
          </Section>

          <Section
            id="strategy"
            eyebrow="06 · Step 02"
            title="Strategy Console"
            action={
              <Link href="/strategies" className="text-[11px]" style={{ color: "var(--series-1)" }}>
                Open Strategy Console →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
              <ul className="flex list-disc flex-col gap-1.5 pl-5 text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
                <li>
                  Save/load/delete named strategies with an <b>Alpha fund</b> or <b>Beta fund</b> role;
                  saving links to the active project.
                </li>
                <li>
                  Choose the default <b>point-in-time index universe</b> (whole index plus automatic index
                  benchmark) or <b>fixed symbols</b> as an advanced/custom list.
                </li>
                <li>
                  Pick the project <b>Train</b> or <b>Validation</b> window (OOS disabled here), run the
                  ledger backtest as a background job with progress, then inspect the result tabs.
                </li>
                <li>
                  Execution, cash, leverage, shorting, futures and delisting defaults come from Settings;
                  code can override for one run with <code className="tabular">STRATEGY_SETTINGS</code> or
                  uppercase constants, and declare <code className="tabular">WARMUP_DAYS</code> /{" "}
                  <code className="tabular">REBALANCE_FREQUENCY</code>.
                </li>
                <li>
                  Library ships 15 seeded examples (including 3 ML examples and Beta Core). Only the
                  latest run is kept — rerun a saved strategy to reproduce; frozen projects or frozen
                  strategy artifacts lock the page (read-only, controls disabled with not-allowed cursor/tooltips, runs disabled).
                </li>
              </ul>
              <div className="rounded border p-3" style={{ borderColor: "var(--border)", background: "var(--plane)" }}>
                <div className="panel-label mb-1.5">The strategy contract</div>
                <pre className="tabular overflow-x-auto text-[10.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>{`def on_rebalance(snapshot):
    # snapshot.as_of = signal day N
    # snapshot.bars[symbol] = OHLCV through N only
    symbols = sorted(snapshot.bars.keys())
    if not symbols:
        return {}            # 100% cash
    w = 1.0 / len(symbols)
    return {s: w for s in symbols}`}</pre>
                <p className="mt-2 text-[10.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
                  Signal on day N executes at day N+1&apos;s close auction; first realized return is
                  N+1 → N+2. Positive weights are long, negative weights short; whole shares and
                  integer futures only. See docs/WRITING_STRATEGIES.md.
                </p>
              </div>
            </div>
          </Section>

          <Section
            id="portfolio"
            eyebrow="07 · Step 03"
            title="Portfolio & Layers"
            action={
              <Link href="/portfolio" className="text-[11px]" style={{ color: "var(--series-1)" }}>
                Open Portfolio &amp; Layers →
              </Link>
            }
          >
            <ul className="flex list-disc flex-col gap-1.5 pl-5 text-[11.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
              <li>
                Add sleeves with <b>+ Add project strategies</b> or from the library; each sleeve keeps
                its <b>alpha</b> (blue) or <b>beta</b> (orange) role, and a portfolio allows at most one
                beta sleeve.
              </li>
              <li>
                Set allocation dials (0–2x slider plus numeric input); total allocation is displayed and
                does not have to sum to 1. Save/load/delete portfolios; saving links to the active
                project.
              </li>
              <li>
                While building, run the blended ledger portfolio on Train or Validation. After freeze,
                editing locks and the page can run the one-time fixed-layer OOS on the saved layered
                portfolio with a confirmation prompt — risk optimization is ignored/skipped for that
                route. The optimized walk-forward OOS route lives in Risk &amp; Optimization; whichever
                one-time route runs first locks the project forever.
              </li>
            </ul>
          </Section>

          <Section
            id="risk"
            eyebrow="08 · Step 04"
            title="Risk & Optimization"
            action={
              <Link href="/risk" className="text-[11px]" style={{ color: "var(--series-1)" }}>
                Open Risk &amp; Optimization →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <Card title="Walk-forward ex-ante target tracking error">
                Select a saved portfolio (the project-linked one is preferred), pick Train or Validation
                dates, set <b>Target tracking error (%) — ex-ante</b> and click <b>Optimize &amp; Run</b>.
                Sleeve return histories come from the ledger engine on the full trading-day calendar
                (signal T → T+1 close). Allocations are re-estimated at every monthly allocation rebalance
                using only ex-post sleeve returns strictly before that decision date (no lookahead), then
                applied at T+1 close. Each decision limits expected ex-ante TE vs the common index
                benchmark; the result reports the full weight history (chart + table), per-sleeve
                diagnostics (IC, breadth, effective breadth, implied/realized IR, active risk), and
                realized ex-post TE (which can differ slightly).
              </Card>
              <Card title="Validation → one-time OOS Optimization" tone="var(--status-warning)">
                A Validation optimization records its run id, mode, target TE and allocation frequency on
                the project. After freezing, if that record exists, Risk &amp; Optimization offers
                <b> Run one-time OOS Optimization</b> using the walk-forward framework throughout the OOS
                window. It is one-time and locks the project forever with framework risk_optimization. If
                you skip optimization, fixed-layer OOS in Portfolio &amp; Layers still runs (optimization
                ignored). No Validation optimization recorded → optimized OOS is unavailable. Live
                deployment is under construction.
              </Card>
            </div>
          </Section>

          <Section
            id="live"
            eyebrow="09 · Step 05"
            title="Live Paper — IBKR paper account workflow"
            action={
              <Link href="/live" className="text-[11px]" style={{ color: "var(--series-1)" }}>
                Open Live Paper →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <div className="flex flex-col gap-2">
                {[
                  ["1", "Connect and monitor", "Account tiles (Net Liquidation, Cash, Buying Power, daily/unrealized/realized P&L, Excess Liquidity, cushion), positions, P&L drivers, open orders and realized ex-post performance vs a benchmark from recorded NAV history."],
                  ["2", "Preview a rebalance", "Select the project-linked portfolio and click Preview. Ex-ante risk shows forecast vol, tracking error, beta, VaR and CVaR. Rebalance Impact shows turnover, estimated cost, gross/net before → after, a weight-change waterfall and the exact trade list (MOC equities, MKT futures/FX)."],
                  ["3", "Submit with confirmation (under construction)", "Live deployment is under construction: preview/rebalance/confirm is blocked for portfolios linked to a project that is not deployed (including frozen projects), with backend rejection and disabled not-allowed controls. When live is re-enabled, type confirm trades to enable Submit Rebalance (Paper)."],
                  ["4", "Verify and reconcile", "Outstanding Orders lists open orders (Cancel All Orders needs \"cancel orders\" before the ~15:45 ET cutoff); Trade Blotter keeps an append-only audit trail with CSV export; Broker vs Blotter Reconciliation is read-only and checks positions, executions and commissions."],
                ].map(([n, title, text]) => (
                  <div key={n} className="flex gap-2.5 rounded border p-2.5" style={{ borderColor: "var(--border)" }}>
                    <span className="tabular mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold" style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}>
                      {n}
                    </span>
                    <div>
                      <div className="text-[11.5px] font-semibold">{title}</div>
                      <div className="mt-0.5 text-[11px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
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
                  socket) and refuses live-money ports. Market-on-close orders need to be submitted
                  before the exchange cutoff.
                </Card>
              </div>
            </div>
          </Section>

          <Section id="results" eyebrow="10 · Output" title="Result tabs, ledger and exports">
            <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
              {[
                ["Summary", "KPI tiles, ex-post risk/return stats, sleeve allocation, NAV vs benchmark chart, benchmark comparison, P&L attribution + balance-sheet reconciliation and Rejections & Execution Exceptions."],
                ["Daily Holdings", "Positions and cash by currency with Operating, Restricted collateral, Parked, Futures margin, Free/available and Total cash, plus per-subaccount rows and definitions."],
                ["Events / Corporate Actions", "Dividends, splits, short sales/covers, borrow accruals, futures rolls, delisting, index-removal exits and consolidated daily margin borrow/repayment summaries with amounts, balances, rates and reasons."],
                ["Ledger", "Paginated double-entry journal filterable by date and account prefix, showing debit/credit postings."],
                ["Trades", "Fills (auction price, bps, participation, commission) and Rejected Orders with reasons."],
              ].map(([title, text]) => (
                <Card key={title} title={title}>
                  {text}
                </Card>
              ))}
            </div>
            <div className="mt-3 rounded border p-3" style={{ borderColor: "var(--border)" }}>
              <div className="panel-label mb-2">Exports from the result toolbar</div>
              <div className="flex flex-wrap gap-2 text-[11px]">
                {[
                  ["CSV zip", "Summary, NAV, returns, exposure, holdings, cash, events, fills, rejected, ledger, trial balance, benchmark"],
                  ["Excel", "Multi-sheet workbook"],
                  ["PDF Board Review", "Full 10-page Board / IC review"],
                  ["PDF IC Pack", "Condensed 4-page pack"],
                  ["PDF Fact Sheet", "Dense 1-page Investor / LP fact sheet"],
                ].map(([label, hint]) => (
                  <div key={label} className="rounded border px-2.5 py-1.5" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }} title={hint}>
                    <div className="text-[11px] font-medium" style={{ color: "var(--series-1)" }}>{label}</div>
                    <div className="mt-0.5 text-[10px]" style={{ color: "var(--text-muted)" }}>{hint}</div>
                  </div>
                ))}
              </div>
              <p className="mt-2 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                Every successful run persists a run_id and replaces the previous latest run (no run
                history archive; saved strategies/portfolios are the durable library). Exports are also
                available via the REST API and MCP.
              </p>
            </div>
          </Section>

          <Section
            id="settings"
            eyebrow="11 · Defaults"
            title="Settings — one place for all engine defaults"
            action={
              <Link href="/settings" className="text-[11px]" style={{ color: "var(--series-1)" }}>
                Open Settings →
              </Link>
            }
          >
            <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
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
            <p className="mt-2 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
              NDU status and Start NDU live in the top status bar, not Settings. Defaults are stored in
              backend/data/settings.json.
            </p>
          </Section>

          <Section id="agents" eyebrow="12 · Automation" title="MCP and AI agents">
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <Card title="Transports">
                <b>stdio</b> is the default and has zero network surface: local agents spawn{" "}
                <code className="tabular">python -m app.mcp</code> from backend/ (or{" "}
                <code className="tabular">docker compose exec -T backend python -m app.mcp</code>).{" "}
                <b>HTTP</b> is optional and token-gated at <code className="tabular">/mcp</code> when{" "}
                <code className="tabular">HEIMDALL_MCP_ENABLE=true</code> and a bearer token are set in
                backend/.env.
              </Card>
              <Card title="Gating & audit" tone="var(--series-2)">
                Read/compute tools are always available. Write tools (strategies, project lifecycle,
                update_settings) are opt-in behind HEIMDALL_MCP_ENABLE_WRITE_TOOLS and every accepted
                mutation is appended to backend/data/mcp_audit.jsonl. Live tools are opt-in behind
                HEIMDALL_MCP_ENABLE_LIVE_TOOLS; preview_rebalance only stages a pending action for human
                confirmation. The /assistant page uses the same tools and is gated by
                NEXT_PUBLIC_AGENT_ENABLED.
              </Card>
            </div>
            <div className="mt-3 rounded border px-3 py-2 text-[11px] leading-relaxed" style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}>
              No agent tool can place, modify or submit orders (cancel_all_orders is remove-only and
              audited). Agents share the same OOS lock, immutable dates and freeze/deploy rules as the
              UI. Details: <b>docs/AGENT_GUIDE.md</b> and <b>docs/MCP.md</b>.
            </div>
          </Section>

          <Section id="governance" eyebrow="13 · Guardrails" title="Safety and governance">
            <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
              {[
                ["No persistent Norgate data", "Prices, membership, FX and rates are fetched per run in memory and discarded. Only app-owned settings, strategies, notebooks, ledger/blotter and model artifacts are stored."],
                ["Whole shares & integer futures", "No fractional shares; auction fills include spread, slippage, impact, commissions and ADV participation caps."],
                ["Paper trading only", "Live Paper refuses live-money IBKR ports. Using it against real capital is outside scope."],
                ["Research integrity", "Locked contiguous dates, OOS hidden in every step until the one-time OOS test is recorded, one-time OOS via fixed-layer Portfolio OOS or walk-forward Risk Optimization (validation record required), no reset/unfreeze, frozen projects/artifacts cannot be edited or deleted, live blocked for undeployed portfolios."],
                ["Human confirmation", "UI submit requires typing a confirmation phrase; agent-staged rebalances require a human click and are recomputed fresh. Append-only audit log and trade blotter."],
                ["Trust model & disclaimer", "Single-operator localhost tool; strategy code has trimmed builtins, a wall-clock deadline between days and job limits, not a hard process sandbox. Backtests are simulated, not advice."],
              ].map(([title, text]) => (
                <Card key={title} title={title}>
                  {text}
                </Card>
              ))}
            </div>
          </Section>

          <Section id="faq" eyebrow="14 · Help" title="Troubleshooting & FAQ">
            <div className="flex flex-col gap-2">
              {FAQS.map((f, i) => (
                <FaqItem
                  key={f.q}
                  index={i}
                  question={f.q}
                  answer={f.a}
                  open={openFaq === i}
                  onToggle={() => setOpenFaq(openFaq === i ? null : i)}
                />
              ))}
            </div>
            <p className="mt-3 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
              More detail and edge cases are in docs/USER_GUIDE.md §14. If the Gateway reports an
              outdated version, run docker compose pull ibgateway then recreate ibgateway and novnc.
            </p>
          </Section>

          {/* Reference docs */}
          <section className="panel p-4">
            <div className="panel-label mb-1">Reference library</div>
            <h2 className="mb-3 text-[14px] font-semibold tracking-tight">Repository documentation</h2>
            <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
              {DOCS.map((d) => (
                <div key={d.path} className="rounded border px-3 py-2" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}>
                  <code className="tabular text-[11px]" style={{ color: "var(--series-1)" }}>{d.path}</code>
                  <div className="mt-0.5 text-[10.5px]" style={{ color: "var(--text-muted)" }}>{d.blurb}</div>
                </div>
              ))}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
