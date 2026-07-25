"use client";

import { useState } from "react";
import { apiPost } from "@/lib/api";
import { AllocationDial } from "../components/AllocationDial";
import { MultiSeriesChart, type NamedSeries } from "../components/MultiSeriesChart";
import { StatTile } from "../components/StatTile";

const SLEEVE_COLORS = ["#3987e5", "#199e70", "#c98500", "#d55181"];

type Sleeve = {
  id: string;
  name: string;
  symbols: string;
  code: string;
  weight: number;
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
    weight: 0.5,
  },
  {
    id: "2",
    name: "AAPL only",
    symbols: "AAPL",
    code: `def on_rebalance(snapshot):
    return {"AAPL": 1.0}
`,
    weight: 0.3,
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

type BlendResponse = {
  ok: boolean;
  gross_leverage: number;
  series: { date: string; blended_cum_return: number; benchmark_cum_return: number }[];
  sleeve_series: Record<string, { date: string; cum_return: number }[]>;
  metrics: Metrics | null;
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

export default function PortfolioPage() {
  const [sleeves, setSleeves] = useState<Sleeve[]>(DEFAULT_SLEEVES);
  const [benchmark, setBenchmark] = useState("SPY");
  const [start, setStart] = useState("2024-08-01");
  const [end, setEnd] = useState("2024-09-15");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<BlendResponse | null>(null);

  const updateSleeve = (id: string, patch: Partial<Sleeve>) => {
    setSleeves((prev) => prev.map((s) => (s.id === id ? { ...s, ...patch } : s)));
  };

  const addSleeve = () => {
    setSleeves((prev) => [
      ...prev,
      {
        id: crypto.randomUUID(),
        name: `Sleeve ${prev.length + 1}`,
        symbols: "SPY",
        code: `def on_rebalance(snapshot):\n    return {"SPY": 1.0}\n`,
        weight: 0.2,
      },
    ]);
  };

  const removeSleeve = (id: string) => {
    setSleeves((prev) => prev.filter((s) => s.id !== id));
  };

  const run = async () => {
    setRunning(true);
    try {
      const res = await apiPost<BlendResponse>("/portfolio/backtest", {
        sleeves: sleeves.map((s) => ({
          name: s.name,
          code: s.code,
          symbols: s.symbols.split(",").map((x) => x.trim()).filter(Boolean),
          weight: s.weight,
        })),
        benchmark_symbol: benchmark,
        start,
        end,
      });
      setResult(res);
    } catch (e) {
      setResult({ ok: false, gross_leverage: 0, series: [], sleeve_series: {}, metrics: null, error: String(e) });
    } finally {
      setRunning(false);
    }
  };

  const grossLeverage = sleeves.reduce((sum, s) => sum + Math.abs(s.weight), 0);

  const chartSeries: NamedSeries[] = [];
  if (result?.ok) {
    chartSeries.push({
      name: "Blended portfolio",
      color: "#ffffff",
      points: result.series.map((p) => ({ date: p.date, value: p.blended_cum_return })),
    });
    chartSeries.push({
      name: `Benchmark (${benchmark})`,
      color: "#d95926",
      points: result.series.map((p) => ({ date: p.date, value: p.benchmark_cum_return })),
    });
    Object.entries(result.sleeve_series).forEach(([name, points], i) => {
      chartSeries.push({
        name,
        color: SLEEVE_COLORS[i % SLEEVE_COLORS.length],
        points: points.map((p) => ({ date: p.date, value: p.cum_return })),
      });
    });
  }

  return (
    <div>
      <div className="mb-4 flex items-baseline justify-between">
        <h1 className="text-sm font-semibold tracking-tight">Portfolio Builder</h1>
        <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
          Mix multiple alpha sleeves, dial in allocations, see the blended result vs beta.
        </p>
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_320px]">
        <div className="panel p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="panel-label">Sleeves</div>
            <div className="tabular text-[11px]" style={{ color: "var(--text-muted)" }}>
              Gross leverage: <span style={{ color: "var(--text-primary)" }}>{grossLeverage.toFixed(2)}x</span>
            </div>
          </div>

          <div className="grid gap-3">
            {sleeves.map((sleeve, i) => (
              <div
                key={sleeve.id}
                className="grid grid-cols-[64px_1fr_auto] items-start gap-3 border-t pt-3 first:border-t-0 first:pt-0"
                style={{ borderColor: "var(--gridline)" }}
              >
                <AllocationDial
                  label={sleeve.name}
                  value={sleeve.weight}
                  min={0}
                  max={1}
                  step={0.05}
                  color={SLEEVE_COLORS[i % SLEEVE_COLORS.length]}
                  onChange={(v) => updateSleeve(sleeve.id, { weight: v })}
                />
                <div className="grid gap-1.5">
                  <input
                    className="input"
                    value={sleeve.name}
                    onChange={(e) => updateSleeve(sleeve.id, { name: e.target.value })}
                  />
                  <input
                    className="input"
                    value={sleeve.symbols}
                    onChange={(e) => updateSleeve(sleeve.id, { symbols: e.target.value })}
                    placeholder="Symbols, comma separated"
                  />
                  <textarea
                    spellCheck={false}
                    value={sleeve.code}
                    onChange={(e) => updateSleeve(sleeve.id, { code: e.target.value })}
                    className="tabular h-16 w-full resize-none rounded border p-2 text-[11px] leading-snug"
                    style={{ borderColor: "var(--border)", background: "var(--plane)", color: "var(--text-primary)" }}
                  />
                </div>
                <button
                  onClick={() => removeSleeve(sleeve.id)}
                  className="text-[11px]"
                  style={{ color: "var(--status-critical)" }}
                >
                  Remove
                </button>
              </div>
            ))}
          </div>

          <button
            onClick={addSleeve}
            className="mt-3 text-[11px] font-medium"
            style={{ color: "var(--series-1)" }}
          >
            + Add sleeve
          </button>

          <div className="mt-4 grid grid-cols-3 gap-2 border-t pt-3" style={{ borderColor: "var(--border)" }}>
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

          <button onClick={run} disabled={running} className="btn-primary mt-3">
            {running ? "Running…" : "Run blend"}
          </button>
        </div>

        <div className="panel p-4">
          <div className="panel-label mb-3">Blended vs Benchmark</div>
          {!result && <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>No run yet.</p>}
          {result && !result.ok && (
            <p className="whitespace-pre-wrap text-[12px]" style={{ color: "var(--status-critical)" }}>
              {result.error}
            </p>
          )}
          {result && result.ok && <MultiSeriesChart series={chartSeries} height={220} />}
        </div>
      </div>

      {result && result.ok && result.metrics && (
        <div className="panel mt-4 p-4">
          <div className="panel-label mb-4">Blended Ex Post Analytics</div>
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
