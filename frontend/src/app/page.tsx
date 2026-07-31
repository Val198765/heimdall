"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { apiGet, apiPost, downloadFile } from "@/lib/api";
import { BacktestResultPanel, buildChartSeries, type BacktestResultShape } from "./components/BacktestResultPanel";
import { MultiSeriesChart } from "./components/MultiSeriesChart";
import { StatTile } from "./components/StatTile";
import type { SavedStrategy } from "./components/StrategyPicker";

const DEFAULT_CODE = `def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
`;

type EngineSettings = { aum: number };

function pct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}
function dollars(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return `$${(v / 1_000_000).toFixed(2)}M`;
}

const DEMO_STRATEGY_ID = "__demo__";

export default function Home() {
  const [result, setResult] = useState<BacktestResultShape | null>(null);
  const [settings, setSettings] = useState<EngineSettings | null>(null);
  const [library, setLibrary] = useState<SavedStrategy[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedId, setSelectedId] = useState(DEMO_STRATEGY_ID);
  const [benchmark, setBenchmark] = useState("SPY");
  const [start, setStart] = useState("2024-08-01");
  const [end, setEnd] = useState("2025-07-20");

  const buildBacktestRequest = (strategyId: string) => {
    const strategy = library.find((s) => s.id === strategyId);
    const body =
      strategyId === DEMO_STRATEGY_ID || !strategy
        ? { code: DEFAULT_CODE, symbols: ["AAPL", "MSFT"], universe_index: null }
        : { code: strategy.code, symbols: strategy.symbols, universe_index: strategy.universe_index };
    return { ...body, benchmark_symbol: benchmark, start, end };
  };

  const runBacktest = async (strategyId: string) => {
    setLoading(true);
    try {
      const res = await apiPost<BacktestResultShape>("/backtest/run", buildBacktestRequest(strategyId));
      setResult(res);
    } catch (e) {
      setResult({ ok: false, series: [], gross_metrics: null, net_metrics: null, cost_totals: null, leverage_series: [], error: String(e) });
    } finally {
      setLoading(false);
    }
  };

  const selectAndRun = (strategyId: string) => {
    setSelectedId(strategyId);
    runBacktest(strategyId);
  };

  useEffect(() => {
    apiGet<EngineSettings>("/settings").then(setSettings).catch(() => {});
    apiGet<SavedStrategy[]>("/strategy-library").then(setLibrary).catch(() => setLibrary([]));
    // Deferred to a microtask so the initial `setLoading(true)` inside `runBacktest` doesn't
    // fire synchronously within the effect body (react-hooks/set-state-in-effect).
    void Promise.resolve().then(() => runBacktest(DEMO_STRATEGY_ID));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const lastLeverage = result?.ok ? result.leverage_series.at(-1) : undefined;
  const lastSeries = result?.ok ? result.series.at(-1) : undefined;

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

      <div className="panel p-3">
        <div className="grid grid-cols-2 gap-2 lg:grid-cols-5">
          <label className="block lg:col-span-2">
            <span className="panel-label mb-1 block">Strategy</span>
            <select
              className="input"
              value={selectedId}
              onChange={(e) => setSelectedId(e.target.value)}
            >
              <option value={DEMO_STRATEGY_ID}>Demo — Equal-weight AAPL/MSFT</option>
              {library.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">Benchmark</span>
            <input className="input" value={benchmark} onChange={(e) => setBenchmark(e.target.value)} />
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">Start</span>
            <input type="date" className="input" value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="block">
            <span className="panel-label mb-1 block">End</span>
            <input type="date" className="input" value={end} onChange={(e) => setEnd(e.target.value)} />
          </label>
        </div>
        <button onClick={() => runBacktest(selectedId)} disabled={loading} className="btn-primary mt-3">
          {loading ? "Running…" : "Run"}
        </button>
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
          {result && result.ok && <MultiSeriesChart series={buildChartSeries(result, `Benchmark (${benchmark})`)} height={260} />}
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
        <div className="panel p-4">
          <BacktestResultPanel
            result={result}
            showChart={false}
            onExportPdf={() => downloadFile("/backtest/run/report/pdf", buildBacktestRequest(selectedId), "tear_sheet.pdf")}
            onExportExcel={() => downloadFile("/backtest/run/report/excel", buildBacktestRequest(selectedId), "tear_sheet.xlsx")}
          />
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
              <button
                key={s.id}
                onClick={() => selectAndRun(s.id)}
                className="rounded px-2.5 py-2 text-left"
                style={{
                  background: selectedId === s.id ? "var(--series-1)" : "var(--panel-raised)",
                }}
              >
                <div
                  className="text-[12px]"
                  style={{ color: selectedId === s.id ? "var(--plane)" : "var(--text-primary)" }}
                >
                  {s.name}
                </div>
                <div
                  className="tabular mt-0.5 text-[10.5px]"
                  style={{ color: selectedId === s.id ? "var(--plane)" : "var(--text-muted)" }}
                >
                  {s.universe_index ?? (s.symbols ?? []).join(",")}
                </div>
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
