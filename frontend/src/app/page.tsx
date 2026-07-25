"use client";

import { useEffect, useState } from "react";
import { apiPost } from "@/lib/api";
import { PerformanceChart, type PerformancePoint } from "./components/PerformanceChart";
import { StatTile } from "./components/StatTile";

const DEFAULT_CODE = `def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
`;

type Metrics = {
  information_ratio: number | null;
  tracking_error: number | null;
  active_return_annualized: number | null;
  hit_rate: number | null;
  max_drawdown: number | null;
  sharpe: number | null;
  benchmark_sharpe: number | null;
};

type BacktestResponse = {
  ok: boolean;
  series: PerformancePoint[];
  metrics: Metrics | null;
  error: string | null;
};

function pct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}

function num(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined) return "—";
  return v.toFixed(digits);
}

export default function Home() {
  const [result, setResult] = useState<BacktestResponse | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    apiPost<BacktestResponse>("/backtest/run", {
      code: DEFAULT_CODE,
      symbols: ["AAPL", "MSFT"],
      benchmark_symbol: "SPY",
      start: "2024-08-01",
      end: "2025-07-20",
    })
      .then(setResult)
      .catch((e) => setResult({ ok: false, series: [], metrics: null, error: String(e) }))
      .finally(() => setLoading(false));
  }, []);

  const m = result?.metrics;

  return (
    <div className="grid gap-4">
      <div className="grid grid-cols-4 gap-4">
        <div className="panel col-span-4 p-4 lg:col-span-3">
          <div className="mb-3 flex items-center justify-between">
            <div className="panel-label">Alpha vs Beta — Cumulative Return</div>
            {loading && <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>loading…</span>}
          </div>
          {result && !result.ok && (
            <p className="text-sm" style={{ color: "var(--status-critical)" }}>
              {result.error}
            </p>
          )}
          {result && result.ok && (
            <PerformanceChart data={result.series} portfolioLabel="Alpha (AAPL/MSFT equal-weight)" benchmarkLabel="Beta (SPY)" />
          )}
        </div>

        <div className="panel col-span-4 p-4 lg:col-span-1">
          <div className="panel-label mb-3">Layers</div>
          <div className="mb-4">
            <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold" style={{ color: "var(--series-1)" }}>
              <span className="inline-block h-2 w-2 rounded-full" style={{ background: "var(--series-1)" }} />
              ALPHA
            </div>
            <p className="text-[12px]" style={{ color: "var(--text-secondary)" }}>
              Custom strategies computed against the shared strategy interface.
            </p>
          </div>
          <div>
            <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold" style={{ color: "var(--series-2)" }}>
              <span className="inline-block h-2 w-2 rounded-full" style={{ background: "var(--series-2)" }} />
              BETA
            </div>
            <p className="text-[12px]" style={{ color: "var(--text-secondary)" }}>
              Broad market index exposure. Every alpha stream is measured against this.
            </p>
          </div>
        </div>
      </div>

      <div className="panel p-4">
        <div className="panel-label mb-4">Ex Post Analytics</div>
        <div className="grid grid-cols-3 gap-6 sm:grid-cols-6">
          <StatTile label="Information Ratio" value={num(m?.information_ratio)} tone={
            m?.information_ratio && m.information_ratio > 0 ? "good" : m?.information_ratio ? "bad" : "neutral"
          } />
          <StatTile label="Tracking Error" value={pct(m?.tracking_error)} />
          <StatTile label="Active Return (ann.)" value={pct(m?.active_return_annualized)} tone={
            m?.active_return_annualized && m.active_return_annualized > 0 ? "good" : m?.active_return_annualized ? "bad" : "neutral"
          } />
          <StatTile label="Hit Rate" value={pct(m?.hit_rate)} />
          <StatTile label="Max Drawdown" value={pct(m?.max_drawdown)} tone="bad" />
          <StatTile label="Sharpe" value={num(m?.sharpe)} />
        </div>
      </div>
    </div>
  );
}
