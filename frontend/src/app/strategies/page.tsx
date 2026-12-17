"use client";

import { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, apiPut } from "@/lib/api";
import type { AccountingResult } from "@/lib/accounting";
import { runAccountingJob, type JobProgress } from "@/lib/accounting";
import { AccountingResultPanel } from "../components/AccountingResultPanel";
import { CodeEditor } from "../components/CodeEditor";
import { ProgressBar } from "../components/ProgressBar";
import { SymbolTypeahead } from "../components/SymbolTypeahead";
import { UniversePicker } from "../components/UniversePicker";

type SavedStrategy = {
  id: string;
  name: string;
  code: string;
  symbols: string[] | null;
  universe_index: string | null;
};

type StrategyExample = {
  id: string;
  name: string;
  description: string;
  code: string;
  symbols?: string[] | null;
  universe_index?: string | null;
};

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
  const [code, setCode] = useState(DEFAULT_CODE);
  const [strategyName, setStrategyName] = useState("");
  const [strategyId, setStrategyId] = useState<string | null>(null);
  const [library, setLibrary] = useState<SavedStrategy[]>([]);
  const [examples, setExamples] = useState<StrategyExample[]>([]);
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");

  const [universeMode, setUniverseMode] = useState<"symbols" | "index">("symbols");
  const [symbols, setSymbols] = useState("RY.ca,BMO.ca,CNR.ca");
  const [universeIndex, setUniverseIndex] = useState("S&P TSX 60");
  const [start, setStart] = useState("2025-06-02");
  const [end, setEnd] = useState("2026-12-15");

  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<AccountingResult | null>(null);
  const [progress, setProgress] = useState<JobProgress | null>(null);

  const refreshLibrary = () => {
    apiGet<SavedStrategy[]>("/strategy-library").then(setLibrary).catch(() => setLibrary([]));
  };
  useEffect(() => {
    refreshLibrary();
    apiGet<StrategyExample[]>("/strategy-library/examples").then(setExamples).catch(() => setExamples([]));
  }, []);

  const loadStrategy = (id: string) => {
    const s = library.find((x) => x.id === id);
    if (!s) return;
    setStrategyId(s.id);
    setStrategyName(s.name);
    setCode(s.code);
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
    setStrategyId(null);
    setStrategyName("");
    setCode(DEFAULT_CODE);
    setSaveStatus("idle");
  };

  const loadExample = (exampleId: string) => {
    const ex = examples.find((e) => e.id === exampleId);
    if (!ex) return;
    setStrategyId(null);
    setStrategyName(ex.name);
    setCode(ex.code);
    if (ex.universe_index) {
      setUniverseMode("index");
      setUniverseIndex(ex.universe_index);
    } else if (ex.symbols && ex.symbols.length > 0) {
      setUniverseMode("symbols");
      setSymbols(ex.symbols.join(","));
    }
    setSaveStatus("idle");
  };

  const runBacktest = async () => {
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
      };
      const saved = strategyId
        ? await apiPut<SavedStrategy>(`/strategy-library/${strategyId}`, body)
        : await apiPost<SavedStrategy>("/strategy-library", body);
      setStrategyId(saved.id);
      setSaveStatus("saved");
      refreshLibrary();
    } catch {
      setSaveStatus("error");
    }
  };

  const deleteStrategy = async () => {
    if (!strategyId) return;
    try {
      await apiDelete(`/strategy-library/${strategyId}`);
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
                <option key={s.id} value={s.id}>{s.name}</option>
              ))}
            </select>
            <select
              className="input w-52"
              value=""
              onChange={(e) => { if (e.target.value) loadExample(e.target.value); }}
            >
              <option value="">Load example…</option>
              {examples.map((ex) => (
                <option key={ex.id} value={ex.id}>{ex.name}</option>
              ))}
            </select>
            <button className="rounded px-2 py-1 text-[11px]" style={{ background: "var(--panel-raised)" }} onClick={newStrategy}>
              New
            </button>
            <input
              className="input w-44"
              placeholder="Strategy name"
              value={strategyName}
              onChange={(e) => { setStrategyName(e.target.value); setSaveStatus("idle"); }}
            />
            <button className="rounded px-2 py-1 text-[11px]" style={{ background: "var(--panel-raised)" }} onClick={() => void saveStrategy()}>
              {saveStatus === "saving" ? "Saving…" : saveStatus === "saved" ? "Saved" : saveStatus === "error" ? "Save failed" : "Save"}
            </button>
            {strategyId && (
              <button className="rounded px-2 py-1 text-[11px]" style={{ background: "var(--panel-raised)", color: "var(--status-critical)" }} onClick={() => void deleteStrategy()}>
                Delete
              </button>
            )}
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <section className="panel p-3 xl:col-span-2">
          <div className="panel-label mb-2">Strategy code</div>
          <CodeEditor value={code} onChange={setCode} height={360} />
        </section>

        <section className="panel p-3">
          <div className="panel-label mb-2">Run</div>
          <div className="flex flex-col gap-3">
            <label className="block">
              <span className="panel-label mb-1 block">Universe</span>
              <select
                className="input"
                value={universeMode}
                onChange={(e) => setUniverseMode(e.target.value as "symbols" | "index")}
              >
                <option value="symbols">Fixed symbol list</option>
                <option value="index">Point-in-time index</option>
              </select>
            </label>
            {universeMode === "symbols" ? (
              <label className="block">
                <span className="panel-label mb-1 block">Symbols</span>
                <SymbolTypeahead value={symbols} onChange={setSymbols} />
              </label>
            ) : (
              <label className="block">
                <span className="panel-label mb-1 block">Index</span>
                <UniversePicker value={universeIndex} onChange={setUniverseIndex} />
              </label>
            )}
            <div className="grid grid-cols-2 gap-2">
              <label className="block">
                <span className="panel-label mb-1 block">Start</span>
                <input type="date" className="input" value={start} onChange={(e) => setStart(e.target.value)} />
              </label>
              <label className="block">
                <span className="panel-label mb-1 block">End</span>
                <input type="date" className="input" value={end} onChange={(e) => setEnd(e.target.value)} />
              </label>
            </div>
            <button className="btn-primary" onClick={() => void runBacktest()} disabled={running}>
              {running ? "Running ledger backtest…" : "Run Backtest"}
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
