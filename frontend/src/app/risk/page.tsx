"use client";

import { useState } from "react";
import { apiPost } from "@/lib/api";
import { FrontierChart, type FrontierPoint } from "../components/FrontierChart";
import { MultiSeriesChart, type NamedSeries } from "../components/MultiSeriesChart";
import { StatTile } from "../components/StatTile";
import { StrategyPicker, type SavedStrategy } from "../components/StrategyPicker";
import { WaterfallChart, type WaterfallItem } from "../components/WaterfallChart";

const SLEEVE_COLORS = ["#3987e5", "#199e70", "#c98500", "#d55181", "#9085e9", "#e66767"];

const RISK_PROFILES = [
  { label: "Conservative", risk_aversion: 20 },
  { label: "Moderate", risk_aversion: 5 },
  { label: "Aggressive", risk_aversion: 1 },
];

type Sleeve = {
  id: string;
  name: string;
  mode: "symbols" | "index";
  symbols: string;
  universeIndex: string;
  code: string;
  minWeight: number;
  maxWeight: number;
};

const DEFAULT_SLEEVES: Sleeve[] = [
  {
    id: "1",
    name: "Mega-cap tech EW",
    mode: "symbols",
    symbols: "AAPL,MSFT",
    universeIndex: "",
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
    mode: "symbols",
    symbols: "AAPL",
    universeIndex: "",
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

type CostTotals = {
  total_commission: number;
  total_slippage: number;
  total_financing: number;
  total_mer: number;
  trading_expense_ratio_annualized: number;
  financing_expense_ratio_annualized: number;
  mer_realized_annualized: number;
  total_expense_ratio_annualized: number;
};

type LeveragePoint = { date: string; nav: number; leverage_ratio: number; revolver_draw: number };

type OptimizeResponse = {
  ok: boolean;
  weights: Record<string, number>;
  expected_return_annualized: number;
  volatility_annualized: number;
  series: { date: string; blended_gross_cum_return: number; blended_net_cum_return: number; benchmark_cum_return: number }[];
  gross_metrics: Metrics | null;
  net_metrics: Metrics | null;
  cost_totals: CostTotals | null;
  leverage_series: LeveragePoint[];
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
function annualize(cumReturn: number, nDays: number): number {
  const years = Math.max(nDays / 252, 1 / 252);
  return Math.pow(1 + cumReturn, 1 / years) - 1;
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

  const removeSleeve = (id: string) => {
    setSleeves((prev) => prev.filter((s) => s.id !== id));
  };

  const toggleLibraryStrategy = (strategy: SavedStrategy) => {
    setSleeves((prev) => {
      const existing = prev.find((s) => s.id === strategy.id);
      if (existing) return prev.filter((s) => s.id !== strategy.id);
      return [
        ...prev,
        {
          id: strategy.id,
          name: strategy.name,
          mode: strategy.universe_index ? "index" : "symbols",
          symbols: (strategy.symbols ?? []).join(","),
          universeIndex: strategy.universe_index ?? "",
          code: strategy.code,
          minWeight: 0,
          maxWeight: 1,
        },
      ];
    });
  };

  const run = async () => {
    setRunning(true);
    try {
      const res = await apiPost<OptimizeResponse>("/risk/optimize", {
        sleeves: sleeves.map((s) => ({
          name: s.name,
          code: s.code,
          symbols: s.mode === "symbols" ? s.symbols.split(",").map((x) => x.trim()).filter(Boolean) : null,
          universe_index: s.mode === "index" ? s.universeIndex : null,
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
        gross_metrics: null,
        net_metrics: null,
        cost_totals: null,
        leverage_series: [],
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

  const chartSeries: NamedSeries[] = result?.ok
    ? [
        {
          name: "Net (after costs)",
          color: "#ffffff",
          points: result.series.map((p) => ({ date: p.date, value: p.blended_net_cum_return })),
        },
        {
          name: "Gross",
          color: "#3987e5",
          points: result.series.map((p) => ({ date: p.date, value: p.blended_gross_cum_return })),
        },
        {
          name: `Benchmark (${benchmark})`,
          color: "#d95926",
          points: result.series.map((p) => ({ date: p.date, value: p.benchmark_cum_return })),
        },
      ]
    : [];

  const waterfallItems: WaterfallItem[] =
    result?.ok && result.cost_totals && result.series.length > 0
      ? (() => {
          const n = result.series.length;
          const grossAnn = annualize(result.series[n - 1].blended_gross_cum_return, n);
          const netAnn = annualize(result.series[n - 1].blended_net_cum_return, n);
          const ct = result.cost_totals;
          const items: WaterfallItem[] = [
            { label: "Gross return (ann.)", value: grossAnn, tone: grossAnn >= 0 ? "good" : "bad" },
            { label: "Trading costs", value: -ct.trading_expense_ratio_annualized, tone: "bad" },
            { label: "Financing", value: -ct.financing_expense_ratio_annualized, tone: "bad" },
            { label: "MER", value: -ct.mer_realized_annualized, tone: "bad" },
            { label: "Net return (ann.)", value: netAnn, tone: netAnn >= 0 ? "good" : "bad" },
          ];
          return items;
        })()
      : [];

  const navDollarSeries: NamedSeries[] = result?.ok
    ? [
        { name: "NAV", color: "#3987e5", points: result.leverage_series.map((p) => ({ date: p.date, value: p.nav })) },
        {
          name: "Revolver drawn",
          color: "#e66767",
          points: result.leverage_series.map((p) => ({ date: p.date, value: p.revolver_draw })),
        },
      ]
    : [];

  return (
    <div>
      <div className="mb-4 flex items-baseline justify-between">
        <h1 className="text-sm font-semibold tracking-tight">Risk &amp; Optimization</h1>
        <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
          Mean-variance allocation across sleeves, bounded by weight limits and gross leverage — net of costs.
        </p>
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div className="panel p-4">
          <div className="panel-label mb-3">Sleeves &amp; Bounds</div>
          <div className="grid gap-3">
            {sleeves.map((sleeve, i) => (
              <div
                key={sleeve.id}
                className="grid grid-cols-[1fr_70px_70px_auto] items-center gap-3 border-t pt-3 first:border-t-0 first:pt-0"
                style={{ borderColor: "var(--gridline)" }}
              >
                <div className="grid gap-1.5">
                  <div className="flex items-center gap-1.5 text-[12px] font-medium" style={{ color: SLEEVE_COLORS[i % SLEEVE_COLORS.length] }}>
                    <span className="inline-block h-2 w-2 rounded-full" style={{ background: SLEEVE_COLORS[i % SLEEVE_COLORS.length] }} />
                    {sleeve.name}
                  </div>
                  {sleeve.mode === "symbols" ? (
                    <input
                      className="input"
                      value={sleeve.symbols}
                      onChange={(e) => updateSleeve(sleeve.id, { symbols: e.target.value })}
                      placeholder="Symbols, comma separated"
                    />
                  ) : (
                    <input
                      className="input"
                      value={sleeve.universeIndex}
                      onChange={(e) => updateSleeve(sleeve.id, { universeIndex: e.target.value })}
                      placeholder="Index universe"
                    />
                  )}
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
                <button onClick={() => removeSleeve(sleeve.id)} className="text-[11px]" style={{ color: "var(--status-critical)" }}>
                  Remove
                </button>
              </div>
            ))}
          </div>

          <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <div className="panel-label mb-2">Add from Strategy Library</div>
            <StrategyPicker selectedIds={sleeves.map((s) => s.id)} onToggle={toggleLibraryStrategy} />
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
          <MultiSeriesChart series={chartSeries} height={200} />
        </div>
      )}

      {result?.ok && (
        <div className="mt-4 grid gap-4 lg:grid-cols-2">
          <div className="panel p-4">
            <div className="panel-label mb-4">Cost Waterfall (annualized)</div>
            <WaterfallChart items={waterfallItems} />
          </div>
          <div className="panel p-4">
            <div className="panel-label mb-3">NAV &amp; Revolver Draw</div>
            <MultiSeriesChart series={navDollarSeries} height={160} valueFormat="dollar" />
          </div>
        </div>
      )}

      {result?.ok && result.gross_metrics && result.net_metrics && (
        <div className="panel mt-4 p-4">
          <div className="panel-label mb-4">Ex Post Analytics — Net of Costs</div>
          <div className="grid grid-cols-3 gap-6 sm:grid-cols-6">
            <StatTile label="Information Ratio" value={num(result.net_metrics.information_ratio)} />
            <StatTile label="Tracking Error" value={pct(result.net_metrics.tracking_error)} />
            <StatTile label="Active Return (ann.)" value={pct(result.net_metrics.active_return_annualized)} />
            <StatTile label="Hit Rate" value={pct(result.net_metrics.hit_rate)} />
            <StatTile label="Max Drawdown" value={pct(result.net_metrics.max_drawdown)} tone="bad" />
            <StatTile label="Sharpe" value={num(result.net_metrics.sharpe)} />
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
