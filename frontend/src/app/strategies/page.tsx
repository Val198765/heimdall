"use client";

import { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, apiPut } from "@/lib/api";
import type { AccountingResult } from "@/lib/accounting";
import { DEFAULT_PROJECT_END, DEFAULT_PROJECT_START } from "@/lib/dateSplits";
import type { SavedStrategy } from "@/lib/libraryTypes";
import { runAccountingJob, type JobProgress } from "@/lib/accounting";
import { AccountingResultPanel } from "../components/AccountingResultPanel";
import { CodeEditor } from "../components/CodeEditor";
import { ProgressBar } from "../components/ProgressBar";
import { useProjects, type SplitStage } from "../components/ProjectContext";
import { ProjectStageSelector } from "../components/ProjectStageSelector";
import { SymbolTypeahead } from "../components/SymbolTypeahead";
import { UniversePicker } from "../components/UniversePicker";

const DEFAULT_CODE = `# on_rebalance receives every day's snapshot (bars with history up to and
# including that date) and returns target weights. Backtests always use whole
# shares, real dividends/splits, auction fills and ledger accounting.
# Costs, cash floor and leverage come from the Settings page.

def on_rebalance(snapshot):
    symbols = sorted(snapshot.bars.keys())
    if not symbols:
        return {}
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
`;

export default function StrategiesPage() {
  const {
    activeProject,
    projects,
    loading: projectsLoading,
    linkArtifact,
    unlinkArtifact,
  } = useProjects();
  const [stage, setStage] = useState<SplitStage | "custom">("train");
  const [code, setCode] = useState(DEFAULT_CODE);
  const [strategyName, setStrategyName] = useState("");
  const [layerType, setLayerType] = useState<"alpha" | "beta">("alpha");
  const [strategyId, setStrategyId] = useState<string | null>(null);
  const projectLocked = Boolean(activeProject && activeProject.status !== "building");
  const frozenStrategyIds = new Set(
    projects
      .filter((p) => p.status !== "building")
      .flatMap((p) => p.strategy_ids ?? [])
  );
  const artifactLocked = Boolean(strategyId && frozenStrategyIds.has(strategyId));
  const editLocked = projectLocked || artifactLocked;
  const [library, setLibrary] = useState<SavedStrategy[]>([]);
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");

  const [universeMode, setUniverseMode] = useState<"symbols" | "index">("index");
  const [symbols, setSymbols] = useState("");
  const [universeIndex, setUniverseIndex] = useState("S&P TSX 60");
  const [start, setStart] = useState(DEFAULT_PROJECT_START);
  const [end, setEnd] = useState(DEFAULT_PROJECT_END);

  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<AccountingResult | null>(null);
  const [progress, setProgress] = useState<JobProgress | null>(null);

  const refreshLibrary = () => {
    apiGet<SavedStrategy[]>("/strategy-library").then(setLibrary).catch(() => setLibrary([]));
  };
  useEffect(() => {
    refreshLibrary();
  }, []);

  const loadStrategy = (id: string) => {
    const s = library.find((x) => x.id === id);
    if (!s) return;
    setStrategyId(s.id);
    setStrategyName(s.name);
    setCode(s.code);
    setLayerType(s.layer_type === "beta" ? "beta" : "alpha");
    if (s.universe_index) {
      setUniverseMode("index");
      setUniverseIndex(s.universe_index);
    } else {
      setUniverseMode("symbols");
      setSymbols((s.symbols ?? []).join(","));
    }
    setSaveStatus("idle");
  };

  const newStrategy = () => {
    if (projectLocked) return;
    setStrategyId(null);
    setStrategyName("");
    setCode(DEFAULT_CODE);
    setLayerType("alpha");
    setSaveStatus("idle");
  };

  const projectId = activeProject?.id ?? null;

  // Project context carries the default dates/universe into this step.
  useEffect(() => {
    if (projectsLoading || !activeProject) return;
    const timer = setTimeout(() => {
      if (activeProject.splits?.train) {
        setStage("train");
        setStart(activeProject.splits.train.start);
        setEnd(activeProject.splits.train.end);
      } else {
        if (activeProject.start) setStart(activeProject.start);
        if (activeProject.end) setEnd(activeProject.end);
      }
      if (activeProject.universe_index) {
        setUniverseMode("index");
        setUniverseIndex(activeProject.universe_index);
      }
    }, 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectsLoading, projectId]);

  // When a project is opened, load its first linked strategy so the workflow resumes cleanly.
  useEffect(() => {
    if (projectsLoading || !activeProject || library.length === 0) return;
    if (strategyId && library.some((s) => s.id === strategyId)) return;
    const linkedId = activeProject.strategy_ids.find((id) => library.some((s) => s.id === id));
    if (!linkedId) return;
    const timer = setTimeout(() => loadStrategy(linkedId), 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectsLoading, projectId, library.length]);

  const runDisabled = editLocked || stage === "oos";

  const runBacktest = async () => {
    if (runDisabled) return;
    setRunning(true);
    setResult(null);
    setProgress(null);
    try {
      const res = await runAccountingJob(
        "/accounting/backtest/start",
        {
          code,
          symbols: universeMode === "symbols" ? symbols.split(",").map((s) => s.trim()).filter(Boolean) : null,
          universe_index: universeMode === "index" ? universeIndex : null,
          start,
          end,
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

  const saveStrategy = async () => {
    if (editLocked) return;
    if (!strategyName.trim()) {
      setSaveStatus("error");
      return;
    }
    setSaveStatus("saving");
    try {
      const body = {
        name: strategyName.trim(),
        code,
        symbols: universeMode === "symbols" ? symbols.split(",").map((s) => s.trim()).filter(Boolean) : null,
        universe_index: universeMode === "index" ? universeIndex : null,
        layer_type: layerType,
      };
      const saved = strategyId
        ? await apiPut<SavedStrategy>(`/strategy-library/${strategyId}`, body)
        : await apiPost<SavedStrategy>("/strategy-library", body);
      setStrategyId(saved.id);
      setSaveStatus("saved");
      if (activeProject && saved.id) {
        try {
          await linkArtifact("strategy_ids", saved.id);
        } catch {
          // Linking to the project is a convenience; saving the strategy itself succeeded.
        }
      }
      refreshLibrary();
    } catch {
      setSaveStatus("error");
    }
  };

  const deleteStrategy = async () => {
    if (!strategyId || editLocked) return;
    try {
      await apiDelete(`/strategy-library/${strategyId}`);
      if (activeProject?.strategy_ids.includes(strategyId)) {
        try {
          await unlinkArtifact("strategy_ids", strategyId);
        } catch {
          // Keep deletion successful even if project link cleanup fails.
        }
      }
      newStrategy();
      refreshLibrary();
    } catch {
      setSaveStatus("error");
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="panel p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h1 className="text-sm font-semibold tracking-tight">Strategy Console</h1>
            <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
              Ledger-backed backtests (whole shares, dividends/splits, auction fills). Execution,
              cash and leverage defaults live on the Settings page.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              className="input w-52"
              value={strategyId ?? ""}
              onChange={(e) => loadStrategy(e.target.value)}
            >
              <option value="">Load saved strategy…</option>
              {library.map((s) => (
                <option key={s.id} value={s.id}>{s.name} · {s.layer_type || "alpha"}</option>
              ))}
            </select>
            <button
              className="rounded px-2 py-1 text-[11px]"
              style={{ background: "var(--panel-raised)" }}
              onClick={newStrategy}
              disabled={projectLocked}
              title={projectLocked ? "Not allowed: project is frozen — strategies cannot be edited" : undefined}
            >
              New
            </button>
            <input
              className="input w-44"
              placeholder="Strategy name"
              value={strategyName}
              disabled={editLocked}
              title={editLocked ? "Locked: project is frozen — strategies cannot be edited" : undefined}
              onChange={(e) => { setStrategyName(e.target.value); setSaveStatus("idle"); }}
            />
            <select
              className="input w-32"
              value={layerType}
              disabled={editLocked}
              onChange={(e) => { setLayerType(e.target.value as "alpha" | "beta"); setSaveStatus("idle"); }}
              title={editLocked ? "Locked: project is frozen — strategies cannot be edited" : "Alpha funds are active sleeves; Beta is the single market/passive core fund"}
            >
              <option value="alpha">Alpha fund</option>
              <option value="beta">Beta fund</option>
            </select>
            <button
              className="rounded px-2 py-1 text-[11px]"
              style={{ background: "var(--panel-raised)" }}
              onClick={() => void saveStrategy()}
              disabled={editLocked}
              title={editLocked ? "Not allowed: project is frozen — strategies cannot be edited or saved" : undefined}
            >
              {saveStatus === "saving" ? "Saving…" : saveStatus === "saved" ? "Saved" : saveStatus === "error" ? "Save failed" : "Save"}
            </button>
            {strategyId && (
              <button
                className="rounded px-2 py-1 text-[11px]"
                style={{ background: "var(--panel-raised)", color: "var(--status-critical)" }}
                onClick={() => void deleteStrategy()}
                disabled={editLocked}
                title={editLocked ? "Not allowed: project is frozen — strategies cannot be deleted" : undefined}
              >
                Delete
              </button>
            )}
          </div>
        </div>
      </div>

      {(projectLocked || artifactLocked) && (
        <div className="rounded border px-3 py-2 text-[11.5px]" style={{ borderColor: "var(--status-warning, #c98500)", color: "var(--text-secondary)" }}>
          <b style={{ color: "var(--status-warning, #c98500)" }}>
            {projectLocked ? `Project ${activeProject?.status}` : "Frozen project artifact"}
          </b>{" "}— strategies are read-only and cannot be edited or saved.
          OOS data stays locked in research/strategies until the project&apos;s one-time OOS test is recorded; strategy runs are disabled here.
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <section className="panel p-3 xl:col-span-2">
          <div className="panel-label mb-2" title={editLocked ? "Locked: project is frozen or this strategy belongs to a frozen project — strategy code is read-only" : undefined}>Strategy code</div>
          <CodeEditor value={code} onChange={setCode} height={360} readOnly={editLocked} />
        </section>

        <section className="panel p-3">
          <div className="panel-label mb-2">Run</div>
          <div className="flex flex-col gap-3">
            <label className="block">
              <span className="panel-label mb-1 block">Universe</span>
              <select
                className="input"
                value={universeMode}
                disabled={editLocked}
                title={editLocked ? "Locked: project is frozen — strategy fields cannot be edited" : undefined}
                onChange={(e) => setUniverseMode(e.target.value as "symbols" | "index")}
              >
                <option value="index">Point-in-time index universe (whole index + benchmark)</option>
                <option value="symbols">Fixed symbols (advanced / custom)</option>
              </select>
            </label>
            {universeMode === "symbols" ? (
              <label className="block">
                <span className="panel-label mb-1 block">Symbols (advanced / custom list)</span>
                <SymbolTypeahead value={symbols} onChange={setSymbols} disabled={editLocked} />
                <span className="mt-1 block text-[10px] leading-snug" style={{ color: "var(--text-muted)" }}>
                  Usually leave this on the point-in-time index universe. Fixed tickers are for
                  custom use cases or names embedded in strategy code, not the default workflow.
                </span>
              </label>
            ) : (
              <label className="block">
                <span className="panel-label mb-1 block">Index / benchmark</span>
                <div title={editLocked ? "Locked: project is frozen — strategy fields cannot be edited" : undefined}>
                  <UniversePicker value={universeIndex} onChange={setUniverseIndex} disabled={editLocked} />
                </div>
                <span className="mt-1 block text-[10px] leading-snug" style={{ color: "var(--text-muted)" }}>
                  Runs over the whole point-in-time index universe and automatically compares
                  performance against the index&apos;s price/total-return series.
                </span>
              </label>
            )}
            <ProjectStageSelector
              stage={stage}
              onStageChange={setStage}
              onApply={(s, e) => { setStart(s); setEnd(e); }}
              allowOos={false}
              disabled={running || editLocked}
            />
            <div className="grid grid-cols-2 gap-2">
              <label className="block">
                <span className="panel-label mb-1 block">Start</span>
                <input
                  type="date"
                  className="input"
                  value={start}
                  disabled={editLocked}
                  title={editLocked ? "Locked: project is frozen — strategy fields cannot be edited" : undefined}
                  onChange={(e) => { setStart(e.target.value); setStage("custom"); }}
                />
              </label>
              <label className="block">
                <span className="panel-label mb-1 block">End</span>
                <input
                  type="date"
                  className="input"
                  value={end}
                  disabled={editLocked}
                  title={editLocked ? "Locked: project is frozen — strategy fields cannot be edited" : undefined}
                  onChange={(e) => { setEnd(e.target.value); setStage("custom"); }}
                />
              </label>
            </div>
            <button
              className="btn-primary"
              onClick={() => void runBacktest()}
              disabled={running || runDisabled}
              title={editLocked ? "Not allowed: project is frozen or this strategy belongs to a frozen project — strategy runs are disabled" : undefined}
            >
              {running ? "Running ledger backtest…" : editLocked ? "Locked — runs disabled" : "Run Backtest"}
            </button>
            {running && <ProgressBar progress={progress} />}
            <p className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
              Historical lookback comes from <code>WARMUP_DAYS</code> (or the date range). Code can
              also declare <code>STRATEGY_SETTINGS = &#123;&quot;max_gross_leverage&quot;: 1.2, ...&#125;</code> to
              override Settings for this strategy only without changing the global Settings page.
            </p>
          </div>
        </section>
      </div>

      {result && <AccountingResultPanel result={result} />}
    </div>
  );
}
