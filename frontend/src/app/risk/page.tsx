"use client";

import { useEffect, useState } from "react";
import { apiGet } from "@/lib/api";
import type { AccountingResult } from "@/lib/accounting";
import { runAccountingJob, type JobProgress } from "@/lib/accounting";
import { AccountingResultPanel } from "../components/AccountingResultPanel";
import { ProgressBar } from "../components/ProgressBar";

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
  const [portfolios, setPortfolios] = useState<SavedPortfolio[]>([]);
  const [portfolioId, setPortfolioId] = useState("");
  const [start, setStart] = useState("2025-06-02");
  const [end, setEnd] = useState("2026-12-15");
  const [mode, setMode] = useState<"risk_aversion" | "target_te">("risk_aversion");
  const [riskAversion, setRiskAversion] = useState(5);
  const [targetTePct, setTargetTePct] = useState(10);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<AccountingResult | null>(null);
  const [progress, setProgress] = useState<JobProgress | null>(null);

  useEffect(() => {
    apiGet<SavedPortfolio[]>("/portfolio-library")
      .then((list) => {
        setPortfolios(list);
        if (list.length > 0) setPortfolioId(list[0].id);
      })
      .catch(() => setPortfolios([]));
  }, []);

  const selected = portfolios.find((p) => p.id === portfolioId) ?? null;

  const run = async () => {
    if (!selected) return;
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
          optimize_mode: mode,
          risk_aversion: riskAversion,
          target_tracking_error: targetTePct / 100,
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
          Optimize sleeve allocations using ledger-backed sleeve return histories, then run the
          resulting blend through the same whole-share accounting engine. Leverage bounds and
          execution/cash defaults come from Settings.
        </p>
      </div>

      <section className="panel p-3">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-5">
          <label className="block lg:col-span-2">
            <span className="panel-label mb-1 block">Saved portfolio</span>
            <select className="input" value={portfolioId} onChange={(e) => setPortfolioId(e.target.value)}>
              <option value="">Select a saved portfolio…</option>
              {portfolios.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">Start</span>
            <input type="date" className="input" value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">End</span>
            <input type="date" className="input" value={end} onChange={(e) => setEnd(e.target.value)} />
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">Optimization mode</span>
            <select className="input" value={mode} onChange={(e) => setMode(e.target.value as "risk_aversion" | "target_te")}>
              <option value="risk_aversion">Risk aversion (mean-variance)</option>
              <option value="target_te">Target tracking error</option>
            </select>
          </label>
          {mode === "risk_aversion" ? (
            <label className="block">
              <span className="panel-label mb-1 block">Risk aversion</span>
              <input className="input" type="number" step="0.5" min="0.1" value={riskAversion} onChange={(e) => setRiskAversion(Number(e.target.value))} />
            </label>
          ) : (
            <label className="block">
              <span className="panel-label mb-1 block">Target tracking error (%)</span>
              <input className="input" type="number" step="0.5" min="0.1" value={targetTePct} onChange={(e) => setTargetTePct(Number(e.target.value))} />
            </label>
          )}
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
          <button className="btn-primary" onClick={() => void run()} disabled={running || !selected}>
            {running ? "Optimizing with ledger engine…" : "Optimize & Run"}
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
