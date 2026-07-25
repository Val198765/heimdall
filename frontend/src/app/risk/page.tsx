"use client";

import { useState } from "react";
import { apiPost } from "@/lib/api";
import { FrontierChart, type FrontierPoint } from "../components/FrontierChart";
import { PerformanceChart } from "../components/PerformanceChart";
import { StatTile } from "../components/StatTile";

const SLEEVE_COLORS = ["#3987e5", "#199e70", "#c98500", "#d55181"];

const RISK_PROFILES = [
  { label: "Conservative", risk_aversion: 20 },
  { label: "Moderate", risk_aversion: 5 },
  { label: "Aggressive", risk_aversion: 1 },
];

type Sleeve = {
  id: string;
  name: string;
  symbols: string;
  code: string;
  minWeight: number;
  maxWeight: number;
};

const DEFAULT_SLEEVES: Sleeve[] = [
  {
    id: "1",
    name: "Mega-cap tech EW",
    symbols: "AAPL,MSFT",
    code: `def on_rebalance(snapshot):
    s = list(snapshot.bars.keys())
    w = 1.0 / len(s)
    return {x: w for x in s}
`,
    minWeight: 0,
    maxWeight: 1,
  },
  {
    id: "2",
    name: "AAPL only",
    symbols: "AAPL",
    code: `def on_rebalance(snapshot):
    return {"AAPL": 1.0}
`,
    minWeight: 0,
    maxWeight: 1,
  },
];

type Metrics = {
  information_ratio: number | null;
  tracking_error: number | null;
  active_return_annualized: number | null;
  hit_rate: number | null;
  max_drawdown: number | null;
  sharpe: number | null;
};

type OptimizeResponse = {
  ok: boolean;
  weights: Record<string, number>;
  expected_return_annualized: number;
  volatility_annualized: number;
  series: { date: string; blended_cum_return: number; benchmark_cum_return: number }[];
  metrics: Metrics | null;
  frontier: FrontierPoint[];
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

export default function RiskPage() {
  const [sleeves, setSleeves] = useState<Sleeve[]>(DEFAULT_SLEEVES);
  const [benchmark, setBenchmark] = useState("SPY");
  const [start, setStart] = useState("2024-08-01");
  const [end, setEnd] = useState("2024-09-15");
  const [maxGross, setMaxGross] = useState(1.0);
  const [riskAversion, setRiskAversion] = useState(5);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<OptimizeResponse | null>(null);

  const updateSleeve = (id: string, patch: Partial<Sleeve>) => {
    setSleeves((prev) => prev.map((s) => (s.id === id ? { ...s, ...patch } : s)));
  };

  const run = async () => {
    setRunning(true);
    try {
      const res = await apiPost<OptimizeResponse>("/risk/optimize", {
        sleeves: sleeves.map((s) => ({
          name: s.name,
          code: s.code,
          symbols: s.symbols.split(",").map((x) => x.trim()).filter(Boolean),
          min_weight: s.minWeight,
          max_weight: s.maxWeight,
        })),
        benchmark_symbol: benchmark,
        start,
        end,
        max_gross_leverage: maxGross,
        risk_aversion: riskAversion,
      });
      setResult(res);
    } catch (e) {
      setResult({
        ok: false,
        weights: {},
        expected_return_annualized: 0,
        volatility_annualized: 0,
        series: [],
        metrics: null,
        frontier: [],
        error: String(e),
      });
    } finally {
      setRunning(false);
    }
  };

  const selectedFrontierPoint =
    result?.ok
      ? {
          risk_aversion: riskAversion,
          expected_return_annualized: result.expected_return_annualized,
          volatility_annualized: result.volatility_annualized,
        }
      : null;

  const performanceSeries =
    result?.ok
      ? result.series.map((p) => ({
          date: p.date,
          portfolio_cum_return: p.blended_cum_return,
          benchmark_cum_return: p.benchmark_cum_return,
        }))
      : [];

  return (
    <div>
      <div className="mb-4 flex items-baseline justify-between">
        <h1 className="text-sm font-semibold tracking-tight">Risk &amp; Optimization</h1>
        <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
          Mean-variance allocation across sleeves, bounded by weight limits and gross leverage.
        </p>
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div className="panel p-4">
          <div className="panel-label mb-3">Sleeves &amp; Bounds</div>
          <div className="grid gap-3">
            {sleeves.map((sleeve, i) => (
              <div
                key={sleeve.id}
                className="grid grid-cols-[1fr_80px_80px] items-center gap-3 border-t pt-3 first:border-t-0 first:pt-0"
                style={{ borderColor: "var(--gridline)" }}
              >
                <div className="grid gap-1.5">
                  <div className="flex items-center gap-1.5 text-[12px] font-medium" style={{ color: SLEEVE_COLORS[i % SLEEVE_COLORS.length] }}>
                    <span className="inline-block h-2 w-2 rounded-full" style={{ background: SLEEVE_COLORS[i % SLEEVE_COLORS.length] }} />
                    {sleeve.name}
                  </div>
                  <input
                    className="input"
                    value={sleeve.symbols}
                    onChange={(e) => updateSleeve(sleeve.id, { symbols: e.target.value })}
                    placeholder="Symbols, comma separated"
                  />
                  {result?.ok && (
                    <WeightMeter
                      value={result.weights[sleeve.name] ?? 0}
                      max={sleeve.maxWeight}
                      color={SLEEVE_COLORS[i % SLEEVE_COLORS.length]}
                    />
                  )}
                </div>
                <label className="block">
                  <span className="panel-label mb-1 block">Min</span>
                  <input
                    type="number"
                    step="0.05"
                    className="input"
                    value={sleeve.minWeight}
                    onChange={(e) => updateSleeve(sleeve.id, { minWeight: parseFloat(e.target.value) || 0 })}
                  />
                </label>
                <label className="block">
                  <span className="panel-label mb-1 block">Max</span>
                  <input
                    type="number"
                    step="0.05"
                    className="input"
                    value={sleeve.maxWeight}
                    onChange={(e) => updateSleeve(sleeve.id, { maxWeight: parseFloat(e.target.value) || 0 })}
                  />
                </label>
              </div>
            ))}
          </div>

          <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <div className="panel-label mb-2">Risk Profile</div>
            <div className="flex gap-2">
              {RISK_PROFILES.map((p) => (
                <button
                  key={p.label}
                  onClick={() => setRiskAversion(p.risk_aversion)}
                  className="rounded px-2.5 py-1 text-[11px] font-medium"
                  style={{
                    background: riskAversion === p.risk_aversion ? "var(--series-1)" : "var(--panel-raised)",
                    color: riskAversion === p.risk_aversion ? "var(--plane)" : "var(--text-secondary)",
                  }}
                >
                  {p.label}
                </button>
              ))}
            </div>
            <div className="mt-3 grid grid-cols-3 gap-2">
              <label className="block">
                <span className="panel-label mb-1 block">Risk aversion</span>
                <input
                  type="number"
                  step="0.5"
                  className="input"
                  value={riskAversion}
                  onChange={(e) => setRiskAversion(parseFloat(e.target.value) || 0)}
                />
              </label>
              <label className="block">
                <span className="panel-label mb-1 block">Max gross leverage</span>
                <input
                  type="number"
                  step="0.1"
                  className="input"
                  value={maxGross}
                  onChange={(e) => setMaxGross(parseFloat(e.target.value) || 0)}
                />
              </label>
              <label className="block">
                <span className="panel-label mb-1 block">Benchmark</span>
                <input className="input" value={benchmark} onChange={(e) => setBenchmark(e.target.value)} />
              </label>
            </div>
            <div className="mt-2 grid grid-cols-2 gap-2">
              <label className="block">
                <span className="panel-label mb-1 block">Start</span>
                <input type="date" className="input" value={start} onChange={(e) => setStart(e.target.value)} />
              </label>
              <label className="block">
                <span className="panel-label mb-1 block">End</span>
                <input type="date" className="input" value={end} onChange={(e) => setEnd(e.target.value)} />
              </label>
            </div>
          </div>

          <button onClick={run} disabled={running} className="btn-primary mt-3">
            {running ? "Optimizing…" : "Run optimization"}
          </button>
          {result && !result.ok && (
            <p className="mt-2 whitespace-pre-wrap text-[12px]" style={{ color: "var(--status-critical)" }}>
              {result.error}
            </p>
          )}
        </div>

        <div className="panel p-4">
          <div className="panel-label mb-3">Efficient Frontier (bounds-constrained)</div>
          {result?.ok ? (
            <FrontierChart points={result.frontier} selected={selectedFrontierPoint} />
          ) : (
            <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>Run an optimization to see the frontier.</p>
          )}
        </div>
      </div>

      {result?.ok && (
        <div className="panel mt-4 p-4">
          <div className="panel-label mb-3">Optimized Allocation vs Benchmark</div>
          <PerformanceChart data={performanceSeries} portfolioLabel="Optimized blend" benchmarkLabel={`Benchmark (${benchmark})`} />
        </div>
      )}

      {result?.ok && result.metrics && (
        <div className="panel mt-4 p-4">
          <div className="panel-label mb-4">Ex Post Analytics — Optimized Blend</div>
          <div className="grid grid-cols-3 gap-6 sm:grid-cols-6">
            <StatTile label="Information Ratio" value={num(result.metrics.information_ratio)} />
            <StatTile label="Tracking Error" value={pct(result.metrics.tracking_error)} />
            <StatTile label="Active Return (ann.)" value={pct(result.metrics.active_return_annualized)} />
            <StatTile label="Hit Rate" value={pct(result.metrics.hit_rate)} />
            <StatTile label="Max Drawdown" value={pct(result.metrics.max_drawdown)} tone="bad" />
            <StatTile label="Sharpe" value={num(result.metrics.sharpe)} />
          </div>
        </div>
      )}
    </div>
  );
}

function WeightMeter({ value, max, color }: { value: number; max: number; color: string }) {
  const pctFilled = max > 0 ? Math.min(1, value / max) : 0;
  return (
    <div className="flex items-center gap-2">
      <div className="h-1.5 flex-1 rounded-full" style={{ background: "var(--gridline)" }}>
        <div
          className="h-1.5 rounded-full"
          style={{ width: `${pctFilled * 100}%`, background: color }}
        />
      </div>
      <span className="tabular text-[11px]" style={{ color: "var(--text-secondary)" }}>
        {(value * 100).toFixed(1)}%
      </span>
    </div>
  );
}
