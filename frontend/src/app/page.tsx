"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { apiGet } from "@/lib/api";
import type { NotebookSummary, SavedPortfolio, SavedStrategy } from "@/lib/libraryTypes";
import { BenchmarkPicker } from "./components/BenchmarkPicker";
import { UniversePicker } from "./components/UniversePicker";
import {
  PROJECT_STEPS,
  useProjects,
  type Project,
  type ProjectStep,
} from "./components/ProjectContext";

type LinkedArtifacts = {
  notebooks: NotebookSummary[];
  strategies: SavedStrategy[];
  portfolios: SavedPortfolio[];
};

function recommendedStep(project: Project): ProjectStep {
  if (project.status === "deployed") return PROJECT_STEPS[4];
  if (project.status === "frozen") return project.oos_evaluated ? PROJECT_STEPS[2] : PROJECT_STEPS[2];
  if (project.notebook_ids.length === 0) return PROJECT_STEPS[0];
  if (project.strategy_ids.length === 0) return PROJECT_STEPS[1];
  if (project.portfolio_ids.length === 0) return PROJECT_STEPS[2];
  if (project.current_step === "live") return PROJECT_STEPS[4];
  return PROJECT_STEPS[3];
}

function stepStatus(project: Project, step: ProjectStep): string {
  if (step.id === "research") {
    const n = project.notebook_ids.length;
    return n > 0 ? `${n} notebook${n === 1 ? "" : "s"} linked` : "Save a research notebook";
  }
  if (step.id === "strategy") {
    const n = project.strategy_ids.length;
    return n > 0 ? `${n} strateg${n === 1 ? "y" : "ies"} linked` : "Save a strategy from the research idea";
  }
  if (step.id === "portfolio") {
    const n = project.portfolio_ids.length;
    return n > 0 ? `${n} portfolio${n === 1 ? "" : "s"} linked` : "Blend project strategies into sleeves";
  }
  if (step.id === "risk") {
    return project.portfolio_ids.length > 0 ? "Portfolio ready to optimize" : "Needs a project portfolio";
  }
  return project.portfolio_ids.length > 0 ? "Ready for paper preview" : "Needs a project portfolio";
}

function ProjectBriefEditor({ project }: { project: Project }) {
  const { updateProject } = useProjects();
  const immutable = project.status !== "building";
  const [name, setName] = useState(project.name);
  const [description, setDescription] = useState(project.description || "");
  const [universeIndex, setUniverseIndex] = useState(project.universe_index || "");
  const [benchmark, setBenchmark] = useState(project.benchmark_symbol || "SPY");
  const [notes, setNotes] = useState(project.notes || "");
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState<"idle" | "saved" | "error">("idle");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const save = async () => {
    if (immutable) return;
    if (!name.trim()) {
      setStatus("error");
      setErrorMessage("Project name is required.");
      return;
    }
    setSaving(true);
    try {
      await updateProject({
        name: name.trim(),
        description,
        universe_index: universeIndex.trim() || null,
        benchmark_symbol: benchmark.trim() || "SPY",
        notes,
      });
      setStatus("saved");
      setErrorMessage(null);
    } catch {
      setStatus("error");
      setErrorMessage("Could not save project.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="panel p-3">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <div className="panel-label">Project brief</div>
          <p className="mt-0.5 text-[11px]" style={{ color: "var(--text-muted)" }}>
            Dates are locked at creation. Train / Validation / OOS windows, universe and benchmark carry into every step.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-[11px]" style={{ color: status === "error" ? "var(--status-critical)" : "var(--text-muted)" }}>
            {immutable ? "Locked (frozen)" : status === "saved" ? "Saved" : status === "error" ? "Not saved" : ""}
          </span>
          {!immutable && (
            <button className="btn-primary" onClick={() => void save()} disabled={saving}>
              {saving ? "Saving…" : "Save project"}
            </button>
          )}
        </div>
      </div>
      {immutable && (
        <div className="mb-3 rounded border px-3 py-2 text-[11px]" style={{ borderColor: "var(--status-warning, #c98500)", color: "var(--text-secondary)" }}>
          <b style={{ color: "var(--status-warning, #c98500)" }}>Project is {project.status} and locked forever</b> — dates, brief,
          linked artifacts (notebooks, strategies, portfolios) and settings cannot be changed. Live deployment is under construction.
        </div>
      )}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <label className="block">
          <span className="panel-label mb-1 block">Project name</span>
          <input
            className="input"
            value={name}
            disabled={immutable}
            onChange={(e) => { setName(e.target.value); setStatus("idle"); }}
          />
        </label>
        <label className="block">
          <span className="panel-label mb-1 block">Objective</span>
          <input
            className="input"
            placeholder="What is this project testing?"
            value={description}
            disabled={immutable}
            onChange={(e) => { setDescription(e.target.value); setStatus("idle"); }}
          />
        </label>
        <label className="block">
          <span className="panel-label mb-1 block">Index universe</span>
          <UniversePicker
            value={universeIndex}
            disabled={immutable}
            onChange={(v) => { setUniverseIndex(v); setStatus("idle"); }}
          />
        </label>
        <label className="block">
          <span className="panel-label mb-1 block">Benchmark symbol</span>
          <BenchmarkPicker
            value={benchmark}
            disabled={immutable}
            onChange={(v) => { setBenchmark(v); setStatus("idle"); }}
          />
        </label>
      </div>

      <div className="mt-4 rounded border p-3" style={{ borderColor: "var(--border)" }}>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="panel-label">Date splits — locked at creation</div>
            <p className="mt-0.5 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
              Train fits models, Validation compares variants, and the OOS test window stays hidden until the one-time OOS test is unlocked by freezing.
            </p>
          </div>
          <span className="rounded px-2 py-0.5 text-[10px] font-semibold" style={{ background: "var(--panel-raised)", color: "var(--status-warning, #c98500)" }}>
            LOCKED
          </span>
        </div>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          {[
            { key: "train", title: "01 Training", accent: "var(--series-1)", range: project.splits.train },
            { key: "validation", title: "02 Validation", accent: "var(--series-2)", range: project.splits.validation },
            { key: "oos", title: "03 OOS test (one-time)", accent: "var(--status-warning, #c98500)", range: project.splits.oos },
          ].map((win) => (
            <div key={win.key} className="rounded border p-2.5" style={{ borderColor: "var(--border)" }}>
              <div className="mb-1 text-[11px] font-semibold" style={{ color: win.accent }}>{win.title}</div>
              <div className="tabular text-[11.5px]">{win.range.start} → {win.range.end}</div>
            </div>
          ))}
        </div>
        {errorMessage && (
          <p className="mt-2 text-[11px]" style={{ color: "var(--status-critical)" }}>{errorMessage}</p>
        )}
      </div>

      <label className="mt-3 block">
        <span className="panel-label mb-1 block">Notes</span>
        <textarea
          className="input min-h-16"
          placeholder="Research findings, decisions, caveats…"
          value={notes}
          disabled={immutable}
          onChange={(e) => { setNotes(e.target.value); setStatus("idle"); }}
        />
      </label>
    </section>
  );
}

function ProjectLifecyclePanel({
  project,
  linked,
}: {
  project: Project;
  linked: LinkedArtifacts | null;
}) {
  const router = useRouter();
  const { freezeProject, deleteProject } = useProjects();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const strategies = linked?.strategies ?? [];
  const alphas = strategies.filter((s) => (s.layer_type || "alpha") === "alpha");
  const betas = strategies.filter((s) => (s.layer_type || "alpha") === "beta");
  const portfolios = linked?.portfolios ?? [];
  const layered = portfolios.filter((p) => {
    const sleeves = p.sleeves ?? [];
    return (
      sleeves.some((s) => (s.layer_type || "alpha") === "beta") &&
      sleeves.some((s) => (s.layer_type || "alpha") === "alpha") &&
      sleeves.reduce((sum, s) => sum + Math.abs(s.weight), 0) > 0
    );
  });
  const canFreeze = alphas.length >= 1 && betas.length === 1 && layered.length >= 1;
  const summary = project.oos_evaluation_summary || {};

  const freeze = async () => {
    if (!canFreeze || typeof window === "undefined") return;
    if (!window.confirm(
      `Freeze "${project.name}"? Dates, brief, linked alpha/beta funds, notebooks, strategies and layered portfolio become immutable forever, ` +
      "and the one-time OOS test unlocks. The first OOS route (fixed layer weights in Portfolio & Layers, or walk-forward Risk & Optimization " +
      "if a validation optimization was run) is one-time only. This cannot be undone."
    )) return;
    setBusy("freeze");
    setError(null);
    try {
      await freezeProject(project.id);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    if (typeof window === "undefined" || project.status !== "building") return;
    const phrase = window.prompt(
      `Delete project "${project.name}" permanently? Type the project name to confirm:`
    );
    if (phrase !== project.name) return;
    setBusy("delete");
    setError(null);
    try {
      await deleteProject(project.id);
      router.push("/");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(null);
    }
  };

  const statusColor =
    project.status === "building"
      ? "var(--series-1)"
      : project.status === "frozen"
        ? "var(--status-warning, #c98500)"
        : "var(--status-good)";

  return (
    <section className="panel p-3">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="panel-label">Project lifecycle &amp; deployment</div>
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <span className="rounded px-2 py-0.5 text-[10.5px] font-semibold uppercase tracking-wide" style={{ background: "var(--panel-raised)", color: statusColor }}>
              {project.status}
            </span>
            {project.frozen_at && (
              <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>frozen {project.frozen_at.slice(0, 10)}</span>
            )}
            {project.deployed_at && (
              <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>deployed {project.deployed_at.slice(0, 10)} · IBKR paper</span>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {project.status === "building" && (
            <button
              className="btn-primary"
              onClick={() => void freeze()}
              disabled={!canFreeze || busy !== null}
              title={canFreeze ? "Freeze and unlock one-time OOS" : "Complete the alpha/beta funds and layered portfolio first"}
            >
              {busy === "freeze" ? "Freezing…" : "Freeze project"}
            </button>
          )}
          {project.status === "frozen" && project.oos_evaluated && (
            <span
              className="rounded px-2 py-1 text-[11px] cursor-not-allowed"
              title="Not allowed for now: live deployment is under construction; the project stays frozen forever"
              style={{ background: "var(--panel-raised)", color: "var(--text-muted)" }}
            >
              Live deployment under construction
            </span>
          )}
          {project.status === "deployed" && (
            <Link href="/live" className="btn-primary">Open deployed Live Paper →</Link>
          )}
          <button
            className="rounded px-2 py-1 text-[11px]"
            style={{ background: "var(--panel-raised)", color: "var(--status-critical)" }}
            onClick={() => void remove()}
            disabled={busy !== null || project.status !== "building"}
            title={
              project.status !== "building"
                ? "Not allowed: frozen/deployed projects are locked forever and cannot be deleted"
                : undefined
            }
          >
            {busy === "delete" ? "Deleting…" : "Delete project"}
          </button>
        </div>
      </div>

      {project.status === "building" && (
        <div className="grid grid-cols-1 gap-2 md:grid-cols-4 text-[11px]">
          <div className="rounded border px-2.5 py-2" style={{ borderColor: "var(--border)" }}>
            <span style={{ color: alphas.length >= 1 ? "var(--status-good)" : "var(--status-warning, #c98500)" }}>
              {alphas.length >= 1 ? "✓" : "○"} Alpha funds
            </span>
            <div className="mt-0.5 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
              {alphas.length} linked (need ≥ 1)
            </div>
          </div>
          <div className="rounded border px-2.5 py-2" style={{ borderColor: "var(--border)" }}>
            <span style={{ color: betas.length === 1 ? "var(--status-good)" : "var(--status-warning, #c98500)" }}>
              {betas.length === 1 ? "✓" : "○"} Beta fund
            </span>
            <div className="mt-0.5 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
              {betas.length} linked (need exactly 1)
            </div>
          </div>
          <div className="rounded border px-2.5 py-2" style={{ borderColor: "var(--border)" }}>
            <span style={{ color: layered.length >= 1 ? "var(--status-good)" : "var(--status-warning, #c98500)" }}>
              {layered.length >= 1 ? "✓" : "○"} Layered portfolio
            </span>
            <div className="mt-0.5 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
              {layered.length} linked with alpha + beta sleeves
            </div>
          </div>
          <div className="rounded border px-2.5 py-2" style={{ borderColor: "var(--border)" }}>
            <span style={{ color: "var(--status-good)" }}>✓ Dates locked</span>
            <div className="mt-0.5 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
              OOS hidden until freeze
            </div>
          </div>
        </div>
      )}

      {project.status === "building" && (
        <p className="mt-2 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
          Stage 1: build the alpha/beta strategies. Stage 2: layer them into a saved portfolio. Then freeze.
          OOS data remains locked in Research, Strategies, Portfolio and Optimization until the one-time OOS run.
        </p>
      )}

      {project.status === "frozen" && (
        <div className="rounded border px-3 py-2.5 text-[11.5px]" style={{ borderColor: "var(--border)" }}>
          {!project.oos_evaluated ? (
            <div className="flex flex-col gap-1.5">
              <div>
                <b>Frozen — one-time OOS test available (choose one route; the first successful run locks the project forever).</b>
              </div>
              <div>
                <b>Fixed layer weights (skip optimization):</b>{" "}
                <Link href="/portfolio" style={{ color: "var(--series-1)" }}>Portfolio &amp; Layers</Link>{" "}
                runs the one-time OOS Portfolio test with the saved sleeve weights; risk optimization is ignored for that run.
              </div>
              <div>
                <b>Risk &amp; Optimization OOS:</b>{" "}
                {project.validation_optimization_run_id ? (
                  <>
                    <Link href="/risk" style={{ color: "var(--series-1)" }}>Risk &amp; Optimization</Link>{" "}
                    runs the one-time OOS Optimization using the walk-forward ex-ante allocation framework throughout.
                  </>
                ) : (
                  <span style={{ color: "var(--text-muted)" }}>
                    unavailable for this project because no Validation optimization run was recorded before freezing — use the fixed-layer OOS above.
                  </span>
                )}
              </div>
              <div className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                OOS data stays hidden in Research, Strategies, Portfolio and Optimization until the one-time OOS run completes.
                Live deployment is under construction; no IBKR deployment will be performed now.
              </div>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded px-2 py-0.5" style={{ background: "rgba(12,163,12,0.14)", color: "var(--status-good)" }}>
                OOS evaluated one-time
              </span>
              <span style={{ color: "var(--text-muted)" }}>
                {project.oos_framework === "risk_optimization" ? "walk-forward risk optimization" : project.oos_framework === "fixed_layers" ? "fixed layer weights" : "OOS"}
                {project.oos_evaluated_at ? ` · ${project.oos_evaluated_at.slice(0, 10)}` : ""}
                {project.oos_evaluation_run_id ? ` · run ${project.oos_evaluation_run_id}` : ""}
              </span>
              {typeof summary.total_return === "number" && (
                <span className="tabular">Return {(summary.total_return * 100).toFixed(1)}%</span>
              )}
              {typeof summary.sharpe === "number" && (
                <span className="tabular">Sharpe {summary.sharpe.toFixed(2)}</span>
              )}
              <span style={{ color: "var(--text-muted)" }}>Frozen forever · live deployment under construction.</span>
            </div>
          )}
        </div>
      )}

      {project.status === "deployed" && (
        <div className="rounded border px-3 py-2.5 text-[11.5px]" style={{ borderColor: "var(--border)" }}>
          <b style={{ color: "var(--status-good)" }}>Deployed to IBKR paper</b>
          {" "}— immutable, deploy-only (live deployment is under construction; no new orders from here).{" "}
          <Link href="/live" style={{ color: "var(--series-1)" }}>Open Live Paper →</Link>
        </div>
      )}
      {error && <p className="mt-2 text-[11px]" style={{ color: "var(--status-critical)" }}>{error}</p>}
    </section>
  );
}

function ProjectWorkspace({ project }: { project: Project }) {
  const [linked, setLinked] = useState<LinkedArtifacts | null>(null);
  const notebookKey = project.notebook_ids.join("|");
  const strategyKey = project.strategy_ids.join("|");
  const portfolioKey = project.portfolio_ids.join("|");

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      apiGet<NotebookSummary[]>("/research/notebooks"),
      apiGet<SavedStrategy[]>("/strategy-library"),
      apiGet<SavedPortfolio[]>("/portfolio-library"),
    ])
      .then(([notebooks, strategies, portfolios]) => {
        if (cancelled) return;
        const notebookIds = new Set(notebookKey ? notebookKey.split("|") : []);
        const strategyIds = new Set(strategyKey ? strategyKey.split("|") : []);
        const portfolioIds = new Set(portfolioKey ? portfolioKey.split("|") : []);
        setLinked({
          notebooks: notebooks.filter((n) => notebookIds.has(n.id)),
          strategies: strategies.filter((s) => strategyIds.has(s.id)),
          portfolios: portfolios.filter((p) => portfolioIds.has(p.id)),
        });
      })
      .catch(() => {
        if (!cancelled) setLinked({ notebooks: [], strategies: [], portfolios: [] });
      });
    return () => {
      cancelled = true;
    };
  }, [project.id, notebookKey, strategyKey, portfolioKey]);

  const nextStep = recommendedStep(project);
  const linkedCount =
    (linked?.notebooks.length ?? 0) +
    (linked?.strategies.length ?? 0) +
    (linked?.portfolios.length ?? 0);

  return (
    <div className="flex flex-col gap-4">
      <section className="panel p-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="panel-label mb-1">Project home</div>
            <h1 className="text-lg font-semibold tracking-tight">{project.name}</h1>
            <p className="mt-1 max-w-3xl text-[12px]" style={{ color: "var(--text-secondary)" }}>
              {project.description || "No objective yet — add a short brief below."}
            </p>
            <div className="mt-2 flex flex-wrap gap-2 text-[11px]">
              {project.start && project.end && (
                <span className="rounded px-2 py-0.5" style={{ background: "var(--panel-raised)" }}>
                  {project.start} → {project.end}
                </span>
              )}
              {project.universe_index && (
                <span className="rounded px-2 py-0.5" style={{ background: "var(--panel-raised)" }}>
                  Universe: {project.universe_index}
                </span>
              )}
              <span className="rounded px-2 py-0.5" style={{ background: "var(--panel-raised)" }}>
                Benchmark: {project.benchmark_symbol}
              </span>
              <span className="rounded px-2 py-0.5" style={{ background: "var(--panel-raised)" }}>
                {linkedCount} linked artifact{linkedCount === 1 ? "" : "s"}
              </span>
              <span
                className="rounded px-2 py-0.5"
                style={{
                  background: "var(--panel-raised)",
                  color:
                    project.status === "building"
                      ? "var(--series-1)"
                      : project.status === "frozen"
                        ? "var(--status-warning, #c98500)"
                        : "var(--status-good)",
                }}
              >
                {project.status === "building"
                  ? "Building · dates locked"
                  : project.status === "frozen"
                    ? project.oos_evaluated
                      ? "Frozen · OOS done · live deployment under construction"
                      : "Frozen · one-time OOS unlocked"
                    : "Deployed · IBKR paper"}
              </span>
            </div>
          </div>
          <Link href={nextStep.href} className="btn-primary shrink-0">
            Continue: {nextStep.label} →
          </Link>
        </div>
      </section>

      <section className="panel p-3">
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <div>
            <div className="panel-label">Project workflow</div>
            <p className="mt-0.5 text-[11px]" style={{ color: "var(--text-muted)" }}>
              Follow one project through the five steps — saved artifacts stay linked and prefix the next page.
            </p>
          </div>
          <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>
            Current step: {PROJECT_STEPS.find((s) => s.id === project.current_step)?.label ?? project.current_step}
          </span>
        </div>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-5">
          {PROJECT_STEPS.map((step) => {
            const isNext = step.id === nextStep.id;
            const isCurrent = step.id === project.current_step;
            return (
              <Link
                key={step.id}
                href={step.href}
                className="rounded border p-3 transition-colors"
                style={{
                  borderColor: isNext ? "var(--series-1)" : "var(--border)",
                  background: isCurrent ? "var(--panel-raised)" : "transparent",
                }}
              >
                <div className="mb-2 flex items-center justify-between">
                  <span
                    className="tabular text-[10.5px] font-semibold"
                    style={{ color: isNext ? "var(--series-1)" : "var(--text-muted)" }}
                  >
                    {step.number}
                  </span>
                  {isNext && (
                    <span className="rounded px-1.5 py-0.5 text-[9.5px]" style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}>
                      NEXT
                    </span>
                  )}
                </div>
                <div className="text-[12.5px] font-semibold">{step.label}</div>
                <div className="mt-1 text-[10.5px] leading-snug" style={{ color: "var(--text-muted)" }}>
                  {stepStatus(project, step)}
                </div>
                <div className="mt-2 text-[10.5px]" style={{ color: "var(--series-1)" }}>
                  Open step →
                </div>
              </Link>
            );
          })}
        </div>
      </section>

      <ProjectLifecyclePanel project={project} linked={linked} />

      <ProjectBriefEditor key={project.id} project={project} />

      <section className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="panel p-3">
          <div className="mb-2 flex items-baseline justify-between gap-2">
            <span className="panel-label">Research notebooks</span>
            <Link href="/research" className="text-[11px]" style={{ color: "var(--series-1)" }}>Open →</Link>
          </div>
          {!linked ? (
            <p className="text-[11.5px]" style={{ color: "var(--text-muted)" }}>Loading…</p>
          ) : linked.notebooks.length === 0 ? (
            <p className="text-[11.5px]" style={{ color: "var(--text-muted)" }}>
              No notebook linked yet. Save a notebook in Research Lab to attach it to this project.
            </p>
          ) : (
            <div className="flex flex-col gap-1.5">
              {linked.notebooks.map((nb) => (
                <div key={nb.id} className="rounded border px-2 py-1.5" style={{ borderColor: "var(--border)" }}>
                  <div className="truncate text-[12px]">{nb.title}</div>
                  <div className="tabular text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                    {nb.cell_count} cell{nb.cell_count === 1 ? "" : "s"}
                    {nb.updated_at ? ` · ${String(nb.updated_at).slice(0, 10)}` : ""}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="panel p-3">
          <div className="mb-2 flex items-baseline justify-between gap-2">
            <span className="panel-label">Saved strategies</span>
            <Link href="/strategies" className="text-[11px]" style={{ color: "var(--series-1)" }}>Open →</Link>
          </div>
          {!linked ? (
            <p className="text-[11.5px]" style={{ color: "var(--text-muted)" }}>Loading…</p>
          ) : linked.strategies.length === 0 ? (
            <p className="text-[11.5px]" style={{ color: "var(--text-muted)" }}>
              No strategy linked yet. Save one in Strategy Console to attach it to this project.
            </p>
          ) : (
            <div className="flex flex-col gap-1.5">
              {linked.strategies.map((strategy) => (
                <div key={strategy.id} className="rounded border px-2 py-1.5" style={{ borderColor: "var(--border)" }}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-[12px]">{strategy.name}</span>
                    <span
                      className="rounded px-1.5 py-0.5 text-[9px] font-semibold uppercase"
                      style={{
                        background: "var(--panel-raised)",
                        color: (strategy.layer_type || "alpha") === "beta" ? "var(--series-2)" : "var(--series-1)",
                      }}
                    >
                      {strategy.layer_type || "alpha"}
                    </span>
                  </div>
                  <div className="truncate text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                    {strategy.universe_index ?? (strategy.symbols ?? []).join(", ")}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="panel p-3">
          <div className="mb-2 flex items-baseline justify-between gap-2">
            <span className="panel-label">Portfolios &amp; layers</span>
            <Link href="/portfolio" className="text-[11px]" style={{ color: "var(--series-1)" }}>Open →</Link>
          </div>
          {!linked ? (
            <p className="text-[11.5px]" style={{ color: "var(--text-muted)" }}>Loading…</p>
          ) : linked.portfolios.length === 0 ? (
            <p className="text-[11.5px]" style={{ color: "var(--text-muted)" }}>
              No portfolio linked yet. Save a blend in Portfolio &amp; Layers to attach it to this project.
            </p>
          ) : (
            <div className="flex flex-col gap-1.5">
              {linked.portfolios.map((portfolio) => (
                <div key={portfolio.id} className="rounded border px-2 py-1.5" style={{ borderColor: "var(--border)" }}>
                  <div className="truncate text-[12px]">{portfolio.name}</div>
                  <div className="truncate text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                    {portfolio.sleeves.length} sleeve{portfolio.sleeves.length === 1 ? "" : "s"} · benchmark {portfolio.benchmark_symbol}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}

export default function ProjectHome() {
  const { projects, activeProject, loading, error, openNewProject, selectProject } = useProjects();

  if (loading) {
    return <p style={{ color: "var(--text-muted)" }}>Loading projects…</p>;
  }

  if (!activeProject) {
    return (
      <div className="mx-auto flex max-w-3xl flex-col gap-4">
        <section className="panel p-5">
          <div className="panel-label mb-2">Project workspace</div>
          <h1 className="text-xl font-semibold tracking-tight">Follow one idea from research to paper trading</h1>
          <p className="mt-2 max-w-2xl text-[12.5px] leading-relaxed" style={{ color: "var(--text-secondary)" }}>
            A project links your research notebook, saved strategies, layered portfolio and risk
            process so every step opens with the same universe, dates and benchmark in view.
          </p>
          <div className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-3">
            {PROJECT_STEPS.slice(0, 3).map((step) => (
              <div key={step.id} className="rounded border px-3 py-2" style={{ borderColor: "var(--border)" }}>
                <div className="tabular text-[10px] font-semibold" style={{ color: "var(--series-1)" }}>{step.number}</div>
                <div className="mt-0.5 text-[12px] font-medium">{step.label}</div>
                <div className="mt-0.5 text-[10.5px] leading-snug" style={{ color: "var(--text-muted)" }}>
                  {step.description}
                </div>
              </div>
            ))}
          </div>
          {error && (
            <p className="mt-3 text-[11.5px]" style={{ color: "var(--status-critical)" }}>
              Could not reach projects API: {error}
            </p>
          )}
          <div className="mt-4 flex items-center gap-3">
            <button className="btn-primary" onClick={openNewProject}>Create your first project</button>
            {projects.length > 0 && (
              <select
                className="input w-56"
                value=""
                onChange={(e) => { if (e.target.value) selectProject(e.target.value); }}
              >
                <option value="">Select an existing project…</option>
                {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            )}
          </div>
        </section>
      </div>
    );
  }

  return <ProjectWorkspace key={activeProject.id} project={activeProject} />;
}
