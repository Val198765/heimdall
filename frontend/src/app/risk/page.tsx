"use client";

import { useState } from "react";
import { apiPost, apiPut } from "@/lib/api";
import { CodeEditor } from "../components/CodeEditor";
import { Collapsible } from "../components/Collapsible";
import { FrontierChart, type FrontierPoint } from "../components/FrontierChart";
import { MultiSeriesChart, type NamedSeries } from "../components/MultiSeriesChart";
import { StatTile } from "../components/StatTile";
import { StrategyPicker, type SavedStrategy } from "../components/StrategyPicker";
import { SymbolTypeahead } from "../components/SymbolTypeahead";
import { UniversePicker } from "../components/UniversePicker";
import { WaterfallChart, type WaterfallItem } from "../components/WaterfallChart";
import { WeightingScriptPicker, type SavedWeightingScript } from "../components/WeightingScriptPicker";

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
  enforceMembershipEligibility: boolean;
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
    enforceMembershipEligibility: false,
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
    enforceMembershipEligibility: false,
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

type OptimizeMode = "risk_aversion" | "risk_budget" | "volatility_target" | "min_variance" | "custom";

type WalkForwardSegment = {
  train_start: string;
  train_end: string;
  test_start: string;
  test_end: string;
  weights: Record<string, number>;
  sharpe: number | null;
  active_return_annualized: number | null;
};

type WalkForwardResponse = {
  ok: boolean;
  segments: WalkForwardSegment[];
  series: { date: string; out_of_sample_cum_return: number; benchmark_cum_return: number }[];
  out_of_sample_metrics: Metrics | null;
  error: string | null;
};

const DEFAULT_WEIGHTING_CODE = `# compute_weights receives each sleeve's daily mean return (mu), its
# sleeve x sleeve covariance (cov), the full daily return history (sleeve_returns),
# per-sleeve (min, max) bounds, and the gross leverage target -- and returns target
# weights. numpy (np), pandas (pd), and the built-in optimizers are all available
# without an import: mean_variance_weights, min_variance_weights, risk_budgeted_weights,
# portfolio_stats.

def compute_weights(mu, cov, sleeve_returns, bounds, max_gross_leverage):
    return min_variance_weights(cov, bounds, max_gross_leverage).to_dict()
`;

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
  const [targetVolatility, setTargetVolatility] = useState(0.1);
  const [weightingCode, setWeightingCode] = useState(DEFAULT_WEIGHTING_CODE);
  const [weightingScriptId, setWeightingScriptId] = useState<string | null>(null);
  const [weightingScriptName, setWeightingScriptName] = useState("");
  const [weightingScriptSaveStatus, setWeightingScriptSaveStatus] = useState<"idle" | "saving" | "saved" | "error">(
    "idle"
  );
  const [weightingLibraryRefreshKey, setWeightingLibraryRefreshKey] = useState(0);
  const [useBlackLitterman, setUseBlackLitterman] = useState(false);
  const [runResampling, setRunResampling] = useState(false);
  const [nResamples, setNResamples] = useState(300);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<OptimizeResponse | null>(null);

  const [trainWindowDays, setTrainWindowDays] = useState(126);
  const [testWindowDays, setTestWindowDays] = useState(21);
  const [walkForwardRunning, setWalkForwardRunning] = useState(false);
  const [walkForwardResult, setWalkForwardResult] = useState<WalkForwardResponse | null>(null);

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
          enforceMembershipEligibility: false,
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
          enforce_membership_eligibility: s.mode === "index" ? s.enforceMembershipEligibility : false,
        })),
        benchmark_symbol: benchmark,
        start,
        end,
        max_gross_leverage: maxGross,
        optimize_mode: optimizeMode,
        risk_aversion: riskAversion,
        target_tracking_error: optimizeMode === "risk_budget" ? targetTrackingError : null,
        target_volatility: optimizeMode === "volatility_target" ? targetVolatility : null,
        weighting_code: optimizeMode === "custom" ? weightingCode : null,
        sleeve_views: sleeveViews,
        view_confidence: viewConfidence,
        run_resampling: runResampling,
        n_resamples: nResamples,
      });
      setResult(res);
    } catch (e) {
      setResult({
        ok: false,
        mode: "risk_aversion",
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

  const runWalkForward = async () => {
    setWalkForwardRunning(true);
    try {
      const res = await apiPost<WalkForwardResponse>("/risk/walk-forward", {
        sleeves: sleeves.map((s) => ({
          name: s.name,
          code: s.code,
          symbols: s.mode === "symbols" ? s.symbols.split(",").map((x) => x.trim()).filter(Boolean) : null,
          universe_index: s.mode === "index" ? s.universeIndex : null,
          min_weight: s.minWeight,
          max_weight: s.maxWeight,
          enforce_membership_eligibility: s.mode === "index" ? s.enforceMembershipEligibility : false,
        })),
        benchmark_symbol: benchmark,
        start,
        end,
        max_gross_leverage: maxGross,
        optimize_mode: optimizeMode,
        risk_aversion: riskAversion,
        target_tracking_error: optimizeMode === "risk_budget" ? targetTrackingError : null,
        target_volatility: optimizeMode === "volatility_target" ? targetVolatility : null,
        weighting_code: optimizeMode === "custom" ? weightingCode : null,
        train_window_days: trainWindowDays,
        test_window_days: testWindowDays,
      });
      setWalkForwardResult(res);
    } catch (e) {
      setWalkForwardResult({ ok: false, segments: [], series: [], out_of_sample_metrics: null, error: String(e) });
    } finally {
      setWalkForwardRunning(false);
    }
  };

  const saveWeightingScript = async (asNew = false) => {
    if (!weightingScriptName.trim()) return;
    setWeightingScriptSaveStatus("saving");
    try {
      if (weightingScriptId && !asNew) {
        await apiPut(`/weighting-library/${weightingScriptId}`, { name: weightingScriptName.trim(), code: weightingCode });
      } else {
        const created = await apiPost<SavedWeightingScript>("/weighting-library", {
          name: weightingScriptName.trim(),
          code: weightingCode,
        });
        setWeightingScriptId(created.id);
      }
      setWeightingScriptSaveStatus("saved");
      setWeightingLibraryRefreshKey((k) => k + 1);
    } catch {
      setWeightingScriptSaveStatus("error");
    }
  };

  const loadWeightingScript = (script: SavedWeightingScript) => {
    setWeightingCode(script.code);
    setWeightingScriptId(script.id);
    setWeightingScriptName(script.name);
    setWeightingScriptSaveStatus("idle");
  };

  const walkForwardChartSeries: NamedSeries[] = walkForwardResult?.ok
    ? [
        {
          name: "Out-of-sample",
          color: "#ffffff",
          points: walkForwardResult.series.map((p) => ({ date: p.date, value: p.out_of_sample_cum_return })),
        },
        {
          name: `Benchmark (${benchmark})`,
          color: "#d95926",
          points: walkForwardResult.series.map((p) => ({ date: p.date, value: p.benchmark_cum_return })),
        },
      ]
    : [];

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
                  {sleeve.mode === "index" && (
                    <label
                      className="flex items-center gap-1.5 text-[11px]"
                      style={{ color: "var(--text-secondary)" }}
                      title="Once on, a name can only be newly bought while it's an actual current index constituent, and a name already held when it drops out of the index can only be sold/covered toward 0, never added to."
                    >
                      <input
                        type="checkbox"
                        checked={sleeve.enforceMembershipEligibility}
                        onChange={(e) => updateSleeve(sleeve.id, { enforceMembershipEligibility: e.target.checked })}
                      />
                      Enforce membership eligibility
                    </label>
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
            <Collapsible title="Add from Strategy Library">
              <StrategyPicker selectedIds={sleeves.map((s) => s.id)} onToggle={toggleLibraryStrategy} />
            </Collapsible>
          </div>

          <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <label className="block">
              <span className="panel-label mb-1 block">Weighting Method</span>
              <select
                className="input"
                value={optimizeMode}
                onChange={(e) => setOptimizeMode(e.target.value as OptimizeMode)}
              >
                <option value="risk_aversion">Risk aversion (mean-variance)</option>
                <option value="risk_budget">Risk budget (target tracking error)</option>
                <option value="volatility_target">Volatility target</option>
                <option value="min_variance">Minimum variance</option>
                <option value="custom">Custom script</option>
              </select>
            </label>

            {optimizeMode === "risk_aversion" ? (
              <>
                <div className="mt-2 flex gap-2">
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
            ) : optimizeMode === "risk_budget" ? (
              <>
                <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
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
            ) : optimizeMode === "volatility_target" ? (
              <>
                <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
                  Maximizes expected return subject to the portfolio&apos;s own (sample-covariance) annualized
                  volatility staying under this target — the same mechanic as the risk budget above, but dialed
                  against absolute risk instead of a shrinkage-model active-risk budget.
                </p>
                <div className="mt-2 grid grid-cols-3 gap-2">
                  <label className="block">
                    <span className="panel-label mb-1 block">Target volatility (ann. %)</span>
                    <input
                      type="number"
                      step="1"
                      min="0"
                      className="input"
                      value={targetVolatility * 100}
                      onChange={(e) => setTargetVolatility((parseFloat(e.target.value) || 0) / 100)}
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
            ) : optimizeMode === "min_variance" ? (
              <>
                <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
                  Ignores expected return entirely and solves for the smallest-variance allocation within each
                  sleeve&apos;s bounds, fully invested to the leverage target below — the &quot;I don&apos;t trust my
                  return forecasts, just minimize risk&quot; corner of the frontier.
                </p>
                <div className="mt-2 grid grid-cols-2 gap-2">
                  <label className="block">
                    <span className="panel-label mb-1 block">Fully-invested target (gross leverage)</span>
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
                <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
                  Full control: a Python script decides sleeve weights directly, given each sleeve&apos;s mu, cov,
                  full return history, bounds, and leverage target. Call{" "}
                  <code>min_variance_weights</code>, <code>mean_variance_weights</code>, or{" "}
                  <code>risk_budgeted_weights</code> directly, blend them, or write a custom objective — same
                  sandboxed-code mechanism as Strategy Console.
                </p>
                <div className="mt-2">
                  <CodeEditor
                    value={weightingCode}
                    onChange={(v) => {
                      setWeightingCode(v);
                      setWeightingScriptSaveStatus("idle");
                    }}
                    height={220}
                  />
                </div>

                <div className="mt-2 flex items-end gap-2">
                  <label className="block flex-1">
                    <span className="panel-label mb-1 block">Script name</span>
                    <input
                      className="input"
                      placeholder="e.g. My risk-parity blend"
                      value={weightingScriptName}
                      onChange={(e) => {
                        setWeightingScriptName(e.target.value);
                        setWeightingScriptSaveStatus("idle");
                      }}
                    />
                  </label>
                  <button onClick={() => saveWeightingScript(false)} className="btn-primary" style={{ height: 34 }}>
                    {weightingScriptId ? "Save changes" : "Save"}
                  </button>
                  {weightingScriptId && (
                    <button
                      onClick={() => saveWeightingScript(true)}
                      className="rounded px-2.5 text-[11px] font-medium"
                      style={{ height: 34, background: "var(--panel-raised)", color: "var(--text-secondary)" }}
                    >
                      Save as new
                    </button>
                  )}
                </div>
                {weightingScriptSaveStatus === "saved" && (
                  <p className="mt-1 text-[11px]" style={{ color: "var(--status-good)" }}>Saved.</p>
                )}
                {weightingScriptSaveStatus === "error" && (
                  <p className="mt-1 text-[11px]" style={{ color: "var(--status-critical)" }}>Failed to save.</p>
                )}

                <div className="mt-3">
                  <Collapsible title="Saved Weighting Scripts">
                    <WeightingScriptPicker onLoad={loadWeightingScript} refreshKey={weightingLibraryRefreshKey} />
                  </Collapsible>
                </div>

                <div className="mt-3 grid grid-cols-2 gap-2">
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

          <button onClick={run} disabled={running} className="btn-primary mt-4">
            {running ? "Optimizing…" : "Run optimization"}
          </button>
          {result && !result.ok && (
            <p className="mt-2 whitespace-pre-wrap text-[12px]" style={{ color: "var(--status-critical)" }}>
              {result.error}
            </p>
          )}

          <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <Collapsible
              title="Return Model & Robustness"
              badge={
                (useBlackLitterman || runResampling) && (
                  <span
                    className="rounded px-1.5 py-0.5 text-[10px] font-medium"
                    style={{ background: "var(--series-1)", color: "var(--plane)" }}
                  >
                    {[useBlackLitterman && "Black-Litterman", runResampling && "resampling"]
                      .filter(Boolean)
                      .join(" + ")}
                  </span>
                )
              }
            >
              <label className="flex items-center gap-2 text-[12px] font-medium">
                <input
                  type="checkbox"
                  checked={useBlackLitterman}
                  onChange={(e) => setUseBlackLitterman(e.target.checked)}
                />
                Black-Litterman views
              </label>
              <p className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
                Blends each sleeve&apos;s equilibrium return (reverse-optimized from an equal sleeve weighting) with
                an optional PM view, instead of trusting the raw historical sample mean. A blank view leaves that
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
                          onChange={(e) =>
                            updateSleeve(sleeve.id, { viewConfidence: parseFloat(e.target.value) || 0.5 })
                          }
                        />
                      </label>
                    </div>
                  ))}
                </div>
              )}

              <label className="mt-3 flex items-center gap-2 text-[12px] font-medium">
                <input
                  type="checkbox"
                  checked={runResampling}
                  onChange={(e) => setRunResampling(e.target.checked)}
                />
                Michaud resampled frontier
              </label>
              <p className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
                Bootstrap-resamples the sleeve return history and re-solves the risk-aversion mean-variance
                objective many times, averaging the result — a robustness check on how much the point-estimate
                allocation above is estimation noise vs. signal.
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
            </Collapsible>
          </div>

          <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <Collapsible title="Walk-Forward Test">
              <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                Rolls a training window forward, re-fitting the weighting method above on each window and scoring
                the immediately following window out-of-sample (never seen at fit time) — shows whether the
                weighting logic is trending better or worse as it re-fits, with the final segment as the most
                recent genuine out-of-sample test.
              </p>
              <div className="mt-2 grid grid-cols-2 gap-2">
                <label className="block">
                  <span className="panel-label mb-1 block">Train window (trading days)</span>
                  <input
                    type="number"
                    step="1"
                    min="2"
                    className="input"
                    value={trainWindowDays}
                    onChange={(e) => setTrainWindowDays(parseInt(e.target.value, 10) || 0)}
                  />
                </label>
                <label className="block">
                  <span className="panel-label mb-1 block">Test window (trading days)</span>
                  <input
                    type="number"
                    step="1"
                    min="1"
                    className="input"
                    value={testWindowDays}
                    onChange={(e) => setTestWindowDays(parseInt(e.target.value, 10) || 0)}
                  />
                </label>
              </div>
              <button onClick={runWalkForward} disabled={walkForwardRunning} className="btn-primary mt-2">
                {walkForwardRunning ? "Running…" : "Run walk-forward test"}
              </button>
              {walkForwardResult && !walkForwardResult.ok && (
                <p className="mt-2 whitespace-pre-wrap text-[12px]" style={{ color: "var(--status-critical)" }}>
                  {walkForwardResult.error}
                </p>
              )}
            </Collapsible>
          </div>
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
            <StatTile
              label="Mode"
              value={
                {
                  risk_aversion: "Risk aversion",
                  risk_budget: "Risk budget",
                  volatility_target: "Volatility target",
                  min_variance: "Minimum variance",
                  custom: "Custom script",
                }[result.mode] ?? result.mode
              }
            />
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

      {walkForwardResult?.ok && (
        <div className="panel mt-4 p-4">
          <div className="panel-label mb-3">Walk-Forward Test — Out-of-Sample Performance</div>
          <MultiSeriesChart series={walkForwardChartSeries} height={200} />
          <div className="mt-4 grid grid-cols-3 gap-6 sm:grid-cols-6">
            <StatTile label="Sharpe (OOS)" value={num(walkForwardResult.out_of_sample_metrics?.sharpe)} />
            <StatTile
              label="Active Return (ann.)"
              value={pct(walkForwardResult.out_of_sample_metrics?.active_return_annualized)}
            />
            <StatTile label="Hit Rate" value={pct(walkForwardResult.out_of_sample_metrics?.hit_rate)} />
            <StatTile label="Max Drawdown" value={pct(walkForwardResult.out_of_sample_metrics?.max_drawdown)} tone="bad" />
            <StatTile label="Tracking Error" value={pct(walkForwardResult.out_of_sample_metrics?.tracking_error)} />
            <StatTile label="Segments" value={String(walkForwardResult.segments.length)} />
          </div>
          <p className="mt-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
            Each row below is one re-fit: weights are solved only on the training window, then held fixed and scored
            on the following (never-seen) test window — watch the Sharpe/active return columns trend across rows to
            see if re-fitting is helping. The last row is the most recent genuine out-of-sample test.
          </p>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-[11px]">
              <thead>
                <tr className="text-left" style={{ color: "var(--text-muted)" }}>
                  <th className="py-1 pr-4 font-medium">Train Window</th>
                  <th className="py-1 pr-4 font-medium">Test Window</th>
                  <th className="py-1 pr-4 font-medium">Sharpe (OOS)</th>
                  <th className="py-1 font-medium">Active Return (ann.)</th>
                </tr>
              </thead>
              <tbody>
                {walkForwardResult.segments.map((seg, i) => (
                  <tr key={i} className="border-t" style={{ borderColor: "var(--border)" }}>
                    <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                      {seg.train_start} → {seg.train_end}
                    </td>
                    <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                      {seg.test_start} → {seg.test_end}
                    </td>
                    <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>{num(seg.sharpe)}</td>
                    <td className="tabular py-1" style={{ color: "var(--text-secondary)" }}>
                      {pct(seg.active_return_annualized)}
                    </td>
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
