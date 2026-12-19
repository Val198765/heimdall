"use client";

import { useEffect, useRef, useState } from "react";
import { apiGet } from "@/lib/api";
import type { AccountingResult } from "@/lib/accounting";
import { runAccountingJob, type JobProgress } from "@/lib/accounting";
import { AccountingResultPanel } from "../components/AccountingResultPanel";
import { ProgressBar } from "../components/ProgressBar";
import { useProjects, type SplitStage } from "../components/ProjectContext";
import { ProjectStageSelector } from "../components/ProjectStageSelector";

type SavedSleeve = {
  name: string;
  code: string;
  symbols: string[] | null;
  universe_index: string | null;
  weight: number;
};

type SavedPortfolio = {
  id: string;
  name: string;
  benchmark_symbol: string;
  sleeves: SavedSleeve[];
};

export default function RiskPage() {
  const { activeProject, loading: projectsLoading } = useProjects();
  const loadedProjectRef = useRef<string | null>(null);
  const [portfolios, setPortfolios] = useState<SavedPortfolio[]>([]);
  const [portfolioId, setPortfolioId] = useState("");
  const [start, setStart] = useState("2025-06-02");
  const [end, setEnd] = useState("2026-12-15");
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
        if (loadedProjectRef.current === project.id) return;
        loadedProjectRef.current = project.id;
        if (project.splits?.train) {
          setStage("train");
          setStart(project.splits.train.start);
          setEnd(project.splits.train.end);
        } else {
          if (project.start) setStart(project.start);
          if (project.end) setEnd(project.end);
        }
        if (linked) setPortfolioId(linked);
        else setPortfolioId((prev) => (prev && portfolios.some((p) => p.id === prev) ? prev : portfolios[0].id));
      } else {
        setPortfolioId((prev) => (prev && portfolios.some((p) => p.id === prev) ? prev : portfolios[0].id));
      }
    }, 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectsLoading, activeProject, portfolios.length]);

  const selected = portfolios.find((p) => p.id === portfolioId) ?? null;
  const projectPortfolio =
    activeProject?.portfolio_ids.find((id) => portfolios.some((p) => p.id === id)) ?? null;

  const projectLocked = Boolean(activeProject && activeProject.status !== "building");
  const runDisabled = !selected || projectLocked || stage === "oos";

  const run = async () => {
    if (runDisabled) return;
    setRunning(true);
    setResult(null);
    setProgress(null);
    try {
      const res = await runAccountingJob(
        "/accounting/optimize/start",
        {
          sleeves: selected.sleeves.map((s) => ({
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
          project_id: activeProject?.id ?? null,
          split_stage: activeProject && stage !== "custom" ? stage : null,
        },
        setProgress,
      );
      setResult(res);
    } finally {
      setProgress(null);
      setRunning(false);
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="panel p-3">
        <h1 className="text-sm font-semibold tracking-tight">Risk &amp; Optimization</h1>
        <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
          Optimize sleeve allocations to a target tracking error using ledger-backed sleeve return
          histories, then run the resulting blend through the same whole-share accounting engine.
          Leverage bounds and execution/cash defaults come from Settings.
        </p>
      </div>

      {projectLocked && (
        <div className="rounded border px-3 py-2 text-[11.5px]" style={{ borderColor: "var(--status-warning, #c98500)", color: "var(--text-secondary)" }}>
          <b style={{ color: "var(--status-warning, #c98500)" }}>Project {activeProject?.status}</b> — optimization is locked.
          Only the one-time OOS test on the layered portfolio (Portfolio &amp; Layers) and deployment remain.
        </div>
      )}

      <section className="panel p-3">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-5">
          <label className="block lg:col-span-2">
            <span className="panel-label mb-1 block">
              Saved portfolio
              {projectPortfolio && projectPortfolio === portfolioId ? " · linked to project" : ""}
            </span>
            <select className="input" value={portfolioId} disabled={projectLocked} onChange={(e) => setPortfolioId(e.target.value)}>
              <option value="">Select a saved portfolio…</option>
              {portfolios.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}{activeProject?.portfolio_ids.includes(p.id) ? " · project" : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">Start</span>
            <input
              type="date"
              className="input"
              value={start}
              disabled={projectLocked}
              onChange={(e) => { setStart(e.target.value); setStage("custom"); }}
            />
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">End</span>
            <input
              type="date"
              className="input"
              value={end}
              disabled={projectLocked}
              onChange={(e) => { setEnd(e.target.value); setStage("custom"); }}
            />
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">Target tracking error (%)</span>
            <input className="input" type="number" step="0.5" min="0.1" value={targetTePct} disabled={projectLocked} onChange={(e) => setTargetTePct(Number(e.target.value))} />
          </label>
        </div>

        <div className="mt-3">
          <ProjectStageSelector
            stage={stage}
            onStageChange={setStage}
            onApply={(s, e) => { setStart(s); setEnd(e); }}
            allowOos={false}
            disabled={running || projectLocked}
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
          <button className="btn-primary" onClick={() => void run()} disabled={running || runDisabled}>
            {running ? "Optimizing with ledger engine…" : projectLocked ? "Frozen — optimize locked" : "Optimize & Run"}
          </button>
          <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
            Per-sleeve returns come from the same whole-share accounting engine; final blend is re-simulated.
          </span>
        </div>
        {running && <div className="mt-3"><ProgressBar progress={progress} /></div>}
      </section>

      {result && <AccountingResultPanel result={result} />}
    </div>
  );
}
