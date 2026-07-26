"use client";

import { MultiSeriesChart, type NamedSeries } from "./MultiSeriesChart";
import { StatTile } from "./StatTile";
import { WaterfallChart, type WaterfallItem } from "./WaterfallChart";

export type Metrics = {
  information_ratio: number | null;
  tracking_error: number | null;
  active_return_annualized: number | null;
  hit_rate: number | null;
  max_drawdown: number | null;
  sharpe: number | null;
  benchmark_sharpe?: number | null;
};

export type CostTotals = {
  total_commission: number;
  total_slippage: number;
  total_financing: number;
  total_mer: number;
  trading_expense_ratio_annualized: number;
  financing_expense_ratio_annualized: number;
  mer_realized_annualized: number;
  total_expense_ratio_annualized: number;
};

export type LeveragePoint = { date: string; nav: number; leverage_ratio: number; revolver_draw: number };

export type BacktestSeriesPoint = {
  date: string;
  gross_cum_return: number;
  net_cum_return: number;
  benchmark_cum_return: number;
};

export type BacktestResultShape = {
  ok: boolean;
  series: BacktestSeriesPoint[];
  gross_metrics: Metrics | null;
  net_metrics: Metrics | null;
  cost_totals: CostTotals | null;
  leverage_series: LeveragePoint[];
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
            { label: "MER", value: -ct.mer_realized_annualized, tone: "bad" },
            { label: "Net return (ann.)", value: netAnn, tone: netAnn >= 0 ? "good" : "bad" },
          ] as WaterfallItem[];
        })()
      : [];

  const navDollarSeries: NamedSeries[] = [
    { name: "NAV", color: "#3987e5", points: result.leverage_series.map((p) => ({ date: p.date, value: p.nav })) },
    { name: "Revolver drawn", color: "#e66767", points: result.leverage_series.map((p) => ({ date: p.date, value: p.revolver_draw })) },
  ];

  return (
    <div className="grid gap-4">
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

      {gm && nm && (
        <div>
          <div className="panel-label mb-3">Ex Post Analytics — Net vs Gross</div>
          <div className="grid grid-cols-3 gap-6 sm:grid-cols-6">
            <StatTile label="Information Ratio (net)" value={num(nm.information_ratio)} />
            <StatTile label="Tracking Error (net)" value={pct(nm.tracking_error)} />
            <StatTile label="Active Return (net, ann.)" value={pct(nm.active_return_annualized)} tone={nm.active_return_annualized && nm.active_return_annualized > 0 ? "good" : "bad"} />
            <StatTile label="Hit Rate (net)" value={pct(nm.hit_rate)} />
            <StatTile label="Max Drawdown (net)" value={pct(nm.max_drawdown)} tone="bad" />
            <StatTile label="Sharpe (net)" value={num(nm.sharpe)} />
          </div>
          <div className="mt-3 grid grid-cols-3 gap-6 border-t pt-3 sm:grid-cols-6" style={{ borderColor: "var(--gridline)" }}>
            <StatTile label="Information Ratio (gross)" value={num(gm.information_ratio)} />
            <StatTile label="Sharpe (gross)" value={num(gm.sharpe)} />
          </div>
        </div>
      )}
    </div>
  );
}
