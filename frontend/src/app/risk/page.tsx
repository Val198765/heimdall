"use client";

import { useState } from "react";
import { apiPost } from "@/lib/api";
import { FrontierChart, type FrontierPoint } from "../components/FrontierChart";
import { MultiSeriesChart, type NamedSeries } from "../components/MultiSeriesChart";
import { StatTile } from "../components/StatTile";
import { StrategyPicker, type SavedStrategy } from "../components/StrategyPicker";
import { SymbolTypeahead } from "../components/SymbolTypeahead";
import { UniversePicker } from "../components/UniversePicker";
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
  viewReturn: string;
  viewConfidence: number;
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
    viewReturn: "",
    viewConfidence: 0.5,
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
    viewReturn: "",
    viewConfidence: 0.5,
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

type SleeveFundamentalLaw = {
  information_coefficient: number | null;
  breadth: number | null;
  effective_breadth: number | null;
  implied_information_ratio: number | null;
};

type StressTestResult = {
  scenario: string;
  kind: string;
  magnitude: number;
  projected_loss_pct: number;
  detail: string;
};

type ResampledWeight = {
  sleeve: string;
  point_estimate: number;
  resampled_mean: number;
  resampled_std: number;
};

type OptimizeResponse = {
  ok: boolean;
  mode: string;
  return_model: string;
  weights: Record<string, number>;
  expected_return_annualized: number;
  volatility_annualized: number;
  ex_ante_tracking_error_annualized: number | null;
  ex_ante_var_95: number | null;
  transfer_coefficient: number | null;
  sleeve_fundamental_law: Record<string, SleeveFundamentalLaw>;
  series: { date: string; blended_gross_cum_return: number; blended_net_cum_return: number; benchmark_cum_return: number }[];
  gross_metrics: Metrics | null;
  net_metrics: Metrics | null;
  cost_totals: CostTotals | null;
  leverage_series: LeveragePoint[];
  frontier: FrontierPoint[];
  stress_tests: StressTestResult[];
  resampled_weights: ResampledWeight[];
  error: string | null;
};

type OptimizeMode = "risk_aversion" | "risk_budget";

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
  const [optimizeMode, setOptimizeMode] = useState<OptimizeMode>("risk_aversion");
  const [targetTrackingError, setTargetTrackingError] = useState(0.1);
  const [useBlackLitterman, setUseBlackLitterman] = useState(false);
  const [runResampling, setRunResampling] = useState(false);
  const [nResamples, setNResamples] = useState(300);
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
          viewReturn: "",
          viewConfidence: 0.5,
        },
      ];
    });
  };

  const run = async () => {
    setRunning(true);
    try {
      const sleeveViews: Record<string, number> = {};
      const viewConfidence: Record<string, number> = {};
      if (useBlackLitterman) {
        for (const s of sleeves) {
          const parsed = parseFloat(s.viewReturn);
          if (s.viewReturn.trim() !== "" && !Number.isNaN(parsed)) {
            sleeveViews[s.name] = parsed / 100;
            viewConfidence[s.name] = s.viewConfidence;
          }
        }
      }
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
        target_tracking_error: optimizeMode === "risk_budget" ? targetTrackingError : null,
        sleeve_views: sleeveViews,
        view_confidence: viewConfidence,
        run_resampling: runResampling,
        n_resamples: nResamples,
      });
      setResult(res);
    } catch (e) {
      setResult({
        ok: false,
        mode: "mean_variance",
        return_model: "sample_mean",
        weights: {},
        expected_return_annualized: 0,
        volatility_annualized: 0,
        ex_ante_tracking_error_annualized: null,
        ex_ante_var_95: null,
        transfer_coefficient: null,
        sleeve_fundamental_law: {},
        series: [],
        gross_metrics: null,
        net_metrics: null,
        cost_totals: null,
        leverage_series: [],
        frontier: [],
        stress_tests: [],
        resampled_weights: [],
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
                    <SymbolTypeahead
                      value={sleeve.symbols}
                      onChange={(v) => updateSleeve(sleeve.id, { symbols: v })}
                    />
                  ) : (
                    <UniversePicker
                      value={sleeve.universeIndex}
                      onChange={(index) => updateSleeve(sleeve.id, { universeIndex: index })}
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
            <div className="mb-2 flex gap-2">
              <button
                onClick={() => setOptimizeMode("risk_aversion")}
                className="rounded px-2.5 py-1 text-[11px] font-medium"
                style={{
                  background: optimizeMode === "risk_aversion" ? "var(--series-1)" : "var(--panel-raised)",
                  color: optimizeMode === "risk_aversion" ? "var(--plane)" : "var(--text-secondary)",
                }}
              >
                Risk aversion (mean-variance)
              </button>
              <button
                onClick={() => setOptimizeMode("risk_budget")}
                className="rounded px-2.5 py-1 text-[11px] font-medium"
                style={{
                  background: optimizeMode === "risk_budget" ? "var(--series-1)" : "var(--panel-raised)",
                  color: optimizeMode === "risk_budget" ? "var(--plane)" : "var(--text-secondary)",
                }}
              >
                Risk budget (target tracking error)
              </button>
            </div>

            {optimizeMode === "risk_aversion" ? (
              <>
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
              </>
            ) : (
              <>
                <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                  Maximizes expected return subject to forecasted (ex-ante, shrinkage-covariance) tracking error
                  staying under this budget — a risk figure a PM actually sets, instead of an abstract aversion score.
                </p>
                <div className="mt-2 grid grid-cols-3 gap-2">
                  <label className="block">
                    <span className="panel-label mb-1 block">Target tracking error (ann. %)</span>
                    <input
                      type="number"
                      step="1"
                      min="0"
                      className="input"
                      value={targetTrackingError * 100}
                      onChange={(e) => setTargetTrackingError((parseFloat(e.target.value) || 0) / 100)}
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
              </>
            )}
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

          <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <label className="flex items-center gap-2 text-[12px] font-medium">
              <input
                type="checkbox"
                checked={useBlackLitterman}
                onChange={(e) => setUseBlackLitterman(e.target.checked)}
              />
              Black-Litterman views
            </label>
            <p className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
              Blends each sleeve&apos;s equilibrium return (reverse-optimized from an equal sleeve weighting) with an
              optional PM view, instead of trusting the raw historical sample mean. A blank view leaves that
              sleeve at equilibrium.
            </p>
            {useBlackLitterman && (
              <div className="mt-2 grid gap-2">
                {sleeves.map((sleeve, i) => (
                  <div key={sleeve.id} className="grid grid-cols-[1fr_110px_110px] items-center gap-2">
                    <span className="text-[12px]" style={{ color: SLEEVE_COLORS[i % SLEEVE_COLORS.length] }}>
                      {sleeve.name}
                    </span>
                    <label className="block">
                      <span className="panel-label mb-1 block">View (ann. %)</span>
                      <input
                        type="number"
                        step="1"
                        className="input"
                        placeholder="—"
                        value={sleeve.viewReturn}
                        onChange={(e) => updateSleeve(sleeve.id, { viewReturn: e.target.value })}
                      />
                    </label>
                    <label className="block">
                      <span className="panel-label mb-1 block">Confidence</span>
                      <input
                        type="number"
                        step="0.05"
                        min="0.01"
                        max="0.99"
                        className="input"
                        value={sleeve.viewConfidence}
                        onChange={(e) => updateSleeve(sleeve.id, { viewConfidence: parseFloat(e.target.value) || 0.5 })}
                      />
                    </label>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <label className="flex items-center gap-2 text-[12px] font-medium">
              <input
                type="checkbox"
                checked={runResampling}
                onChange={(e) => setRunResampling(e.target.checked)}
              />
              Michaud resampled frontier
            </label>
            <p className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
              Bootstrap-resamples the sleeve return history and re-solves the risk-aversion mean-variance objective
              many times, averaging the result — a robustness check on how much the point-estimate allocation above
              is estimation noise vs. signal.
            </p>
            {runResampling && (
              <label className="mt-2 block w-40">
                <span className="panel-label mb-1 block">Resamples</span>
                <input
                  type="number"
                  step="50"
                  min="10"
                  className="input"
                  value={nResamples}
                  onChange={(e) => setNResamples(parseInt(e.target.value, 10) || 100)}
                />
              </label>
            )}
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

      {result?.ok && (
        <div className="panel mt-4 p-4">
          <div className="mb-4 flex items-baseline justify-between">
            <div className="panel-label">Ex Ante Risk &amp; Fundamental Law</div>
            <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
              Forecasted (before-the-fact) risk, and each sleeve&apos;s Grinold-Kahn skill diagnostics.
            </p>
          </div>
          <div className="grid grid-cols-3 gap-6 sm:grid-cols-5">
            <StatTile label="Ex Ante Tracking Error" value={pct(result.ex_ante_tracking_error_annualized)} />
            <StatTile label="Ex Ante VaR 95% (daily)" value={pct(result.ex_ante_var_95, 2)} tone="bad" />
            <StatTile label="Transfer Coefficient" value={num(result.transfer_coefficient)} />
            <StatTile label="Mode" value={result.mode === "risk_budgeted" ? "Risk budget" : "Risk aversion"} />
            <StatTile
              label="Return Model"
              value={result.return_model === "black_litterman" ? "Black-Litterman" : "Sample mean"}
            />
          </div>

          {Object.keys(result.sleeve_fundamental_law).length > 0 && (
            <div className="mt-4 overflow-auto text-[12px]">
              <table className="w-full text-left">
                <thead>
                  <tr className="panel-label">
                    <th className="pb-1.5 pr-4">Sleeve</th>
                    <th className="pb-1.5 pr-4">Information Coefficient</th>
                    <th className="pb-1.5 pr-4">Breadth (bets/yr)</th>
                    <th className="pb-1.5 pr-4">Effective Breadth</th>
                    <th className="pb-1.5">Implied IR (IC × √BR)</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(result.sleeve_fundamental_law).map(([name, fl]) => (
                    <tr key={name} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                      <td className="py-1 pr-4" style={{ color: "var(--text-primary)" }}>{name}</td>
                      <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                        {num(fl.information_coefficient, 4)}
                      </td>
                      <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                        {fl.breadth === null ? "—" : fl.breadth.toFixed(0)}
                      </td>
                      <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                        {fl.effective_breadth === null ? "—" : fl.effective_breadth.toFixed(0)}
                      </td>
                      <td className="tabular py-1" style={{ color: "var(--text-secondary)" }}>
                        {num(fl.implied_information_ratio)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
                IC is null for equal-weight in/out strategies — it needs differentiated conviction across
                names, not just a binary decision, to correlate against subsequent returns. Effective
                breadth (Clarke/de Silva/Thorley) discounts the naive bet count for how serially
                correlated each name&apos;s weight is across rebalances — a position held unchanged for
                weeks counts as far fewer independent bets than the naive count assumes.
              </p>
            </div>
          )}
        </div>
      )}

      {result?.ok && result.stress_tests.length > 0 && (
        <div className="panel mt-4 p-4">
          <div className="mb-4 flex items-baseline justify-between">
            <div className="panel-label">Stress Testing &amp; Scenario Analysis</div>
            <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
              Parametric shocks against the allocation above — what would happen to today&apos;s book under a
              scenario, not what already happened in the backtest window.
            </p>
          </div>
          <div className="overflow-auto text-[12px]">
            <table className="w-full text-left">
              <thead>
                <tr className="panel-label">
                  <th className="pb-1.5 pr-4">Scenario</th>
                  <th className="pb-1.5 pr-4">Projected P&amp;L</th>
                  <th className="pb-1.5">Detail</th>
                </tr>
              </thead>
              <tbody>
                {result.stress_tests.map((s) => (
                  <tr key={s.scenario} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                    <td className="py-1 pr-4" style={{ color: "var(--text-primary)" }}>{s.scenario}</td>
                    <td
                      className="tabular py-1 pr-4"
                      style={{ color: s.projected_loss_pct < 0 ? "var(--status-critical)" : "var(--status-good)" }}
                    >
                      {pct(s.projected_loss_pct, 2)}
                    </td>
                    <td className="py-1" style={{ color: "var(--text-secondary)" }}>{s.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {result?.ok && result.resampled_weights.length > 0 && (
        <div className="panel mt-4 p-4">
          <div className="mb-4 flex items-baseline justify-between">
            <div className="panel-label">Michaud Resampled Frontier</div>
            <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
              Point-estimate vs. bootstrap-resampled ({nResamples}x) mean-variance weights — a wide std means that
              sleeve&apos;s allocation is estimation noise, not a stable conclusion.
            </p>
          </div>
          <div className="overflow-auto text-[12px]">
            <table className="w-full text-left">
              <thead>
                <tr className="panel-label">
                  <th className="pb-1.5 pr-4">Sleeve</th>
                  <th className="pb-1.5 pr-4">Point Estimate</th>
                  <th className="pb-1.5 pr-4">Resampled Mean</th>
                  <th className="pb-1.5">Resampled Std</th>
                </tr>
              </thead>
              <tbody>
                {result.resampled_weights.map((w) => (
                  <tr key={w.sleeve} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                    <td className="py-1 pr-4" style={{ color: "var(--text-primary)" }}>{w.sleeve}</td>
                    <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>{pct(w.point_estimate)}</td>
                    <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>{pct(w.resampled_mean)}</td>
                    <td className="tabular py-1" style={{ color: "var(--text-secondary)" }}>{pct(w.resampled_std)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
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
