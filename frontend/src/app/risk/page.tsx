"use client";

import { useEffect, useState } from "react";
import { apiGet, apiPost, apiPut, downloadFile } from "@/lib/api";
import { CodeEditor } from "../components/CodeEditor";
import { Collapsible } from "../components/Collapsible";
import { FrontierChart, type FrontierPoint } from "../components/FrontierChart";
import { MultiSeriesChart, type NamedSeries } from "../components/MultiSeriesChart";
import { StatTile } from "../components/StatTile";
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

type LayerType = "beta" | "alpha";

type Sleeve = {
  id: string;
  name: string;
  mode: "symbols" | "index";
  symbols: string;
  universeIndex: string;
  code: string;
  minWeight: number;
  maxWeight: number;
  enforceMembershipEligibility: boolean;
  // Display-only badge carried over from the loaded portfolio's beta/alpha tag (see Portfolio
  // Builder) -- not sent to /risk/optimize, which treats every sleeve as a flat line item.
  layerType: LayerType;
};

type SavedPortfolioSleeve = {
  name: string;
  code: string;
  symbols: string[] | null;
  universe_index: string | null;
  weight: number;
  enforce_membership_eligibility?: boolean;
  layer_type?: LayerType;
};

type SavedPortfolio = {
  id: string;
  name: string;
  benchmark_symbol: string;
  compare_benchmark_symbols: string[];
  sleeves: SavedPortfolioSleeve[];
};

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
  total_interest_accrued?: number;
  reg_t_initial_violation_days?: number;
  reg_t_maintenance_call_days?: number;
  margin_call_days?: number;
  forced_liquidation_days?: number;
  total_liquidated_value?: number;
  revolver_draw_events?: number;
  revolver_paydown_events?: number;
  ending_revolver_balance?: number;
  ending_margin_debit_balance?: number;
};

type LeveragePoint = { date: string; nav: number; leverage_ratio: number; revolver_draw: number };
type MarginLedgerPoint = {
  date: string;
  long_mv: number;
  short_mv: number;
  short_collateral: number;
  margin_debit_balance: number;
  revolver_balance: number;
  free_cash: number;
  interest_accrued: number;
  escrowed_short_proceeds: number;
  initial_margin_required: number;
  maintenance_margin_required: number;
  buying_power: number;
  nav: number;
};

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

type TreynorBlackSleeveResult = {
  sleeve: string;
  alpha_annualized: number;
  market_beta: number;
  active_weight: number;
};

type OptimizeResponse = {
  ok: boolean;
  mode: string;
  weights: Record<string, number>;
  expected_return_annualized: number;
  volatility_annualized: number;
  ex_ante_tracking_error_annualized: number | null;
  ex_ante_var_95: number | null;
  covariance_model_used: string;
  pca_explained_variance_ratio: number | null;
  transfer_coefficient: number | null;
  sleeve_fundamental_law: Record<string, SleeveFundamentalLaw>;
  series: { date: string; blended_gross_cum_return: number; blended_net_cum_return: number; benchmark_cum_return: number }[];
  gross_metrics: Metrics | null;
  net_metrics: Metrics | null;
  cost_totals: CostTotals | null;
  leverage_series: LeveragePoint[];
  margin_ledger_series?: MarginLedgerPoint[];
  frontier: FrontierPoint[];
  stress_tests: StressTestResult[];
  resampled_weights: ResampledWeight[];
  treynor_black: TreynorBlackSleeveResult[];
  treynor_black_core_weight: number | null;
  error: string | null;
};

type OptimizeMode =
  | "risk_aversion"
  | "risk_budget"
  | "volatility_target"
  | "min_variance"
  | "custom"
  | "treynor_black";

type OptimizeJobStatus = {
  status: "running" | "done" | "error";
  completed: number;
  total: number;
  result: OptimizeResponse | null;
  error: string | null;
};

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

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
function dollar(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return v.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
}
function annualize(cumReturn: number, nDays: number): number {
  const years = Math.max(nDays / 252, 1 / 252);
  return Math.pow(1 + cumReturn, 1 / years) - 1;
}

export default function RiskPage() {
  const [sleeves, setSleeves] = useState<Sleeve[]>([]);
  const [portfolioLibrary, setPortfolioLibrary] = useState<SavedPortfolio[]>([]);
  const [selectedPortfolioId, setSelectedPortfolioId] = useState("");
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
  const [runResampling, setRunResampling] = useState(false);
  const [nResamples, setNResamples] = useState(300);
  const [parallelSleeves, setParallelSleeves] = useState(false);
  const [wholeShares, setWholeShares] = useState(false);
  const [covarianceModel, setCovarianceModel] = useState<"shrinkage" | "pca_factor">("shrinkage");
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<{ completed: number; total: number } | null>(null);
  const [result, setResult] = useState<OptimizeResponse | null>(null);

  const [trainWindowDays, setTrainWindowDays] = useState(126);
  const [testWindowDays, setTestWindowDays] = useState(21);
  const [walkForwardRunning, setWalkForwardRunning] = useState(false);
  const [walkForwardResult, setWalkForwardResult] = useState<WalkForwardResponse | null>(null);

  useEffect(() => {
    apiGet<SavedPortfolio[]>("/portfolio-library").then(setPortfolioLibrary).catch(() => setPortfolioLibrary([]));
  }, []);

  const updateSleeve = (id: string, patch: Partial<Sleeve>) => {
    setSleeves((prev) => prev.map((s) => (s.id === id ? { ...s, ...patch } : s)));
  };

  const removeSleeve = (id: string) => {
    setSleeves((prev) => prev.filter((s) => s.id !== id));
  };

  // Loads a saved Portfolio Builder blend's layers (beta + alpha) as the sleeve set to
  // optimize -- sleeve bounds default to [0, 1] since a saved portfolio only carries a point
  // capital `weight`, not optimizer bounds; bounds stay editable below after loading, same as
  // before, just pre-populated instead of hand-built from strategy code on this page.
  const loadPortfolio = (id: string) => {
    setSelectedPortfolioId(id);
    const portfolio = portfolioLibrary.find((p) => p.id === id);
    if (!portfolio) return;
    setSleeves(
      portfolio.sleeves.map((s) => ({
        id: crypto.randomUUID(),
        name: s.name,
        mode: s.universe_index ? "index" : "symbols",
        symbols: (s.symbols ?? []).join(","),
        universeIndex: s.universe_index ?? "",
        code: s.code,
        minWeight: 0,
        maxWeight: 1,
        enforceMembershipEligibility: s.enforce_membership_eligibility ?? false,
        layerType: s.layer_type ?? "alpha",
      }))
    );
    setBenchmark(portfolio.benchmark_symbol);
  };

  const buildOptimizeRequest = () => ({
    sleeves: sleeves.map((s) => ({
      name: s.name,
      code: s.code,
      symbols: s.mode === "symbols" ? s.symbols.split(",").map((x) => x.trim()).filter(Boolean) : null,
      universe_index: s.mode === "index" ? s.universeIndex : null,
      min_weight: s.minWeight,
      max_weight: s.maxWeight,
      enforce_membership_eligibility: s.mode === "index" ? s.enforceMembershipEligibility : false,
      layer_type: s.layerType,
    })),
    benchmark_symbol: benchmark,
    start,
    end,
    max_gross_leverage: maxGross,
    optimize_mode: optimizeMode,
    risk_aversion: riskAversion,
    target_tracking_error:
      optimizeMode === "risk_budget" || optimizeMode === "treynor_black" ? targetTrackingError : null,
    target_volatility: optimizeMode === "volatility_target" ? targetVolatility : null,
    weighting_code: optimizeMode === "custom" ? weightingCode : null,
    run_resampling: runResampling,
    n_resamples: nResamples,
    parallel_sleeves: parallelSleeves,
    covariance_model: covarianceModel,
    whole_shares: wholeShares,
  });

  const [exporting, setExporting] = useState<"pdf" | "excel" | null>(null);
  const exportReport = async (kind: "pdf" | "excel") => {
    setExporting(kind);
    try {
      await downloadFile(
        `/risk/optimize/report/${kind === "pdf" ? "pdf" : "excel"}`,
        buildOptimizeRequest(),
        `tear_sheet.${kind === "pdf" ? "pdf" : "xlsx"}`
      );
    } catch (e) {
      alert(e instanceof Error ? e.message : String(e));
    } finally {
      setExporting(null);
    }
  };

  const run = async () => {
    setRunning(true);
    setProgress(null);
    try {
      const { job_id } = await apiPost<{ job_id: string }>("/risk/optimize/start", buildOptimizeRequest());

      // Poll the job instead of holding one long request open -- sleeve return computation is
      // the dominant, sequential cost (same as Portfolio Builder's blend), and the optimizer
      // solve/stress tests/Michaud resampling that follow are a tail after the bar hits 100%.
      for (;;) {
        const status = await apiGet<OptimizeJobStatus>(`/risk/optimize/${job_id}`);
        if (status.status === "running") {
          setProgress({ completed: status.completed, total: status.total });
          await sleep(400);
          continue;
        }
        if (status.status === "done" && status.result) {
          setResult(status.result);
        } else {
          setResult({
            ok: false,
            mode: "risk_aversion",
            weights: {},
            expected_return_annualized: 0,
            volatility_annualized: 0,
            ex_ante_tracking_error_annualized: null,
            ex_ante_var_95: null,
            covariance_model_used: "shrinkage",
            pca_explained_variance_ratio: null,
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
            treynor_black: [],
            treynor_black_core_weight: null,
            error: status.error ?? "Optimization failed.",
          });
        }
        break;
      }
    } catch (e) {
      setResult({
        ok: false,
        mode: "risk_aversion",
        weights: {},
        expected_return_annualized: 0,
        volatility_annualized: 0,
        ex_ante_tracking_error_annualized: null,
        ex_ante_var_95: null,
        covariance_model_used: "shrinkage",
        pca_explained_variance_ratio: null,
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
        treynor_black: [],
        treynor_black_core_weight: null,
        error: String(e),
      });
    } finally {
      setRunning(false);
      setProgress(null);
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
          layer_type: s.layerType,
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
        parallel_sleeves: parallelSleeves,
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

  const marginBreakdownSeries: NamedSeries[] = (() => {
    const points = result?.ok ? result.margin_ledger_series ?? [] : [];
    return [
      { name: "Long MV", color: "#199e70", points: points.map((p) => ({ date: p.date, value: p.long_mv })) },
      { name: "Short MV", color: "#d55181", points: points.map((p) => ({ date: p.date, value: p.short_mv })) },
      { name: "Margin debit", color: "#c98500", points: points.map((p) => ({ date: p.date, value: p.margin_debit_balance })) },
      { name: "Revolver balance", color: "#e66767", points: points.map((p) => ({ date: p.date, value: p.revolver_balance })) },
      { name: "Free cash", color: "#3987e5", points: points.map((p) => ({ date: p.date, value: p.free_cash })) },
      { name: "Escrowed short proceeds", color: "#8b5cf6", points: points.map((p) => ({ date: p.date, value: p.escrowed_short_proceeds })) },
      { name: "Initial margin required", color: "#0891b2", points: points.map((p) => ({ date: p.date, value: p.initial_margin_required })) },
      { name: "Maintenance margin required", color: "#b45309", points: points.map((p) => ({ date: p.date, value: p.maintenance_margin_required })) },
      { name: "Buying power", color: "#65a30d", points: points.map((p) => ({ date: p.date, value: p.buying_power })) },
    ];
  })();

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

          <label className="block">
            <span className="panel-label mb-1 block">Portfolio</span>
            <select
              className="input"
              value={selectedPortfolioId}
              onChange={(e) => loadPortfolio(e.target.value)}
            >
              <option value="">Select a saved portfolio…</option>
              {portfolioLibrary.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({p.sleeves.length} sleeve{p.sleeves.length === 1 ? "" : "s"})
                </option>
              ))}
            </select>
          </label>
          {sleeves.length === 0 && (
            <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
              Optimizes a portfolio built in Portfolio Builder — pick one above to load its beta
              and alpha layers as the sleeves below (bounds stay editable here).
            </p>
          )}

          <div className="mt-4 grid gap-3">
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
                    {sleeve.layerType === "beta" && (
                      <span
                        className="rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide"
                        style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
                      >
                        Beta
                      </span>
                    )}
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
                <option value="treynor_black">Treynor-Black (factor-adjusted alpha)</option>
              </select>
            </label>
            <p className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
              Looking for factor-adjusted alpha allocation across layers? Select{" "}
              <strong style={{ color: "var(--text-secondary)" }}>Treynor-Black</strong> above.
            </p>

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
            ) : optimizeMode === "treynor_black" ? (
              <>
                <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
                  Regresses each sleeve&apos;s returns on the benchmark (market beta) plus a style-factor basket
                  (Momentum, Value, Quality, Low-Vol, Size), solves active weights that maximize the resulting
                  factor-adjusted alpha subject to the residual tracking-error budget below, and reports a
                  beta-neutralizing core-allocation diagnostic — replaces Black-Litterman.
                </p>
                <div className="mt-2 grid grid-cols-3 gap-2">
                  <label className="block">
                    <span className="panel-label mb-1 block">Active tracking error budget (ann. %)</span>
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
                    <span className="panel-label mb-1 block">Benchmark (market factor)</span>
                    <input className="input" value={benchmark} onChange={(e) => setBenchmark(e.target.value)} />
                  </label>
                </div>
                <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
                  Not available for the walk-forward test below.
                </p>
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
          {running && (
            <div className="mt-2">
              <div className="h-1.5 w-full overflow-hidden rounded-full" style={{ background: "var(--panel-raised)" }}>
                <div
                  className="h-full rounded-full transition-all"
                  style={{
                    background: "var(--series-1)",
                    width: progress && progress.total > 0 ? `${Math.min(100, (progress.completed / progress.total) * 100)}%` : "8%",
                  }}
                />
              </div>
              <p className="mt-1 text-[11px] tabular" style={{ color: "var(--text-muted)" }}>
                {progress && progress.total > 0
                  ? `Sleeve ${progress.completed} of ${progress.total} (${Math.round((progress.completed / progress.total) * 100)}%)`
                  : "Starting…"}
              </p>
            </div>
          )}
          {result && !result.ok && (
            <p className="mt-2 whitespace-pre-wrap text-[12px]" style={{ color: "var(--status-critical)" }}>
              {result.error}
            </p>
          )}

          <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <Collapsible
              title="Robustness"
              badge={
                runResampling && (
                  <span
                    className="rounded px-1.5 py-0.5 text-[10px] font-medium"
                    style={{ background: "var(--series-1)", color: "var(--plane)" }}
                  >
                    resampling
                  </span>
                )
              }
            >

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
              <label className="mt-3 block w-56">
                <span className="panel-label mb-1 block">Ex-ante covariance model</span>
                <select
                  className="input"
                  value={covarianceModel}
                  onChange={(e) => setCovarianceModel(e.target.value as "shrinkage" | "pca_factor")}
                >
                  <option value="shrinkage">Ledoit-Wolf shrinkage (default)</option>
                  <option value="pca_factor">PCA statistical factor model</option>
                </select>
              </label>
              <p className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
                Which risk model produces the ex-ante tracking error/VaR below (and drives the risk-budgeted
                objective, if selected above). PCA decomposes sleeve return variance into a small number of
                systematic factors plus per-sleeve idiosyncratic risk — with only a handful of sleeves there may
                not be room for a meaningful factor count, in which case this silently falls back to shrinkage
                (see the model badge in the results below).
              </p>
              <label className="mt-3 flex items-center gap-2 text-[12px] font-medium">
                <input
                  type="checkbox"
                  checked={parallelSleeves}
                  onChange={(e) => setParallelSleeves(e.target.checked)}
                />
                Run sleeves in parallel
              </label>
              <p className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
                Runs each sleeve&apos;s backtest in its own process instead of one after another — measured ~2x
                faster on a real 5-sleeve blend, but only worth it with several sleeves and/or slow strategy code,
                since every process re-fetches its own price data instead of sharing one cached fetch. Off by
                default for that reason.
              </p>
              <label className="mt-3 flex items-center gap-2 text-[12px] font-medium">
                <input
                  type="checkbox"
                  checked={wholeShares}
                  onChange={(e) => setWholeShares(e.target.checked)}
                />
                Whole shares (enables US tax-lot tracking in reports, per Settings)
              </label>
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
          <div className="panel-label mb-3">Efficient Frontier (full-investment sweep)</div>
          {result?.ok ? (
            <>
              <FrontierChart points={result.frontier} selected={selectedFrontierPoint} />
              <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
                Traced at full investment (sleeve weights sum to the leverage target below), not the looser
                cash/leverage-flexible bound the allocation above actually solves under — pinning full investment is
                what makes this a genuine curve instead of a straight ray from the origin.
              </p>
            </>
          ) : (
            <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>Run an optimization to see the frontier.</p>
          )}
        </div>
      </div>

      {result?.ok && (
        <div className="panel mt-4 p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="panel-label">Optimized Allocation vs Benchmark</div>
            <div className="flex gap-2">
              <button
                onClick={() => exportReport("pdf")}
                disabled={exporting !== null}
                className="rounded px-2.5 py-1 text-[11px] font-medium"
                style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
                title="Download a PDF tear sheet for this optimization"
              >
                {exporting === "pdf" ? "Exporting…" : "Export PDF"}
              </button>
              <button
                onClick={() => exportReport("excel")}
                disabled={exporting !== null}
                className="rounded px-2.5 py-1 text-[11px] font-medium"
                style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
                title="Download an Excel workbook for this optimization"
              >
                {exporting === "excel" ? "Exporting…" : "Export Excel"}
              </button>
            </div>
          </div>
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

      {result?.ok && result.margin_ledger_series && result.margin_ledger_series.length > 0 && (
        <div className="panel mt-4 p-4">
          <div className="panel-label mb-3">
            Cash &amp; Margin Breakdown (Reg T) — long/short market value, margin debit,
            revolver balance, free cash, escrow/margin-required/buying-power
          </div>
          <MultiSeriesChart series={marginBreakdownSeries} height={200} valueFormat="dollar" />
        </div>
      )}

      {result?.ok && result.margin_ledger_series && result.margin_ledger_series.length > 0 && result.cost_totals && (
        <div className="panel mt-4 p-4">
          <div className="panel-label mb-3">Reg T / FINRA 4210 Compliance Diagnostics</div>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <StatTile
              label="Initial Margin Violation Days"
              value={String(result.cost_totals.reg_t_initial_violation_days ?? 0)}
              tone={(result.cost_totals.reg_t_initial_violation_days ?? 0) > 0 ? "bad" : "good"}
            />
            <StatTile
              label="Maintenance Call Days"
              value={String(result.cost_totals.reg_t_maintenance_call_days ?? 0)}
              tone={(result.cost_totals.reg_t_maintenance_call_days ?? 0) > 0 ? "bad" : "good"}
            />
            <StatTile
              label="Forced Liquidation Days"
              value={String(result.cost_totals.forced_liquidation_days ?? 0)}
              tone={(result.cost_totals.forced_liquidation_days ?? 0) > 0 ? "bad" : "good"}
            />
            <StatTile
              label="Total Liquidated ($)"
              value={dollar(result.cost_totals.total_liquidated_value ?? 0)}
              tone={(result.cost_totals.total_liquidated_value ?? 0) > 0 ? "bad" : "neutral"}
            />
            <StatTile
              label="Revolver Draws / Paydowns"
              value={`${result.cost_totals.revolver_draw_events ?? 0} / ${result.cost_totals.revolver_paydown_events ?? 0}`}
            />
            <StatTile label="Ending Revolver Balance" value={dollar(result.cost_totals.ending_revolver_balance ?? 0)} />
            <StatTile label="Ending Margin Debit Balance" value={dollar(result.cost_totals.ending_margin_debit_balance ?? 0)} />
            <StatTile label="Total Interest Accrued" value={dollar(result.cost_totals.total_interest_accrued ?? 0)} />
          </div>
          <p className="mt-2 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
            Diagnostic only — Reg T/FINRA 4210 figures are a simplified static-percentage model,
            not real portfolio margining (TIMS) or an actual broker&apos;s house requirements
            (typically stricter). See Settings for the exact percentages used.
          </p>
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
              label="Covariance Model"
              value={
                result.covariance_model_used === "pca_factor"
                  ? `PCA (${pct(result.pca_explained_variance_ratio, 0)} var. explained)`
                  : covarianceModel === "pca_factor"
                    ? "Shrinkage (PCA fallback)"
                    : "Shrinkage"
              }
            />
            <StatTile
              label="Mode"
              value={
                {
                  risk_aversion: "Risk aversion",
                  risk_budget: "Risk budget",
                  volatility_target: "Volatility target",
                  min_variance: "Minimum variance",
                  custom: "Custom script",
                  treynor_black: "Treynor-Black",
                }[result.mode] ?? result.mode
              }
            />
            {result.mode === "treynor_black" && (
              <StatTile label="Core Weight (beta-neutralizing)" value={pct(result.treynor_black_core_weight)} />
            )}
          </div>

          {result.mode === "treynor_black" && result.treynor_black.length > 0 && (
            <div className="mt-4 overflow-auto text-[12px]">
              <table className="w-full text-left">
                <thead>
                  <tr className="panel-label">
                    <th className="pb-1.5 pr-4">Sleeve</th>
                    <th className="pb-1.5 pr-4">Alpha (ann.)</th>
                    <th className="pb-1.5 pr-4">Market Beta</th>
                    <th className="pb-1.5">Active Weight</th>
                  </tr>
                </thead>
                <tbody>
                  {result.treynor_black.map((tb) => (
                    <tr key={tb.sleeve} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                      <td className="py-1 pr-4" style={{ color: "var(--text-primary)" }}>{tb.sleeve}</td>
                      <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                        {pct(tb.alpha_annualized, 2)}
                      </td>
                      <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                        {num(tb.market_beta)}
                      </td>
                      <td className="tabular py-1" style={{ color: "var(--text-secondary)" }}>
                        {pct(tb.active_weight)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
                Alpha and beta are regressed out of the benchmark plus a style-factor basket — what&apos;s left is
                each sleeve&apos;s genuine stock-picking skill, not an unhedged factor tilt. Core weight is a
                diagnostic (not an actual benchmark position): the passive allocation that would neutralize the
                active sleeves&apos; aggregate market beta.
              </p>
            </div>
          )}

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
