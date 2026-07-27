"use client";

import { useState } from "react";
import { MultiSeriesChart, type NamedSeries } from "./MultiSeriesChart";
import { StatTile } from "./StatTile";
import { WaterfallChart, type WaterfallItem } from "./WaterfallChart";

export type Metrics = {
  information_ratio: number | null;
  tracking_error: number | null;
  active_return_annualized: number | null;
  hit_rate: number | null;
  max_drawdown: number | null;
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
};

export type LeveragePoint = { date: string; nav: number; leverage_ratio: number; revolver_draw: number };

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

export type Diagnostics = {
  elapsed_seconds: number;
  empty_weight_days: number;
  effective_lookback_days: number;
};

export type BacktestResultShape = {
  ok: boolean;
  series: BacktestSeriesPoint[];
  gross_metrics: Metrics | null;
  net_metrics: Metrics | null;
  cost_totals: CostTotals | null;
  leverage_series: LeveragePoint[];
  additional_benchmarks?: BenchmarkComparison[];
  sector_attribution?: Record<string, SectorAttribution>;
  diagnostics?: Diagnostics | null;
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
    ],
  },
  {
    label: "Risk & Drawdown",
    metrics: [
      { key: "max_drawdown", label: "Max Drawdown", format: "pct", goodDelta: "positive", baseTone: () => "bad" },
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
function ExPostAnalytics({ gm, nm }: { gm: Metrics; nm: Metrics }) {
  const [mode, setMode] = useState<"gross" | "net">("net");
  const active = mode === "gross" ? gm : nm;

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <div className="panel-label">Ex Post Analytics</div>
        <div className="flex gap-1">
          {(["gross", "net"] as const).map((m) => (
            <button
              key={m}
              onClick={() => setMode(m)}
              className="rounded px-2.5 py-1 text-[11px] font-medium capitalize"
              style={{
                background: mode === m ? "var(--series-1)" : "var(--panel-raised)",
                color: mode === m ? "var(--plane)" : "var(--text-secondary)",
              }}
            >
              {m}
            </button>
          ))}
        </div>
      </div>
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
                      label={`${m.label} (${mode})`}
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
        Benchmark Sharpe: {num(gm.benchmark_sharpe)} (same under gross and net — computed from the
        benchmark&apos;s own returns, unaffected by this fund&apos;s costs).
      </p>
    </div>
  );
}

/** Shared so a page that renders its own chart layout (Overview's chart + Layers side panel)
 * can still build the same three named series `BacktestResultPanel` would use internally. */
export function buildChartSeries(result: BacktestResultShape, benchmarkLabel = "Benchmark"): NamedSeries[] {
  return [
    { name: "Net (after costs)", color: "#ffffff", points: result.series.map((p) => ({ date: p.date, value: p.net_cum_return })) },
    { name: "Gross", color: "#3987e5", points: result.series.map((p) => ({ date: p.date, value: p.gross_cum_return })) },
    { name: benchmarkLabel, color: "#d95926", points: result.series.map((p) => ({ date: p.date, value: p.benchmark_cum_return })) },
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
}: {
  result: BacktestResultShape | null;
  benchmarkLabel?: string;
  /** Set false when the host page renders its own chart layout (e.g. Overview's chart +
   * Layers side panel) and only wants the waterfall/NAV/metrics blocks from here. */
  showChart?: boolean;
}) {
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

  const navDollarSeries: NamedSeries[] = [
    { name: "NAV", color: "#3987e5", points: result.leverage_series.map((p) => ({ date: p.date, value: p.nav })) },
    { name: "Revolver drawn", color: "#e66767", points: result.leverage_series.map((p) => ({ date: p.date, value: p.revolver_draw })) },
  ];

  const diag = result.diagnostics;
  const emptyDayShare = diag && diag.empty_weight_days > 0 ? diag.empty_weight_days / (result.series.length || 1) : 0;

  return (
    <div className="grid gap-4">
      {diag && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
          <span>Ran in {diag.elapsed_seconds.toFixed(1)}s</span>
          {diag.effective_lookback_days > 0 && <span>· {diag.effective_lookback_days}d warmup buffer applied</span>}
          {diag.empty_weight_days > 0 && (
            <span style={{ color: emptyDayShare > 0.2 ? "var(--status-critical)" : "var(--text-muted)" }}>
              · {diag.empty_weight_days} of {result.series.length} rebalance days returned empty
              weights (insufficient history that day — often means the window starts before
              enough cached price history exists for the signal&apos;s lookback; see Settings &gt;
              Data Cache Coverage for the earliest cached bar)
            </span>
          )}
        </div>
      )}
      {showChart && <MultiSeriesChart series={buildChartSeries(result, benchmarkLabel)} height={220} />}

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

      {gm && nm && <ExPostAnalytics gm={gm} nm={nm} />}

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
            cache (<code className="tabular">scripts/sync_norgate_cache.py --sync-classifications</code>).
            Benchmark weights are equal-weighted across the index&apos;s point-in-time constituents —
            Norgate&apos;s membership data doesn&apos;t disclose actual cap weights.
          </p>
        </div>
      )}
    </div>
  );
}
