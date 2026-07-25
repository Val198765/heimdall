"use client";

import { useState } from "react";
import { apiPost } from "@/lib/api";

const DEFAULT_CODE = `# on_rebalance receives a MarketSnapshot (as_of date, bars per symbol
# with all history up to and including that date) and returns target weights.
# This same function shape runs in backtest and, later, live.

def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
`;

type RunResult = {
  ok: boolean;
  results: { date: string; weights: Record<string, number> }[];
  error: string | null;
};

export default function StrategiesPage() {
  const [code, setCode] = useState(DEFAULT_CODE);
  const [symbols, setSymbols] = useState("AAPL,MSFT");
  const [start, setStart] = useState("2024-08-01");
  const [end, setEnd] = useState("2024-08-15");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<RunResult | null>(null);

  const run = async () => {
    setRunning(true);
    setResult(null);
    try {
      const res = await apiPost<RunResult>("/strategies/run", {
        code,
        symbols: symbols.split(",").map((s) => s.trim()).filter(Boolean),
        start,
        end,
      });
      setResult(res);
    } catch (e) {
      setResult({ ok: false, results: [], error: String(e) });
    } finally {
      setRunning(false);
    }
  };

  return (
    <div>
      <div className="mb-4 flex items-baseline justify-between">
        <h1 className="text-sm font-semibold tracking-tight">Strategy Console</h1>
        <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
          <code className="tabular" style={{ color: "var(--series-1)" }}>on_rebalance</code>{" "}
          runs the same in backtest and, eventually, live.
        </p>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <div className="panel p-3">
          <div className="panel-label mb-2">Code</div>
          <textarea
            spellCheck={false}
            value={code}
            onChange={(e) => setCode(e.target.value)}
            className="tabular h-80 w-full resize-none border-0 bg-transparent text-[12.5px] leading-relaxed focus:outline-none"
            style={{ color: "var(--text-primary)" }}
          />

          <div className="mt-3 grid grid-cols-3 gap-2 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <label className="block">
              <span className="panel-label mb-1 block">Symbols</span>
              <input className="input" value={symbols} onChange={(e) => setSymbols(e.target.value)} />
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
            {running ? "Running…" : "Run strategy"}
          </button>
        </div>

        <div className="panel p-3">
          <div className="panel-label mb-2">Output</div>
          {!result && <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>No run yet.</p>}
          {result && !result.ok && (
            <p className="whitespace-pre-wrap text-[12px]" style={{ color: "var(--status-critical)" }}>
              {result.error}
            </p>
          )}
          {result && result.ok && (
            <div className="max-h-96 overflow-auto text-[12px]">
              <table className="w-full text-left">
                <thead>
                  <tr className="panel-label">
                    <th className="pb-1.5 pr-4">Date</th>
                    <th className="pb-1.5">Weights</th>
                  </tr>
                </thead>
                <tbody>
                  {result.results.map((r) => (
                    <tr key={r.date} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                      <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>{r.date}</td>
                      <td className="tabular py-1" style={{ color: "var(--text-primary)" }}>
                        {Object.entries(r.weights)
                          .map(([s, w]) => `${s}: ${w.toFixed(4)}`)
                          .join("  ")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
