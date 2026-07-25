"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { apiGet, apiPost } from "@/lib/api";
import { MultiSeriesChart, type NamedSeries } from "./components/MultiSeriesChart";
import { StatTile } from "./components/StatTile";
import type { SavedStrategy } from "./components/StrategyPicker";
import { WaterfallChart, type WaterfallItem } from "./components/WaterfallChart";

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

type BacktestResponse = {
  ok: boolean;
  series: { date: string; gross_cum_return: number; net_cum_return: number; benchmark_cum_return: number }[];
  gross_metrics: Metrics | null;
  net_metrics: Metrics | null;
  cost_totals: CostTotals | null;
  leverage_series: LeveragePoint[];
  error: string | null;
};

type EngineSettings = { aum: number };

function pct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}
function num(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined) return "—";
  return v.toFixed(digits);
}
function dollars(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return `$${(v / 1_000_000).toFixed(2)}M`;
}
function annualize(cumReturn: number, nDays: number): number {
  const years = Math.max(nDays / 252, 1 / 252);
  return Math.pow(1 + cumReturn, 1 / years) - 1;
}

export default function Home() {
  const [result, setResult] = useState<BacktestResponse | null>(null);
  const [settings, setSettings] = useState<EngineSettings | null>(null);
  const [library, setLibrary] = useState<SavedStrategy[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    apiGet<EngineSettings>("/settings").then(setSettings).catch(() => {});
    apiGet<SavedStrategy[]>("/strategy-library").then(setLibrary).catch(() => setLibrary([]));
    apiPost<BacktestResponse>("/backtest/run", {
      code: DEFAULT_CODE,
      symbols: ["AAPL", "MSFT"],
      benchmark_symbol: "SPY",
      start: "2024-08-01",
      end: "2025-07-20",
    })
      .then(setResult)
      .catch((e) =>
        setResult({ ok: false, series: [], gross_metrics: null, net_metrics: null, cost_totals: null, leverage_series: [], error: String(e) })
      )
      .finally(() => setLoading(false));
  }, []);

  const gm = result?.gross_metrics;
  const nm = result?.net_metrics;
  const lastLeverage = result?.ok ? result.leverage_series.at(-1) : undefined;
  const lastSeries = result?.ok ? result.series.at(-1) : undefined;

  const chartSeries: NamedSeries[] = result?.ok
    ? [
        { name: "Net (after costs)", color: "#ffffff", points: result.series.map((p) => ({ date: p.date, value: p.net_cum_return })) },
        { name: "Gross", color: "#3987e5", points: result.series.map((p) => ({ date: p.date, value: p.gross_cum_return })) },
        { name: "Benchmark (SPY)", color: "#d95926", points: result.series.map((p) => ({ date: p.date, value: p.benchmark_cum_return })) },
      ]
    : [];

  const waterfallItems: WaterfallItem[] =
    result?.ok && result.cost_totals && result.series.length > 0
      ? (() => {
          const n = result.series.length;
          const grossAnn = annualize(result.series[n - 1].gross_cum_return, n);
          const netAnn = annualize(result.series[n - 1].net_cum_return, n);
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
        { name: "Revolver drawn", color: "#e66767", points: result.leverage_series.map((p) => ({ date: p.date, value: p.revolver_draw })) },
      ]
    : [];

  return (
    <div className="grid gap-4">
      <div className="grid grid-cols-3 gap-4 sm:grid-cols-6">
        <StatTile label="AUM" value={settings ? dollars(settings.aum) : "—"} />
        <StatTile
          label="Gross Exposure"
          value={lastLeverage ? `${dollars(lastLeverage.leverage_ratio * lastLeverage.nav)} (${lastLeverage.leverage_ratio.toFixed(2)}x)` : "—"}
        />
        <StatTile label="Revolver Drawn" value={lastLeverage ? dollars(lastLeverage.revolver_draw) : "—"} tone={lastLeverage && lastLeverage.revolver_draw > 0 ? "bad" : "neutral"} />
        <StatTile label="Net Return (period)" value={lastSeries ? pct(lastSeries.net_cum_return) : "—"} tone={lastSeries && lastSeries.net_cum_return >= 0 ? "good" : "bad"} />
        <StatTile label="vs Benchmark (period)" value={lastSeries ? pct(lastSeries.benchmark_cum_return) : "—"} />
        <StatTile label="Active (net, period)" value={lastSeries ? pct(lastSeries.net_cum_return - lastSeries.benchmark_cum_return) : "—"} tone={lastSeries && lastSeries.net_cum_return - lastSeries.benchmark_cum_return >= 0 ? "good" : "bad"} />
      </div>

      <div className="grid grid-cols-4 gap-4">
        <div className="panel col-span-4 p-4 lg:col-span-3">
          <div className="mb-3 flex items-center justify-between">
            <div className="panel-label">Alpha vs Beta — Gross, Net, and Benchmark</div>
            {loading && <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>loading…</span>}
          </div>
          {result && !result.ok && (
            <p className="text-sm" style={{ color: "var(--status-critical)" }}>
              {result.error}
            </p>
          )}
          {result && result.ok && <MultiSeriesChart series={chartSeries} height={260} />}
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

      {result?.ok && (
        <div className="grid gap-4 lg:grid-cols-2">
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

      {result?.ok && gm && nm && (
        <div className="panel p-4">
          <div className="panel-label mb-4">Ex Post Analytics — Net vs Gross</div>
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

      <div className="panel p-4">
        <div className="mb-3 flex items-center justify-between">
          <div className="panel-label">Saved Strategies</div>
          <Link href="/strategies" className="text-[11px] font-medium" style={{ color: "var(--series-1)" }}>
            Open Strategy Console →
          </Link>
        </div>
        {library.length === 0 ? (
          <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>
            None saved yet — build one in the Strategy Console, then mix them in Portfolio Builder or Risk &amp; Optimization.
          </p>
        ) : (
          <div className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
            {library.map((s) => (
              <div key={s.id} className="rounded px-2.5 py-2" style={{ background: "var(--panel-raised)" }}>
                <div className="text-[12px]" style={{ color: "var(--text-primary)" }}>{s.name}</div>
                <div className="tabular mt-0.5 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                  {s.universe_index ?? (s.symbols ?? []).join(",")}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
