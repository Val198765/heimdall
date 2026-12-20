"use client";

import { useEffect, useRef, useState } from "react";
import { apiGet } from "@/lib/api";
import type { AccountingResult } from "@/lib/accounting";
import { runAccountingJob, type JobProgress } from "@/lib/accounting";
import { DEFAULT_PROJECT_END, DEFAULT_PROJECT_START } from "@/lib/dateSplits";
import type { SavedPortfolio } from "@/lib/libraryTypes";
import { AccountingResultPanel } from "../components/AccountingResultPanel";
import { ProgressBar } from "../components/ProgressBar";
import { useProjects, type SplitStage } from "../components/ProjectContext";
import { ProjectStageSelector } from "../components/ProjectStageSelector";

export default function RiskPage() {
  const { activeProject, loading: projectsLoading, refresh: refreshProjects } = useProjects();
  const loadedProjectRef = useRef<string | null>(null);
  const [portfolios, setPortfolios] = useState<SavedPortfolio[]>([]);
  const [portfolioId, setPortfolioId] = useState("");
  const [start, setStart] = useState(DEFAULT_PROJECT_START);
  const [end, setEnd] = useState(DEFAULT_PROJECT_END);
  const [stage, setStage] = useState<SplitStage | "custom">("train");
  const [targetTePct, setTargetTePct] = useState(10);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<AccountingResult | null>(null);
  const [progress, setProgress] = useState<JobProgress | null>(null);

  useEffect(() => {
    apiGet<SavedPortfolio[]>("/portfolio-library")
      .then((list) => setPortfolios(list))
      .catch(() => setPortfolios([]));
  }, []);

  useEffect(() => {
    if (projectsLoading || portfolios.length === 0) return;
    const project = activeProject;
    const linked = project?.portfolio_ids.find((id) => portfolios.some((p) => p.id === id)) ?? "";
    const timer = setTimeout(() => {
      if (project) {
        const firstForProject = loadedProjectRef.current !== project.id;
        if (firstForProject) {
          loadedProjectRef.current = project.id;
          if (project.splits?.train) {
            setStage("train");
            setStart(project.splits.train.start);
            setEnd(project.splits.train.end);
          } else {
            if (project.start) setStart(project.start);
            if (project.end) setEnd(project.end);
          }
        }
        if (project.status !== "building" && project.splits?.oos) {
          // Frozen/deployed: the only possible risk run is the one-time OOS optimization.
          setStage("oos");
          setStart(project.splits.oos.start);
          setEnd(project.splits.oos.end);
        }
        if (project.validation_optimization_target_tracking_error != null) {
          setTargetTePct(Number((project.validation_optimization_target_tracking_error * 100).toFixed(4)));
        }
        if (linked) setPortfolioId(linked);
        else setPortfolioId((prev) => (prev && portfolios.some((p) => p.id === prev) ? prev : portfolios[0].id));
      } else {
        loadedProjectRef.current = null;
        setPortfolioId((prev) => (prev && portfolios.some((p) => p.id === prev) ? prev : portfolios[0].id));
      }
    }, 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectsLoading, activeProject, activeProject?.status, activeProject?.oos_evaluated, portfolios.length]);

  const selected = portfolios.find((p) => p.id === portfolioId) ?? null;
  const projectPortfolio =
    activeProject?.portfolio_ids.find((id) => portfolios.some((p) => p.id === id)) ?? null;

  const editable = !activeProject || activeProject.status === "building";
  const frozen = activeProject?.status === "frozen";
  const oosDone = Boolean(activeProject?.oos_evaluated);
  const validationOptDone = Boolean(activeProject?.validation_optimization_run_id);
  const oosOptimizeAvailable = Boolean(frozen && !oosDone && validationOptDone);
  const runDisabled = !selected || running || (!editable ? !oosOptimizeAvailable : stage === "oos");

  const run = async () => {
    if (runDisabled) return;
    if (
      oosOptimizeAvailable &&
      activeProject &&
      typeof window !== "undefined" &&
      !window.confirm(
        `Run the one-time out-of-sample Optimization for frozen project "${activeProject.name}" (${start} → ${end})? ` +
        "This uses the walk-forward risk-optimization framework throughout and is final: the result is recorded " +
        "permanently, the project remains frozen forever, and no further optimization or OOS test is allowed."
      )
    ) {
      return;
    }
    setRunning(true);
    setResult(null);
    setProgress(null);
    try {
      const res = await runAccountingJob(
        "/accounting/optimize/start",
        {
          sleeves: selected!.sleeves.map((s) => ({
            name: s.name,
            code: s.code,
            symbols: s.symbols,
            universe_index: s.universe_index,
            weight: s.weight,
          })),
          start,
          end,
          optimize_mode: "target_te",
          target_tracking_error: targetTePct / 100,
          allocation_rebalance_frequency:
            activeProject?.validation_optimization_allocation_rebalance_frequency || "monthly",
          project_id: activeProject?.id ?? null,
          split_stage: activeProject && stage !== "custom" ? stage : null,
        },
        setProgress,
      );
      setResult(res);
      if (activeProject && (stage === "validation" || !editable)) {
        try { await refreshProjects(); } catch { /* refresh is best-effort */ }
      }
    } finally {
      setProgress(null);
      setRunning(false);
    }
  };

  const buttonLabel = running
    ? "Optimizing with ledger engine…"
    : !editable
      ? oosOptimizeAvailable
        ? "Run one-time OOS Optimization"
        : oosDone
          ? "OOS already evaluated — locked"
          : "Frozen — OOS optimization locked"
      : "Optimize & Run";

  return (
    <div className="flex flex-col gap-4">
      <div className="panel p-3">
        <h1 className="text-sm font-semibold tracking-tight">Risk &amp; Optimization</h1>
        <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
          Walk-forward sleeve allocation optimization: at each rebalance the ex-ante allocation is
          re-estimated from prior ex-post sleeve returns only (no lookahead), using ledger-backed
          sleeve histories, then the resulting blend runs through the same whole-share accounting
          engine. Leverage bounds and execution/cash defaults come from Settings.
        </p>
      </div>

      {activeProject && activeProject.status === "building" && validationOptDone && (
        <div className="rounded border px-3 py-2 text-[11.5px]" style={{ borderColor: "var(--series-1)", color: "var(--text-secondary)" }}>
          <b style={{ color: "var(--series-1)" }}>Validation optimization recorded</b>
          {activeProject.validation_optimization_at ? ` (${activeProject.validation_optimization_at.slice(0, 10)})` : ""}.
          When you are happy with it, freeze the project in Project Home to unlock the one-time OOS
          Optimization. Skipping optimization is also fine: the fixed-layer one-time OOS remains
          available in Portfolio &amp; Layers.
        </div>
      )}

      {activeProject && !editable && (
        <div className="rounded border px-3 py-2 text-[11.5px]" style={{ borderColor: "var(--status-warning, #c98500)", color: "var(--text-secondary)" }}>
          {oosOptimizeAvailable ? (
            <>
              <b style={{ color: "var(--status-warning, #c98500)" }}>Project frozen — one-time OOS Optimization available.</b>{" "}
              This uses the risk-optimization framework throughout with dynamic ex-ante sleeve weights
              (no lookahead). It is one-time: a successful run records OOS permanently and the project
              stays frozen forever. If you would rather skip optimization, run the fixed-weights OOS
              test on the layered portfolio in Portfolio &amp; Layers instead.
            </>
          ) : !oosDone && frozen && !validationOptDone ? (
            <>
              <b style={{ color: "var(--status-warning, #c98500)" }}>Frozen — OOS optimization locked.</b>{" "}
              No Validation optimization run is recorded for this project. Run validation optimization
              while building first, or skip optimization and run the fixed-weights one-time OOS test in
              Portfolio &amp; Layers.
            </>
          ) : !oosDone ? (
            <>
              <b style={{ color: "var(--status-warning, #c98500)" }}>Project {activeProject.status}</b> — optimization is locked.
            </>
          ) : (
            <>
              <b style={{ color: "var(--status-warning, #c98500)" }}>OOS already evaluated once</b>
              {activeProject.oos_framework ? ` using ${activeProject.oos_framework === "risk_optimization" ? "risk optimization" : "fixed layer weights"}` : ""}
              {activeProject.oos_evaluated_at ? ` (${activeProject.oos_evaluated_at.slice(0, 10)})` : ""}. The project is
              frozen forever and deploy-only; no further optimization or OOS runs are allowed. Live
              deployment is currently under construction.
            </>
          )}
        </div>
      )}

      <section className="panel p-3">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-5">
          <label className="block lg:col-span-2" title={!editable ? "Locked: project is frozen" : undefined}>
            <span className="panel-label mb-1 block">
              Saved portfolio
              {projectPortfolio && projectPortfolio === portfolioId ? " · linked to project" : ""}
            </span>
            <select
              className="input"
              value={portfolioId}
              disabled={!editable || running}
              title={!editable ? "Locked: the frozen project portfolio cannot be changed" : undefined}
              onChange={(e) => setPortfolioId(e.target.value)}
            >
              <option value="">Select a saved portfolio…</option>
              {portfolios.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}{activeProject?.portfolio_ids.includes(p.id) ? " · project" : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="block" title={!editable ? "Locked: the OOS window is fixed after freeze" : undefined}>
            <span className="panel-label mb-1 block">Start</span>
            <input
              type="date"
              className="input"
              value={start}
              disabled={!editable || running}
              title={!editable ? "Locked: the OOS window is fixed after freeze" : undefined}
              onChange={(e) => { setStart(e.target.value); setStage("custom"); }}
            />
          </label>
          <label className="block" title={!editable ? "Locked: the OOS window is fixed after freeze" : undefined}>
            <span className="panel-label mb-1 block">End</span>
            <input
              type="date"
              className="input"
              value={end}
              disabled={!editable || running}
              title={!editable ? "Locked: the OOS window is fixed after freeze" : undefined}
              onChange={(e) => { setEnd(e.target.value); setStage("custom"); }}
            />
          </label>
          <label className="block" title={!editable ? "Locked: uses the validation optimization target" : "Expected ex-ante tracking error limit (annualized) estimated at each rebalance from prior ex-post returns only; realized ex-post TE is reported with the result"}>
            <span className="panel-label mb-1 block">Target tracking error (%) — ex-ante</span>
            <input
              className="input"
              type="number"
              step="0.5"
              min="0.1"
              value={targetTePct}
              disabled={!editable || running}
              onChange={(e) => setTargetTePct(Number(e.target.value))}
            />
          </label>
        </div>

        <div className="mt-3">
          <ProjectStageSelector
            stage={stage}
            onStageChange={setStage}
            onApply={(s, e) => { setStart(s); setEnd(e); }}
            allowOos={frozen}
            disabled={running || !editable}
          />
        </div>

        {selected && (
          <div className="mt-3 flex flex-wrap items-center gap-2 border-t pt-3 text-[11.5px]" style={{ borderColor: "var(--border)" }}>
            <span className="panel-label">Sleeves:</span>
            {selected.sleeves.map((s) => (
              <span key={s.name} className="rounded px-2 py-0.5" style={{ background: "var(--panel-raised)" }}>
                {s.name}
              </span>
            ))}
          </div>
        )}

        <div className="mt-3 flex items-center gap-3 border-t pt-3" style={{ borderColor: "var(--border)" }}>
          <button
            className="btn-primary"
            onClick={() => void run()}
            disabled={running || runDisabled}
            title={
              !editable && !oosOptimizeAvailable
                ? oosDone
                  ? "Not allowed: OOS was already evaluated once — the project is frozen forever"
                  : "Not allowed: run validation optimization while building first, or use fixed-weights OOS in Portfolio & Layers"
                : undefined
            }
          >
            {buttonLabel}
          </button>
          <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
            At each allocation rebalance, sleeve weights are re-estimated ex-ante from all prior
            ex-post sleeve returns (benchmark-relative target TE when a common index benchmark is
            available), then the target executes at T+1 close. The result reports the full weight
            history plus realized ex-post tracking error.
          </span>
        </div>
        {running && <div className="mt-3"><ProgressBar progress={progress} /></div>}
      </section>

      {result && <AccountingResultPanel result={result} />}
    </div>
  );
}
