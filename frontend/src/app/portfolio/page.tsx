"use client";

import { useEffect, useRef, useState } from "react";
import { apiDelete, apiGet, apiPost, apiPut } from "@/lib/api";
import type { AccountingResult } from "@/lib/accounting";
import { runAccountingJob, type JobProgress } from "@/lib/accounting";
import { DEFAULT_PROJECT_END, DEFAULT_PROJECT_START } from "@/lib/dateSplits";
import type { SavedPortfolio, SavedStrategy } from "@/lib/libraryTypes";
import { AccountingResultPanel } from "../components/AccountingResultPanel";
import { ProgressBar } from "../components/ProgressBar";
import { useProjects, type SplitStage } from "../components/ProjectContext";
import { ProjectStageSelector } from "../components/ProjectStageSelector";

type Sleeve = {
  key: string;
  name: string;
  code: string;
  symbols: string[] | null;
  universe_index: string | null;
  weight: number;
  layer_type: "alpha" | "beta";
};

const newKey = () => Math.random().toString(36).slice(2, 10);

export default function PortfolioPage() {
  const {
    activeProject,
    projects,
    loading: projectsLoading,
    linkArtifact,
    unlinkArtifact,
    refresh: refreshProjects,
  } = useProjects();
  const [stage, setStage] = useState<SplitStage | "custom">("train");
  const [library, setLibrary] = useState<SavedStrategy[]>([]);
  const [portfolios, setPortfolios] = useState<SavedPortfolio[]>([]);
  const [portfoliosLoaded, setPortfoliosLoaded] = useState(false);
  const [portfolioId, setPortfolioId] = useState<string | null>(null);
  const [portfolioName, setPortfolioName] = useState("");
  const [benchmark, setBenchmark] = useState("SPY");
  const [sleeves, setSleeves] = useState<Sleeve[]>([]);
  const projectLocked = Boolean(activeProject && activeProject.status !== "building");
  const frozenPortfolioIds = new Set(
    projects
      .filter((p) => p.status !== "building")
      .flatMap((p) => p.portfolio_ids ?? [])
  );
  const artifactLocked = Boolean(portfolioId && frozenPortfolioIds.has(portfolioId));
  const editLocked = projectLocked || artifactLocked;
  const editLockTitle = projectLocked
    ? "Not allowed: project is frozen — portfolio is read-only"
    : artifactLocked
      ? "Not allowed: this portfolio belongs to a frozen project — read-only"
      : undefined;
  const [start, setStart] = useState(DEFAULT_PROJECT_START);
  const [end, setEnd] = useState(DEFAULT_PROJECT_END);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<AccountingResult | null>(null);
  const [progress, setProgress] = useState<JobProgress | null>(null);
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");

  const refresh = () => {
    apiGet<SavedStrategy[]>("/strategy-library").then(setLibrary).catch(() => setLibrary([]));
    apiGet<SavedPortfolio[]>("/portfolio-library")
      .then(setPortfolios)
      .catch(() => setPortfolios([]))
      .finally(() => setPortfoliosLoaded(true));
  };
  useEffect(() => {
    refresh();
  }, []);

  const loadPortfolio = (id: string) => {
    const p = portfolios.find((x) => x.id === id);
    if (!p) return;
    setPortfolioId(p.id);
    setPortfolioName(p.name);
    setBenchmark(p.benchmark_symbol || "SPY");
    setSleeves(
      p.sleeves.map((s) => ({
        key: newKey(),
        name: s.name,
        code: s.code,
        symbols: s.symbols,
        universe_index: s.universe_index,
        weight: s.weight,
        layer_type: s.layer_type === "beta" ? "beta" : "alpha",
      })),
    );
    setSaveStatus("idle");
  };

  const newPortfolio = () => {
    setPortfolioId(null);
    setPortfolioName("");
    setSleeves([]);
    setSaveStatus("idle");
  };

  const addSleeve = (strategyId: string) => {
    if (editLocked) return;
    const s = library.find((x) => x.id === strategyId);
    if (!s) return;
    setSleeves((prev) => [
      ...prev,
      {
        key: newKey(),
        name: s.name,
        code: s.code,
        symbols: s.symbols,
        universe_index: s.universe_index,
        weight: 1.0,
        layer_type: s.layer_type === "beta" ? "beta" : "alpha",
      },
    ]);
    setSaveStatus("idle");
  };

  const loadedProjectRef = useRef<string | null>(null);

  // On project switch: inherit dates/benchmark and open the linked portfolio (or start a new
  // project portfolio) once libraries are available. Never overrides manual selections later.
  useEffect(() => {
    if (projectsLoading || !portfoliosLoaded || !activeProject) return;
    if (loadedProjectRef.current === activeProject.id) return;
    const project = activeProject;
    loadedProjectRef.current = project.id;
    const timer = setTimeout(() => {
      if (project.splits) {
        if (project.status === "building") {
          setStage("train");
          setStart(project.splits.train.start);
          setEnd(project.splits.train.end);
        } else {
          // Frozen/deployed projects are deploy-only: the only runnable window is the one-time OOS.
          setStage("oos");
          setStart(project.splits.oos.start);
          setEnd(project.splits.oos.end);
        }
      } else {
        if (project.start) setStart(project.start);
        if (project.end) setEnd(project.end);
      }
      if (project.benchmark_symbol) setBenchmark(project.benchmark_symbol);
      const linked = project.portfolio_ids.find((id) => portfolios.some((p) => p.id === id));
      if (linked) loadPortfolio(linked);
      else newPortfolio();
    }, 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectsLoading, portfoliosLoaded, activeProject, portfolios]);

  const oosAvailable =
    stage === "oos" &&
    activeProject?.status === "frozen" &&
    !activeProject.oos_evaluated;
  const runDisabled =
    running ||
    sleeves.length === 0 ||
    editLocked ||
    (projectLocked ? !oosAvailable : stage === "oos");

  const run = async () => {
    if (runDisabled) return;
    if (
      oosAvailable &&
      activeProject &&
      typeof window !== "undefined" &&
      !window.confirm(
        `Run the one-time out-of-sample Portfolio test for frozen project "${activeProject.name}" (${start} → ${end})? ` +
        "Uses the saved fixed layer weights (Risk & Optimization is ignored/skipped for this OOS route). " +
        "A successful run records the result permanently, locks the project forever, and no further OOS or optimization run is allowed."
      )
    ) {
      return;
    }
    setRunning(true);
    setResult(null);
    setProgress(null);
    try {
      const res = await runAccountingJob(
        "/accounting/portfolio/start",
        {
          sleeves: sleeves.map((s) => ({
            name: s.name,
            code: s.code,
            symbols: s.symbols,
            universe_index: s.universe_index,
            weight: s.weight,
          })),
          start,
          end,
          project_id: activeProject?.id ?? null,
          split_stage: activeProject && stage !== "custom" ? stage : null,
        },
        setProgress,
      );
      setResult(res);
      if (activeProject && stage === "oos") {
        try { await refreshProjects(); } catch { /* refresh is best-effort */ }
      }
    } finally {
      setProgress(null);
      setRunning(false);
    }
  };

  const save = async () => {
    if (editLocked) return;
    if (!portfolioName.trim()) {
      setSaveStatus("error");
      return;
    }
    setSaveStatus("saving");
    try {
      const body = {
        name: portfolioName.trim(),
        benchmark_symbol: benchmark || "SPY",
        compare_benchmark_symbols: [],
        sleeves: sleeves.map((s) => ({
          name: s.name,
          code: s.code,
          symbols: s.symbols,
          universe_index: s.universe_index,
          weight: s.weight,
          layer_type: s.layer_type,
        })),
      };
      const saved = portfolioId
        ? await apiPut<SavedPortfolio>(`/portfolio-library/${portfolioId}`, body)
        : await apiPost<SavedPortfolio>("/portfolio-library", body);
      setPortfolioId(saved.id);
      setSaveStatus("saved");
      if (activeProject && saved.id) {
        try {
          await linkArtifact("portfolio_ids", saved.id);
        } catch {
          // Linking is best-effort; the portfolio itself is saved.
        }
      }
      refresh();
    } catch {
      setSaveStatus("error");
    }
  };

  const deletePortfolio = async () => {
    if (!portfolioId || editLocked) return;
    try {
      await apiDelete(`/portfolio-library/${portfolioId}`);
      if (activeProject?.portfolio_ids.includes(portfolioId)) {
        try {
          await unlinkArtifact("portfolio_ids", portfolioId);
        } catch {
          // Keep deletion successful even if project link cleanup fails.
        }
      }
      newPortfolio();
      refresh();
    } catch {
      setSaveStatus("error");
    }
  };

  const projectStrategies = activeProject
    ? library.filter((s) => activeProject.strategy_ids.includes(s.id))
    : [];

  const addProjectStrategies = () => {
    if (!activeProject || editLocked) return;
    const missing = projectStrategies.filter(
      (s) => !sleeves.some((x) => x.name === s.name && x.code === s.code)
    );
    if (missing.length === 0) return;
    setSleeves((prev) => [
      ...prev,
      ...missing.map((s) => ({
        key: newKey(),
        name: s.name,
        code: s.code,
        symbols: s.symbols,
        universe_index: s.universe_index,
        weight: 1.0,
        layer_type: (s.layer_type === "beta" ? "beta" : "alpha") as "alpha" | "beta",
      })),
    ]);
    setSaveStatus("idle");
  };

  const totalWeight = sleeves.reduce((acc, s) => acc + s.weight, 0);

  return (
    <div className="flex flex-col gap-4">
      <div className="panel p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h1 className="text-sm font-semibold tracking-tight">Portfolio &amp; Layers</h1>
            <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
              Choose how to layer the project&apos;s alpha funds and single beta fund with allocation weights.
              Execution/cash/leverage defaults live on the Settings page.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              className="input w-52"
              value={portfolioId ?? ""}
              disabled={projectLocked}
              onChange={(e) => loadPortfolio(e.target.value)}
            >
              <option value="">Load saved portfolio…</option>
              {portfolios.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
            <button
              className="rounded px-2 py-1 text-[11px]"
              style={{ background: "var(--panel-raised)" }}
              onClick={newPortfolio}
              disabled={projectLocked}
              title={projectLocked ? "Not allowed: project is frozen — portfolio is read-only" : undefined}
            >
              New
            </button>
            <input
              className="input w-44"
              placeholder="Portfolio name"
              value={portfolioName}
              disabled={editLocked}
              title={editLockTitle}
              onChange={(e) => { setPortfolioName(e.target.value); setSaveStatus("idle"); }}
            />
            <button
              className="rounded px-2 py-1 text-[11px]"
              style={{ background: "var(--panel-raised)" }}
              onClick={() => void save()}
              disabled={editLocked}
              title={editLockTitle}
            >
              {saveStatus === "saving" ? "Saving…" : saveStatus === "saved" ? "Saved" : saveStatus === "error" ? "Save failed" : "Save"}
            </button>
            {portfolioId && (
              <button
                className="rounded px-2 py-1 text-[11px]"
                style={{ background: "var(--panel-raised)", color: "var(--status-critical)" }}
                onClick={() => void deletePortfolio()}
                disabled={editLocked}
                title={editLockTitle}
              >
                Delete
              </button>
            )}
          </div>
        </div>
      </div>

      <section className="panel p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="panel-label">Sleeves ({sleeves.length}) · total allocation {totalWeight.toFixed(2)}x</div>
          <div className="flex flex-wrap items-center gap-2">
            {projectStrategies.length > 0 && (
              <button
                className="rounded px-2 py-1 text-[11px]"
                style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
                onClick={addProjectStrategies}
                disabled={editLocked}
                title={editLocked ? editLockTitle : `Add strategies linked to ${activeProject?.name ?? "the active project"}`}
              >
                + Add project strategies ({projectStrategies.length})
              </button>
            )}
            <select
              className="input w-64"
              value=""
              disabled={editLocked}
              title={editLockTitle}
              onChange={(e) => { if (e.target.value) addSleeve(e.target.value); }}
            >
              <option value="">+ Add fund from library…</option>
              {library.map((s) => (
                <option key={s.id} value={s.id}>{s.name} · {s.layer_type || "alpha"}</option>
              ))}
            </select>
          </div>
        </div>

        {sleeves.length === 0 ? (
          <p className="mt-3 text-[12px]" style={{ color: "var(--text-muted)" }}>
            No sleeves yet. Add saved strategies from the Strategy Console library (or load a saved portfolio).
          </p>
        ) : (
          <div className="mt-3 flex flex-col gap-2">
            {sleeves.map((s, idx) => (
              <div key={s.key} className="flex flex-wrap items-center gap-3 rounded border px-3 py-2" style={{ borderColor: "var(--border)" }}>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 text-[12px] font-medium">
                    <span>{s.name}</span>
                    <span
                      className="rounded px-1.5 py-0.5 text-[9px] font-semibold uppercase"
                      style={{
                        background: "var(--panel-raised)",
                        color: s.layer_type === "beta" ? "var(--series-2)" : "var(--series-1)",
                      }}
                    >
                      {s.layer_type}
                    </span>
                  </div>
                  <div className="truncate text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                    {s.universe_index ? `Index: ${s.universe_index}` : (s.symbols ?? []).join(", ")}
                  </div>
                </div>
                <label className="flex items-center gap-2 text-[11px]">
                  <span style={{ color: "var(--text-muted)" }}>Allocation</span>
                  <input
                    type="range"
                    min={0}
                    max={2}
                    step={0.05}
                    value={s.weight}
                    disabled={editLocked}
                    title={editLockTitle}
                    onChange={(e) => {
                      if (editLocked) return;
                      const w = Number(e.target.value);
                      setSleeves((prev) => prev.map((x, i) => (i === idx ? { ...x, weight: w } : x)));
                      setSaveStatus("idle");
                    }}
                  />
                  <input
                    className="input w-20"
                    type="number"
                    step="0.05"
                    value={s.weight}
                    disabled={editLocked}
                    title={editLockTitle}
                    onChange={(e) => {
                      if (editLocked) return;
                      const w = Number(e.target.value) || 0;
                      setSleeves((prev) => prev.map((x, i) => (i === idx ? { ...x, weight: w } : x)));
                      setSaveStatus("idle");
                    }}
                  />
                </label>
                <button
                  className="text-[11px]"
                  style={{ color: "var(--status-critical)" }}
                  disabled={editLocked}
                  title={editLockTitle}
                  onClick={() => setSleeves((prev) => prev.filter((_, i) => i !== idx))}
                >
                  Remove
                </button>
              </div>
            ))}
          </div>
        )}

        {editLocked && (
          <div className="mt-3 rounded border px-3 py-2 text-[11.5px]" style={{ borderColor: "var(--status-warning, #c98500)", color: "var(--text-secondary)" }}>
            <b style={{ color: "var(--status-warning, #c98500)" }}>{projectLocked ? `Project ${activeProject?.status}` : "Frozen project artifact"}</b> — layered portfolio is locked.
            {!projectLocked
              ? " This portfolio belongs to a frozen project and is read-only."
              : activeProject?.status === "frozen" && !activeProject?.oos_evaluated
                ? " Run the one-time OOS window below with the saved fixed layer weights (risk optimization is ignored for this route). " +
                  "If a Validation optimization was recorded, the walk-forward OOS Optimization is also available in Risk & Optimization — whichever one-time OOS route runs first locks the project forever."
                : activeProject?.status === "frozen"
                  ? " OOS test already evaluated once — the project is frozen forever. Live deployment is under construction."
                  : " Deployed and immutable — live deployment is under construction; manage in Live Paper."}
          </div>
        )}

        <div className="mt-3 flex flex-col gap-3 border-t pt-3" style={{ borderColor: "var(--border)" }}>
          <ProjectStageSelector
            stage={stage}
            onStageChange={setStage}
            onApply={(s, e) => { setStart(s); setEnd(e); }}
            disabled={running || editLocked}
          />
          <div className="flex flex-wrap items-end gap-3">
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
            <button
              className="btn-primary"
              onClick={() => void run()}
              disabled={runDisabled}
              title={
                editLocked
                  ? editLockTitle
                  : stage === "oos" && !projectLocked
                    ? "Not allowed: OOS is unlocked only after the project is frozen"
                    : undefined
              }
            >
              {running
                ? "Running ledger portfolio…"
                : projectLocked
                  ? activeProject?.status === "frozen" && !activeProject?.oos_evaluated
                    ? "Run one-time OOS Portfolio"
                    : "Frozen — no runs available"
                  : "Run Portfolio Backtest"}
            </button>
          </div>
          {!projectLocked && (
            <p className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
              Train/Validation only while building. After layering the full portfolio, freeze the project in Project Home;
              then this page can run the one-time fixed-weights OOS test (skipping risk optimization). OOS data stays locked everywhere until that one-time OOS run completes.
            </p>
          )}
        </div>
        {running && <div className="mt-3"><ProgressBar progress={progress} /></div>}
      </section>

      {result && <AccountingResultPanel result={result} />}
    </div>
  );
}
