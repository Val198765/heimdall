"use client";

import { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, apiPut } from "@/lib/api";
import type { AccountingResult } from "@/lib/accounting";
import { runAccountingJob, type JobProgress } from "@/lib/accounting";
import { AccountingResultPanel } from "../components/AccountingResultPanel";
import { ProgressBar } from "../components/ProgressBar";

type SavedStrategy = {
  id: string;
  name: string;
  code: string;
  symbols: string[] | null;
  universe_index: string | null;
};

type Sleeve = {
  key: string;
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
  compare_benchmark_symbols: string[];
  sleeves: {
    name: string;
    code: string;
    symbols: string[] | null;
    universe_index: string | null;
    weight: number;
    layer_type?: string;
  }[];
};

const newKey = () => Math.random().toString(36).slice(2, 10);

export default function PortfolioPage() {
  const [library, setLibrary] = useState<SavedStrategy[]>([]);
  const [portfolios, setPortfolios] = useState<SavedPortfolio[]>([]);
  const [portfolioId, setPortfolioId] = useState<string | null>(null);
  const [portfolioName, setPortfolioName] = useState("");
  const [benchmark, setBenchmark] = useState("SPY");
  const [sleeves, setSleeves] = useState<Sleeve[]>([]);
  const [start, setStart] = useState("2025-06-02");
  const [end, setEnd] = useState("2026-12-15");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<AccountingResult | null>(null);
  const [progress, setProgress] = useState<JobProgress | null>(null);
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");

  const refresh = () => {
    apiGet<SavedStrategy[]>("/strategy-library").then(setLibrary).catch(() => setLibrary([]));
    apiGet<SavedPortfolio[]>("/portfolio-library").then(setPortfolios).catch(() => setPortfolios([]));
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
      },
    ]);
    setSaveStatus("idle");
  };

  const run = async () => {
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
        },
        setProgress,
      );
      setResult(res);
    } finally {
      setProgress(null);
      setRunning(false);
    }
  };

  const save = async () => {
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
          layer_type: "alpha",
        })),
      };
      const saved = portfolioId
        ? await apiPut<SavedPortfolio>(`/portfolio-library/${portfolioId}`, body)
        : await apiPost<SavedPortfolio>("/portfolio-library", body);
      setPortfolioId(saved.id);
      setSaveStatus("saved");
      refresh();
    } catch {
      setSaveStatus("error");
    }
  };

  const deletePortfolio = async () => {
    if (!portfolioId) return;
    try {
      await apiDelete(`/portfolio-library/${portfolioId}`);
      newPortfolio();
      refresh();
    } catch {
      setSaveStatus("error");
    }
  };

  const totalWeight = sleeves.reduce((acc, s) => acc + s.weight, 0);

  return (
    <div className="flex flex-col gap-4">
      <div className="panel p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h1 className="text-sm font-semibold tracking-tight">Portfolio Builder</h1>
            <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
              Blend saved strategies and run one ledger-backed whole-share portfolio simulation.
              Execution/cash/leverage defaults live on the Settings page.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              className="input w-52"
              value={portfolioId ?? ""}
              onChange={(e) => loadPortfolio(e.target.value)}
            >
              <option value="">Load saved portfolio…</option>
              {portfolios.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
            <button className="rounded px-2 py-1 text-[11px]" style={{ background: "var(--panel-raised)" }} onClick={newPortfolio}>
              New
            </button>
            <input
              className="input w-44"
              placeholder="Portfolio name"
              value={portfolioName}
              onChange={(e) => { setPortfolioName(e.target.value); setSaveStatus("idle"); }}
            />
            <button className="rounded px-2 py-1 text-[11px]" style={{ background: "var(--panel-raised)" }} onClick={() => void save()}>
              {saveStatus === "saving" ? "Saving…" : saveStatus === "saved" ? "Saved" : saveStatus === "error" ? "Save failed" : "Save"}
            </button>
            {portfolioId && (
              <button className="rounded px-2 py-1 text-[11px]" style={{ background: "var(--panel-raised)", color: "var(--status-critical)" }} onClick={() => void deletePortfolio()}>
                Delete
              </button>
            )}
          </div>
        </div>
      </div>

      <section className="panel p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="panel-label">Sleeves ({sleeves.length}) · total allocation {totalWeight.toFixed(2)}x</div>
          <select
            className="input w-64"
            value=""
            onChange={(e) => { if (e.target.value) addSleeve(e.target.value); }}
          >
            <option value="">+ Add strategy from library…</option>
            {library.map((s) => (
              <option key={s.id} value={s.id}>{s.name}</option>
            ))}
          </select>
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
                  <div className="text-[12px] font-medium">{s.name}</div>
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
                    onChange={(e) => {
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
                    onChange={(e) => {
                      const w = Number(e.target.value) || 0;
                      setSleeves((prev) => prev.map((x, i) => (i === idx ? { ...x, weight: w } : x)));
                      setSaveStatus("idle");
                    }}
                  />
                </label>
                <button
                  className="text-[11px]"
                  style={{ color: "var(--status-critical)" }}
                  onClick={() => setSleeves((prev) => prev.filter((_, i) => i !== idx))}
                >
                  Remove
                </button>
              </div>
            ))}
          </div>
        )}

        <div className="mt-3 flex flex-wrap items-end gap-3 border-t pt-3" style={{ borderColor: "var(--border)" }}>
          <label className="block">
            <span className="panel-label mb-1 block">Start</span>
            <input type="date" className="input" value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">End</span>
            <input type="date" className="input" value={end} onChange={(e) => setEnd(e.target.value)} />
          </label>
          <button className="btn-primary" onClick={() => void run()} disabled={running || sleeves.length === 0}>
            {running ? "Running ledger portfolio…" : "Run Portfolio Backtest"}
          </button>
        </div>
        {running && <div className="mt-3"><ProgressBar progress={progress} /></div>}
      </section>

      {result && <AccountingResultPanel result={result} />}
    </div>
  );
}
