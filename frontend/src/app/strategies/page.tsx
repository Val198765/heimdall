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
      <h1 className="text-2xl font-semibold tracking-tight">Strategy Console</h1>
      <p className="mt-2 max-w-2xl text-sm text-zinc-400">
        Write a strategy against real Norgate data and run it here. The same{" "}
        <code className="rounded bg-zinc-800 px-1 py-0.5 text-xs">on_rebalance</code>{" "}
        function shape is what runs in backtest and, eventually, live.
      </p>

      <div className="mt-8 grid gap-6 lg:grid-cols-2">
        <div>
          <textarea
            spellCheck={false}
            value={code}
            onChange={(e) => setCode(e.target.value)}
            className="h-96 w-full rounded-lg border border-zinc-800 bg-zinc-900 p-4 font-mono text-sm text-zinc-100 focus:border-zinc-600 focus:outline-none"
          />

          <div className="mt-4 grid grid-cols-3 gap-3">
            <label className="block">
              <span className="mb-1 block text-xs uppercase tracking-widest text-zinc-500">
                Symbols
              </span>
              <input
                className="input"
                value={symbols}
                onChange={(e) => setSymbols(e.target.value)}
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs uppercase tracking-widest text-zinc-500">
                Start
              </span>
              <input
                type="date"
                className="input"
                value={start}
                onChange={(e) => setStart(e.target.value)}
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs uppercase tracking-widest text-zinc-500">
                End
              </span>
              <input
                type="date"
                className="input"
                value={end}
                onChange={(e) => setEnd(e.target.value)}
              />
            </label>
          </div>

          <button
            onClick={run}
            disabled={running}
            className="mt-4 rounded-md bg-zinc-100 px-4 py-2 text-sm font-medium text-zinc-900 hover:bg-white disabled:opacity-50"
          >
            {running ? "Running…" : "Run strategy"}
          </button>
        </div>

        <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-4">
          <div className="text-xs uppercase tracking-widest text-zinc-500">Output</div>
          {!result && <p className="mt-3 text-sm text-zinc-500">No run yet.</p>}
          {result && !result.ok && (
            <p className="mt-3 whitespace-pre-wrap text-sm text-red-400">{result.error}</p>
          )}
          {result && result.ok && (
            <div className="mt-3 max-h-96 overflow-auto text-sm">
              <table className="w-full text-left">
                <thead>
                  <tr className="text-xs uppercase tracking-widest text-zinc-500">
                    <th className="pb-2 pr-4">Date</th>
                    <th className="pb-2">Weights</th>
                  </tr>
                </thead>
                <tbody>
                  {result.results.map((r) => (
                    <tr key={r.date} className="border-t border-zinc-800">
                      <td className="py-1.5 pr-4 tabular-nums text-zinc-400">{r.date}</td>
                      <td className="py-1.5 font-mono text-xs text-zinc-300">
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
