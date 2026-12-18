"use client";

import { useMemo, useState } from "react";
import { MultiSeriesChart, type NamedSeries } from "./MultiSeriesChart";
import { StatTile } from "./StatTile";
import { WaterfallChart, type WaterfallItem } from "./WaterfallChart";

export type Metrics = {
  information_ratio: number | null;
  tracking_error: number | null;
  active_return_annualized: number | null;
  hit_rate: number | null;
  max_drawdown: number | null;
  max_drawdown_duration_days?: number | null;
  ulcer_index?: number | null;
  sharpe: number | null;
  benchmark_sharpe?: number | null;
  sortino?: number | null;
  calmar?: number | null;
  omega?: number | null;
  skewness?: number | null;
  kurtosis?: number | null;
  historical_var_95?: number | null;
  historical_cvar_95?: number | null;
  jensens_alpha?: number | null;
  beta?: number | null;
  up_capture?: number | null;
  down_capture?: number | null;
  appraisal_ratio?: number | null;
  correlation?: number | null;
  r_squared?: number | null;
  treynor_ratio?: number | null;
  m2_absolute?: number | null;
  m2_alpha?: number | null;
};

export type CostTotals = {
  total_commission: number;
  total_slippage: number;
  total_financing: number;
  total_short_borrow: number;
  total_mer: number;
  trading_expense_ratio_annualized: number;
  financing_expense_ratio_annualized: number;
  short_borrow_expense_ratio_annualized: number;
  mer_realized_annualized: number;
  total_expense_ratio_annualized: number;
  // Reg T/FINRA 4210 diagnostics -- only populated when margin_mode="reg_t" (see
  // engine/margin_ledger.py). These are flags/counts, never enforcement.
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

export type LeveragePoint = { date: string; nav: number; leverage_ratio: number; revolver_draw: number };

// One day of the Reg T margin ledger -- see backend/app/engine/margin_ledger.py. Only present
// (non-empty) when the run used margin_mode="reg_t"; institutional-mode runs never populate it.
export type MarginLedgerPoint = {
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

export type BenchmarkComparison = {
  symbol: string;
  series: { date: string; cum_return: number }[];
  metrics: Metrics;
};

export type SectorAttribution = {
  allocation: number;
  selection: number;
  interaction: number;
  total: number;
};

export type BacktestSeriesPoint = {
  date: string;
  gross_cum_return: number;
  net_cum_return: number;
  benchmark_cum_return: number;
};

// US federal tax-lot estimate for a whole_shares=True run with tax_model.enabled -- see
// backend/app/analytics/taxes.py::compute_tax_summary. Only populated under those two
// conditions; absent (undefined/null) otherwise.
export type TaxSummary = {
  realized_short_term_gain: number;
  realized_long_term_gain: number;
  wash_sale_disallowed_total: number;
  dividend_income: number;
  tax_owed: number;
  tax_by_year: Record<string, number>;
  after_tax_nav: number;
  after_tax_return: number;
};

export type Diagnostics = {
  elapsed_seconds: number;
  empty_weight_days: number;
  effective_lookback_days: number;
  first_active_date?: string | null;
};

export type LiquidityPoint = {
  symbol: string;
  weight: number;
  days_to_liquidate: number | null;
};

export type FactorCorrelation = {
  symbol: string;
  factor_name: string;
  correlation: number | null;
  rolling_correlation: { date: string; value: number }[];
};

export type BacktestResultShape = {
  ok: boolean;
  series: BacktestSeriesPoint[];
  gross_metrics: Metrics | null;
  net_metrics: Metrics | null;
  // Net-of-cost metrics against the benchmark scaled by this run's own day-by-day net
  // (long-minus-short) exposure -- the fairer benchmark for a book whose net market exposure
  // isn't a fixed 1.0x (a dollar-neutral L/S sleeve chief among them). See
  // backend/app/analytics/ex_post.py::net_exposure_scaled_benchmark_return.
  exposure_scaled_net_metrics?: Metrics | null;
  cost_totals: CostTotals | null;
  leverage_series: LeveragePoint[];
  margin_ledger_series?: MarginLedgerPoint[];
  additional_benchmarks?: BenchmarkComparison[];
  sector_attribution?: Record<string, SectorAttribution>;
  sector_exposure_over_time?: Record<string, Record<string, number>>;
  liquidity?: LiquidityPoint[];
  factor_correlations?: FactorCorrelation[];
  // The strategy code's own `RECOMMENDED_MARGIN_MODE` declaration, if any -- purely
  // informational, never applied automatically. See engine/runner.py::compile_on_rebalance.
  recommended_margin_mode?: string | null;
  diagnostics?: Diagnostics | null;
  tax_summary?: TaxSummary | null;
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
function dollar(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return v.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
}
function annualize(cumReturn: number, nDays: number): number {
  const years = Math.max(nDays / 252, 1 / 252);
  return Math.pow(1 + cumReturn, 1 / years) - 1;
}

type MetricKey = keyof Metrics;

type MetricSpec = {
  key: MetricKey;
  label: string;
  format: "pct" | "num";
  digits?: number;
  /** Whether a positive net-minus-gross delta is good or bad news for this metric (cost drag
   * usually makes net worse, but e.g. down_capture improving *down* is the good direction).
   * Omitted for metrics with no inherent good/bad direction (skew, beta, tracking error). */
  goodDelta?: "positive" | "negative";
  baseTone?: (v: number | null | undefined) => "good" | "bad" | undefined;
};

type MetricCategory = { label: string; metrics: MetricSpec[] };

/** Fixed, hardcoded grouping -- not a user-configurable setting (there's enough knobs in
 * Settings already). Order and grouping chosen so related metrics sit together instead of one
 * long flat grid: risk-adjusted return, then raw return/hit-rate, then risk/drawdown, then
 * benchmark-relative, then distribution shape. */
const EX_POST_METRIC_CATEGORIES: MetricCategory[] = [
  {
    label: "Risk-Adjusted Return",
    metrics: [
      { key: "sharpe", label: "Sharpe", format: "num", goodDelta: "positive" },
      { key: "sortino", label: "Sortino", format: "num", goodDelta: "positive" },
      { key: "calmar", label: "Calmar", format: "num", goodDelta: "positive" },
      { key: "omega", label: "Omega", format: "num", goodDelta: "positive" },
      { key: "information_ratio", label: "Information Ratio", format: "num", goodDelta: "positive" },
      { key: "appraisal_ratio", label: "Appraisal Ratio", format: "num", goodDelta: "positive" },
      { key: "treynor_ratio", label: "Treynor Ratio", format: "num", goodDelta: "positive" },
    ],
  },
  {
    label: "Return & Hit Rate",
    metrics: [
      {
        key: "active_return_annualized",
        label: "Active Return (ann.)",
        format: "pct",
        goodDelta: "positive",
        baseTone: (v) => (v != null ? (v > 0 ? "good" : "bad") : undefined),
      },
      { key: "hit_rate", label: "Hit Rate", format: "pct", goodDelta: "positive" },
      {
        key: "jensens_alpha",
        label: "Jensen's Alpha (ann.)",
        format: "pct",
        goodDelta: "positive",
        baseTone: (v) => (v != null ? (v > 0 ? "good" : "bad") : undefined),
      },
      {
        key: "m2_alpha",
        label: "M² Alpha",
        format: "pct",
        goodDelta: "positive",
        baseTone: (v) => (v != null ? (v > 0 ? "good" : "bad") : undefined),
      },
    ],
  },
  {
    label: "Risk & Drawdown",
    metrics: [
      { key: "max_drawdown", label: "Max Drawdown", format: "pct", goodDelta: "positive", baseTone: () => "bad" },
      {
        key: "max_drawdown_duration_days",
        label: "Max DD Duration (days)",
        format: "num",
        digits: 0,
        goodDelta: "negative",
        baseTone: () => "bad",
      },
      { key: "ulcer_index", label: "Ulcer Index", format: "pct", goodDelta: "positive", baseTone: () => "bad" },
      { key: "tracking_error", label: "Tracking Error", format: "pct" },
      { key: "historical_var_95", label: "Historical VaR (95%)", format: "pct", goodDelta: "positive", baseTone: () => "bad" },
      { key: "historical_cvar_95", label: "Historical CVaR (95%)", format: "pct", goodDelta: "positive", baseTone: () => "bad" },
    ],
  },
  {
    label: "Benchmark Relationship",
    metrics: [
      { key: "beta", label: "Beta", format: "num" },
      { key: "up_capture", label: "Up Capture", format: "num", goodDelta: "positive" },
      {
        key: "down_capture",
        label: "Down Capture",
        format: "num",
        goodDelta: "negative",
        baseTone: (v) => (v != null ? (v < 1 ? "good" : "bad") : undefined),
      },
      // No goodDelta -- whether higher/lower correlation or R^2 is "good" depends on the
      // strategy's intent (a beta-replication sleeve wants both near 1; a market-neutral L/S
      // book wants both near 0), so these are reported neutrally, not scored.
      { key: "correlation", label: "Correlation to Benchmark", format: "num" },
      { key: "r_squared", label: "R² (vs Benchmark)", format: "num" },
    ],
  },
  {
    label: "Distribution Shape",
    metrics: [
      { key: "skewness", label: "Skew", format: "num" },
      { key: "kurtosis", label: "Kurtosis (excess)", format: "num" },
    ],
  },
];

/** Gross/net toggle for the ex-post metrics block. Net mode additionally shows each metric's
 * delta vs. gross underneath — e.g. Sharpe (net) 1.12, "-0.55 vs gross" — so the cost drag on
 * every metric is visible at a glance, not just the two return series in the chart above. */
function ExPostAnalytics({ gm, nm, esm }: { gm: Metrics; nm: Metrics; esm?: Metrics | null }) {
  const [mode, setMode] = useState<"gross" | "net" | "exposure_scaled">("net");
  const active = mode === "gross" ? gm : mode === "exposure_scaled" ? esm ?? nm : nm;
  const modes = esm ? (["gross", "net", "exposure_scaled"] as const) : (["gross", "net"] as const);

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <div className="panel-label">Ex Post Analytics</div>
        <div className="flex gap-1">
          {modes.map((m) => (
            <button
              key={m}
              onClick={() => setMode(m)}
              className="rounded px-2.5 py-1 text-[11px] font-medium capitalize"
              style={{
                background: mode === m ? "var(--series-1)" : "var(--panel-raised)",
                color: mode === m ? "var(--plane)" : "var(--text-secondary)",
              }}
            >
              {m === "exposure_scaled" ? "vs exposure-scaled benchmark" : m}
            </button>
          ))}
        </div>
      </div>
      {mode === "exposure_scaled" && (
        <p className="mb-3 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
          Net returns against the benchmark scaled by this run&apos;s own day-by-day net
          (long-minus-short) exposure, instead of the full benchmark return — the fairer
          comparison when net market exposure isn&apos;t a fixed 1.0x (a dollar-neutral L/S book
          chief among them). Trust Active Return, Tracking Error, Information Ratio, and Hit Rate
          here — they&apos;re direct differences, well-behaved at any exposure level, including
          exactly zero. Treat Beta, Jensen&apos;s Alpha, Correlation/R², Treynor, M², and the
          capture ratios with caution when net exposure stays persistently small: they&apos;re
          all regression- or ratio-based against the scaled benchmark&apos;s own variance, which
          shrinks along with net exposure — a small denominator can inflate an otherwise-modest
          relationship into an extreme-looking number (e.g. a beta far from a plausible range)
          without indicating anything is actually wrong with the strategy.
        </p>
      )}
      <div className="grid gap-5">
        {EX_POST_METRIC_CATEGORIES.map((category) => (
          <div key={category.label}>
            <div className="mb-2 text-[10.5px] font-medium uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
              {category.label}
            </div>
            <div className="grid grid-cols-3 gap-6 sm:grid-cols-6">
              {category.metrics.map((m) => {
                const format = m.format === "pct" ? pct : num;
                const value = active[m.key];
                const grossValue = gm[m.key];
                const netValue = nm[m.key];
                const delta =
                  mode === "net" && grossValue != null && netValue != null ? netValue - grossValue : null;
                const deltaTone =
                  delta === null || !m.goodDelta
                    ? undefined
                    : (m.goodDelta === "positive" ? delta >= 0 : delta <= 0)
                      ? "good"
                      : "bad";
                return (
                  <div key={m.key}>
                    <StatTile
                      label={`${m.label} (${mode === "exposure_scaled" ? "exposure-scaled" : mode})`}
                      value={format(value, m.digits)}
                      tone={m.baseTone ? m.baseTone(value) : undefined}
                    />
                    {delta !== null && (
                      <div
                        className="tabular mt-0.5 text-[10.5px]"
                        style={{
                          color:
                            deltaTone === "good"
                              ? "var(--status-good)"
                              : deltaTone === "bad"
                                ? "var(--status-critical)"
                                : "var(--text-muted)",
                        }}
                      >
                        {delta >= 0 ? "+" : ""}
                        {format(delta, m.digits)} vs gross
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </div>
      <p className="mt-3 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
        {mode === "exposure_scaled"
          ? `Benchmark Sharpe: ${num((esm ?? nm).benchmark_sharpe)} (of the exposure-scaled benchmark series, not the raw benchmark_symbol).`
          : `Benchmark Sharpe: ${num(gm.benchmark_sharpe)} (same under gross and net — computed from the benchmark's own returns, unaffected by this fund's costs).`}
      </p>
    </div>
  );
}

const SECTOR_COLORS = [
  "var(--series-1)", "var(--series-3)", "var(--series-4)", "var(--series-5)", "var(--series-6)",
  "var(--status-critical)", "#5ec8d9", "#b0ae9f", "#e0c341", "#4caf7d",
];

/** Shared so a page that renders its own chart layout (Overview's chart + Layers side panel)
 * can still build the same three named series `BacktestResultPanel` would use internally. */
export function buildChartSeries(result: BacktestResultShape, benchmarkLabel = "Benchmark"): NamedSeries[] {
  return [
    { name: "Net (after costs)", color: "var(--text-primary)", points: result.series.map((p) => ({ date: p.date, value: p.net_cum_return })) },
    { name: "Gross", color: "var(--series-1)", points: result.series.map((p) => ({ date: p.date, value: p.gross_cum_return })) },
    { name: benchmarkLabel, color: "var(--series-2)", points: result.series.map((p) => ({ date: p.date, value: p.benchmark_cum_return })) },
  ];
}

/** Renders a full backtest result (gross/net/benchmark chart, cost waterfall, NAV & revolver
 * draw, ex post metrics) — the block that used to be hand-duplicated across Overview, Portfolio
 * Builder, and Risk & Optimization. Any page that calls `/backtest/run`, `/portfolio/backtest`,
 * or `/risk/optimize` and gets back this response shape can render it identically. */
export function BacktestResultPanel({
  result,
  benchmarkLabel = "Benchmark",
  showChart = true,
  onExportPdf,
  onExportExcel,
}: {
  result: BacktestResultShape | null;
  benchmarkLabel?: string;
  /** Set false when the host page renders its own chart layout (e.g. Overview's chart +
   * Layers side panel) and only wants the waterfall/NAV/metrics blocks from here. */
  showChart?: boolean;
  /** Downloads a real PDF/Excel tear sheet for the run that produced `result` -- the panel only
   * renders the already-computed `result`, so the host page (which holds the request that
   * produced it) owns the actual export fetch; omit either to hide that button. */
  onExportPdf?: () => void | Promise<void>;
  onExportExcel?: () => void | Promise<void>;
}) {
  const [exporting, setExporting] = useState<"pdf" | "excel" | null>(null);
  const runExport = async (kind: "pdf" | "excel", fn: () => void | Promise<void>) => {
    setExporting(kind);
    try {
      await fn();
    } catch (e) {
      alert(e instanceof Error ? e.message : String(e));
    } finally {
      setExporting(null);
    }
  };
  // Hooks must run unconditionally on every render -- computed from `result` defensively (empty
  // arrays when there's nothing to show yet) rather than guarded behind the early returns below,
  // which used to sit before this point when these were plain `const`s.
  //
  // Memoized so a re-render with the same `result` (e.g. typing in the strategy-name save field,
  // or another chart's progress ticks elsewhere on the page) doesn't hand MultiSeriesChart a new
  // array reference -- its data-sync effect keys off series identity, so a fresh array otherwise
  // tears down and rebuilds every lightweight-charts series on every unrelated re-render. See
  // ENGINE_ISSUES.md §5.
  const chartSeries = useMemo(
    () => (result ? buildChartSeries(result, benchmarkLabel) : []),
    [result, benchmarkLabel],
  );
  const navDollarSeries: NamedSeries[] = useMemo(
    () => [
      { name: "NAV", color: "var(--series-1)", points: (result?.leverage_series ?? []).map((p) => ({ date: p.date, value: p.nav })) },
      { name: "Revolver drawn", color: "var(--status-critical)", points: (result?.leverage_series ?? []).map((p) => ({ date: p.date, value: p.revolver_draw })) },
    ],
    [result?.leverage_series],
  );
  // Full Reg T cash/margin breakdown -- long/short market value, margin debit, revolver
  // balance, free cash, one line per bucket. Empty (institutional mode) -> empty chart series,
  // handled by the conditional render below rather than here.
  const marginBreakdownSeries: NamedSeries[] = useMemo(
    () => {
      const points = result?.margin_ledger_series ?? [];
      return [
        { name: "Long MV", color: "var(--series-3)", points: points.map((p) => ({ date: p.date, value: p.long_mv })) },
        { name: "Short MV", color: "var(--series-5)", points: points.map((p) => ({ date: p.date, value: p.short_mv })) },
        { name: "Margin debit", color: "var(--series-4)", points: points.map((p) => ({ date: p.date, value: p.margin_debit_balance })) },
        { name: "Revolver balance", color: "var(--status-critical)", points: points.map((p) => ({ date: p.date, value: p.revolver_balance })) },
        { name: "Free cash", color: "var(--series-1)", points: points.map((p) => ({ date: p.date, value: p.free_cash })) },
        { name: "Escrowed short proceeds", color: "#8b5cf6", points: points.map((p) => ({ date: p.date, value: p.escrowed_short_proceeds })) },
        { name: "Initial margin required", color: "#0891b2", points: points.map((p) => ({ date: p.date, value: p.initial_margin_required })) },
        { name: "Maintenance margin required", color: "#b45309", points: points.map((p) => ({ date: p.date, value: p.maintenance_margin_required })) },
        { name: "Buying power", color: "#65a30d", points: points.map((p) => ({ date: p.date, value: p.buying_power })) },
      ];
    },
    [result?.margin_ledger_series],
  );
  // Style-drift monitoring (docs/FUTURE_IDEAS.md #12): one line per sector, portfolio weight
  // over time, so a drift away from the starting sector mix is visible as a path, not just an
  // end-of-window snapshot.
  const sectorExposureSeries: NamedSeries[] = useMemo(() => {
    const exposure = result?.sector_exposure_over_time;
    if (!exposure) return [];
    const dates = Object.keys(exposure).sort();
    const sectors = Array.from(new Set(dates.flatMap((d) => Object.keys(exposure[d]))));
    return sectors.map((sector, i) => ({
      name: sector,
      color: SECTOR_COLORS[i % SECTOR_COLORS.length],
      points: dates.map((d) => ({ date: d, value: exposure[d][sector] ?? 0 })),
    }));
  }, [result?.sector_exposure_over_time]);

  if (!result) {
    return <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>No run yet.</p>;
  }
  if (!result.ok) {
    return (
      <p className="whitespace-pre-wrap text-[12px]" style={{ color: "var(--status-critical)" }}>
        {result.error}
      </p>
    );
  }

  const gm = result.gross_metrics;
  const nm = result.net_metrics;

  const waterfallItems: WaterfallItem[] =
    result.cost_totals && result.series.length > 0
      ? (() => {
          const n = result.series.length;
          const grossAnn = annualize(result.series[n - 1].gross_cum_return, n);
          const netAnn = annualize(result.series[n - 1].net_cum_return, n);
          const ct = result.cost_totals;
          return [
            { label: "Gross return (ann.)", value: grossAnn, tone: grossAnn >= 0 ? "good" : "bad" },
            { label: "Trading costs", value: -ct.trading_expense_ratio_annualized, tone: "bad" },
            { label: "Financing", value: -ct.financing_expense_ratio_annualized, tone: "bad" },
            { label: "Short borrow", value: -ct.short_borrow_expense_ratio_annualized, tone: "bad" },
            { label: "MER", value: -ct.mer_realized_annualized, tone: "bad" },
            { label: "Net return (ann.)", value: netAnn, tone: netAnn >= 0 ? "good" : "bad" },
          ] as WaterfallItem[];
        })()
      : [];

  const diag = result.diagnostics;
  const emptyDayShare = diag && diag.empty_weight_days > 0 ? diag.empty_weight_days / (result.series.length || 1) : 0;

  const ranInRegT = (result.margin_ledger_series?.length ?? 0) > 0;
  const recommendedMode = result.recommended_margin_mode;

  return (
    <div className="grid gap-4">
      {recommendedMode && (
        <div
          className="no-print rounded px-2.5 py-1.5 text-[11px]"
          style={{
            background: "var(--panel-raised)",
            color: recommendedMode === "reg_t" && !ranInRegT ? "var(--status-warning, #c98500)" : "var(--text-secondary)",
          }}
        >
          Strategy declares <b>RECOMMENDED_MARGIN_MODE = &quot;{recommendedMode}&quot;</b>
          {recommendedMode === "reg_t" && !ranInRegT
            ? " — this run used institutional/102% mode instead. Switch margin_mode to reg_t in Settings to see the real Reg T ledger."
            : " (matches this run)."}
        </div>
      )}
      <div className="no-print flex justify-end gap-2">
        {onExportPdf && (
          <button
            onClick={() => runExport("pdf", onExportPdf)}
            disabled={exporting !== null}
            className="rounded px-2.5 py-1 text-[11px] font-medium"
            style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
            title="Download a PDF tear sheet for this run"
          >
            {exporting === "pdf" ? "Exporting…" : "Export PDF"}
          </button>
        )}
        {onExportExcel && (
          <button
            onClick={() => runExport("excel", onExportExcel)}
            disabled={exporting !== null}
            className="rounded px-2.5 py-1 text-[11px] font-medium"
            style={{ background: "var(--panel-raised)", color: "var(--text-secondary)" }}
            title="Download an Excel workbook (daily series, weights, contributions) for this run"
          >
            {exporting === "excel" ? "Exporting…" : "Export Excel"}
          </button>
        )}
      </div>
      {/* Print-only: the nav header showing app/section name is hidden in print (see
       * globals.css), so the tear sheet needs its own dated title to stand alone as a document. */}
      <div className="hidden text-[11px] print:block" style={{ color: "#000" }}>
        Heimdall — Backtest Tear Sheet — generated {new Date().toLocaleDateString()}
      </div>
      {diag && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
          <span>Ran in {diag.elapsed_seconds.toFixed(1)}s</span>
          {diag.effective_lookback_days > 0 && <span>· {diag.effective_lookback_days}d warmup buffer applied</span>}
          {diag.first_active_date && (
            <span>
              · series starts {diag.first_active_date} — leading days trimmed for insufficient
              warmup history before then
            </span>
          )}
          {diag.empty_weight_days > 0 && (
            <span style={{ color: emptyDayShare > 0.2 ? "var(--status-critical)" : "var(--text-muted)" }}>
              · {diag.empty_weight_days} of {result.series.length} rebalance days returned empty
              weights (insufficient history that day — often means the window starts before
              enough live Norgate price history exists for the signal&apos;s lookback; try an earlier
              start date or a larger WARMUP_DAYS / lookback)
            </span>
          )}
        </div>
      )}
      {showChart && <MultiSeriesChart series={chartSeries} height={220} />}

      {result.cost_totals && (
        <div className="grid gap-4 lg:grid-cols-2">
          <div>
            <div className="panel-label mb-3">Cost Waterfall (annualized)</div>
            <WaterfallChart items={waterfallItems} />
          </div>
          <div>
            <div className="panel-label mb-3">NAV &amp; Revolver Draw</div>
            <MultiSeriesChart series={navDollarSeries} height={140} valueFormat="dollar" />
          </div>
        </div>
      )}

      {result.margin_ledger_series && result.margin_ledger_series.length > 0 && (
        <div>
          <div className="panel-label mb-3">
            Cash &amp; Margin Breakdown (Reg T) — long/short market value, margin debit,
            revolver balance, free cash, escrow/margin-required/buying-power
          </div>
          <MultiSeriesChart series={marginBreakdownSeries} height={200} valueFormat="dollar" />
        </div>
      )}

      {result.margin_ledger_series && result.margin_ledger_series.length > 0 && result.cost_totals && (
        <div>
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

      {result.tax_summary && (
        <div>
          <div className="panel-label mb-3">Tax Summary (US federal estimate)</div>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <StatTile label="Short-Term Gain" value={dollar(result.tax_summary.realized_short_term_gain)} />
            <StatTile label="Long-Term Gain" value={dollar(result.tax_summary.realized_long_term_gain)} />
            <StatTile label="Dividend Income" value={dollar(result.tax_summary.dividend_income)} />
            <StatTile
              label="Wash-Sale Disallowed"
              value={dollar(result.tax_summary.wash_sale_disallowed_total)}
              tone={result.tax_summary.wash_sale_disallowed_total > 0 ? "bad" : "neutral"}
            />
            <StatTile label="Tax Owed" value={dollar(result.tax_summary.tax_owed)} tone="bad" />
            <StatTile label="After-Tax NAV" value={dollar(result.tax_summary.after_tax_nav)} />
            <StatTile label="After-Tax Return" value={pct(result.tax_summary.after_tax_return)} />
          </div>
          <p className="mt-2 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
            FIFO cost basis, short/long-term rates, wash-sale disallowance (26 U.S.C. §1091) —
            federal estimate only, no state/local unless an additional rate is set in Settings.
            See <code className="tabular">app/analytics/taxes.py</code> for the exact mechanics.
          </p>
        </div>
      )}

      {gm && nm && <ExPostAnalytics gm={gm} nm={nm} esm={result.exposure_scaled_net_metrics} />}

      {result.additional_benchmarks && result.additional_benchmarks.length > 0 && (
        <div>
          <div className="panel-label mb-3">Additional Benchmark Comparisons (net vs. each)</div>
          <div className="overflow-auto text-[12px]">
            <table className="w-full text-left">
              <thead>
                <tr className="panel-label">
                  <th className="pb-1.5 pr-4">Symbol</th>
                  <th className="pb-1.5 pr-4">Cum. Return</th>
                  <th className="pb-1.5 pr-4">Information Ratio</th>
                  <th className="pb-1.5 pr-4">Sharpe (benchmark)</th>
                  <th className="pb-1.5">Beta</th>
                </tr>
              </thead>
              <tbody>
                {result.additional_benchmarks.map((b) => (
                  <tr key={b.symbol} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                    <td className="py-1 pr-4" style={{ color: "var(--text-primary)" }}>{b.symbol}</td>
                    <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                      {pct(b.series.at(-1)?.cum_return)}
                    </td>
                    <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                      {num(b.metrics.information_ratio)}
                    </td>
                    <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                      {num(b.metrics.benchmark_sharpe)}
                    </td>
                    <td className="tabular py-1" style={{ color: "var(--text-secondary)" }}>
                      {num(b.metrics.beta)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {result.sector_attribution && Object.keys(result.sector_attribution).length > 0 && (
        <div>
          <div className="panel-label mb-3">Sector Attribution (Brinson-Fachler, vs. equal-weight index basket)</div>
          <div className="overflow-auto text-[12px]">
            <table className="w-full text-left">
              <thead>
                <tr className="panel-label">
                  <th className="pb-1.5 pr-4">Sector</th>
                  <th className="pb-1.5 pr-4">Allocation</th>
                  <th className="pb-1.5 pr-4">Selection</th>
                  <th className="pb-1.5 pr-4">Interaction</th>
                  <th className="pb-1.5">Total</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(result.sector_attribution).map(([sector, effects]) => (
                  <tr key={sector} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                    <td className="py-1 pr-4" style={{ color: "var(--text-primary)" }}>{sector}</td>
                    <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                      {pct(effects.allocation, 2)}
                    </td>
                    <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                      {pct(effects.selection, 2)}
                    </td>
                    <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                      {pct(effects.interaction, 2)}
                    </td>
                    <td className="tabular py-1" style={{ color: effects.total >= 0 ? "var(--status-good)" : "var(--status-critical)" }}>
                      {pct(effects.total, 2)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
            Requires an index universe (not a fixed symbol list) and a synced GICS classification
            live Norgate classification lookup when available.
            Benchmark weights are equal-weighted across the index&apos;s point-in-time constituents —
            Norgate&apos;s membership data doesn&apos;t disclose actual cap weights.
          </p>
        </div>
      )}

      {sectorExposureSeries.length > 0 && (
        <div>
          <div className="panel-label mb-3">Sector Exposure Drift</div>
          <MultiSeriesChart series={sectorExposureSeries} height={200} valueFormat="percent" />
          <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
            Portfolio sector weight at each rebalance — watch for a tilt drifting away from where
            it started, the standard institutional style-drift check. Requires a synced GICS
            classification cache.
          </p>
        </div>
      )}

      {result.liquidity && result.liquidity.length > 0 && (
        <div>
          <div className="panel-label mb-3">Liquidity — Days to Exit at 3% of 30-Day ADV</div>
          <div className="overflow-auto text-[12px]">
            <table className="w-full text-left">
              <thead>
                <tr className="panel-label">
                  <th className="pb-1.5 pr-4">Symbol</th>
                  <th className="pb-1.5 pr-4">Weight (final)</th>
                  <th className="pb-1.5">Days to Liquidate</th>
                </tr>
              </thead>
              <tbody>
                {[...result.liquidity]
                  .sort((a, b) => (b.days_to_liquidate ?? 0) - (a.days_to_liquidate ?? 0))
                  .map((p) => (
                    <tr key={p.symbol} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                      <td className="py-1 pr-4" style={{ color: "var(--text-primary)" }}>{p.symbol}</td>
                      <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                        {pct(p.weight, 1)}
                      </td>
                      <td
                        className="tabular py-1"
                        style={{
                          color:
                            p.days_to_liquidate === null
                              ? "var(--text-muted)"
                              : p.days_to_liquidate > 5
                                ? "var(--status-critical)"
                                : "var(--text-secondary)",
                        }}
                      >
                        {p.days_to_liquidate === null ? "—" : p.days_to_liquidate.toFixed(1)}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
            Days to fully exit the final rebalance&apos;s position in each name, capped at 3% of
            its own trailing 30-day average daily volume per day — a conservative institutional
            default, and a different question from the cost model&apos;s slippage bps (which
            prices market impact, not time).
          </p>
        </div>
      )}

      {result.factor_correlations && result.factor_correlations.length > 0 && (
        <div>
          <div className="panel-label mb-3">Correlation &amp; Crowding Risk (vs. factor proxy ETFs)</div>
          <div className="overflow-auto text-[12px]">
            <table className="w-full text-left">
              <thead>
                <tr className="panel-label">
                  <th className="pb-1.5 pr-4">Factor</th>
                  <th className="pb-1.5 pr-4">Proxy</th>
                  <th className="pb-1.5">Correlation (full window)</th>
                </tr>
              </thead>
              <tbody>
                {result.factor_correlations.map((f) => (
                  <tr key={f.symbol} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                    <td className="py-1 pr-4" style={{ color: "var(--text-primary)" }}>{f.factor_name}</td>
                    <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>{f.symbol}</td>
                    <td
                      className="tabular py-1"
                      style={{
                        color:
                          f.correlation !== null && Math.abs(f.correlation) > 0.7
                            ? "var(--status-critical)"
                            : "var(--text-secondary)",
                      }}
                    >
                      {num(f.correlation)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-[11px]" style={{ color: "var(--text-muted)" }}>
            High correlation to a widely-held single-factor ETF is a crowding flag — this
            strategy may be a relabeled bet on a factor everyone already owns, adding less
            diversification value than a standalone Sharpe number suggests.
          </p>
        </div>
      )}
    </div>
  );
}
