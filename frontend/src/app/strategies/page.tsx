"use client";

import { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost } from "@/lib/api";
import type { SavedStrategy } from "../components/StrategyPicker";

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

type UniverseMode = "symbols" | "index";

export default function StrategiesPage() {
  const [code, setCode] = useState(DEFAULT_CODE);
  const [universeMode, setUniverseMode] = useState<UniverseMode>("symbols");
  const [symbols, setSymbols] = useState("AAPL,MSFT");
  const [universeIndex, setUniverseIndex] = useState("Dow Jones Industrial Average");
  const [start, setStart] = useState("2024-08-01");
  const [end, setEnd] = useState("2024-08-15");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<RunResult | null>(null);

  const [strategyName, setStrategyName] = useState("");
  const [library, setLibrary] = useState<SavedStrategy[]>([]);
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");

  const loadLibrary = () => {
    apiGet<SavedStrategy[]>("/strategy-library").then(setLibrary).catch(() => setLibrary([]));
  };

  useEffect(() => {
    loadLibrary();
  }, []);

  const run = async () => {
    setRunning(true);
    setResult(null);
    try {
      const res = await apiPost<RunResult>("/strategies/run", {
        code,
        symbols: universeMode === "symbols" ? symbols.split(",").map((s) => s.trim()).filter(Boolean) : null,
        universe_index: universeMode === "index" ? universeIndex : null,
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

  const save = async () => {
    if (!strategyName.trim()) return;
    setSaveStatus("saving");
    try {
      await apiPost("/strategy-library", {
        name: strategyName.trim(),
        code,
        symbols: universeMode === "symbols" ? symbols.split(",").map((s) => s.trim()).filter(Boolean) : null,
        universe_index: universeMode === "index" ? universeIndex : null,
      });
      setSaveStatus("saved");
      setStrategyName("");
      loadLibrary();
    } catch {
      setSaveStatus("error");
    }
  };

  const loadStrategy = (s: SavedStrategy) => {
    setCode(s.code);
    if (s.universe_index) {
      setUniverseMode("index");
      setUniverseIndex(s.universe_index);
    } else {
      setUniverseMode("symbols");
      setSymbols((s.symbols ?? []).join(","));
    }
  };

  const removeStrategy = async (id: string) => {
    await apiDelete(`/strategy-library/${id}`);
    loadLibrary();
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

      <div className="grid gap-4 lg:grid-cols-[1fr_1fr_240px]">
        <div className="panel p-3">
          <div className="panel-label mb-2">Code</div>
          <textarea
            spellCheck={false}
            value={code}
            onChange={(e) => setCode(e.target.value)}
            className="tabular h-80 w-full resize-none border-0 bg-transparent text-[12.5px] leading-relaxed focus:outline-none"
            style={{ color: "var(--text-primary)" }}
          />

          <div className="mt-3 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <div className="mb-2 flex gap-2">
              <button
                onClick={() => setUniverseMode("symbols")}
                className="rounded px-2.5 py-1 text-[11px] font-medium"
                style={{
                  background: universeMode === "symbols" ? "var(--series-1)" : "var(--panel-raised)",
                  color: universeMode === "symbols" ? "var(--plane)" : "var(--text-secondary)",
                }}
              >
                Fixed symbols
              </button>
              <button
                onClick={() => setUniverseMode("index")}
                className="rounded px-2.5 py-1 text-[11px] font-medium"
                style={{
                  background: universeMode === "index" ? "var(--series-1)" : "var(--panel-raised)",
                  color: universeMode === "index" ? "var(--plane)" : "var(--text-secondary)",
                }}
              >
                Index universe
              </button>
            </div>

            {universeMode === "symbols" ? (
              <input className="input" value={symbols} onChange={(e) => setSymbols(e.target.value)} placeholder="Symbols, comma separated" />
            ) : (
              <input
                className="input"
                value={universeIndex}
                onChange={(e) => setUniverseIndex(e.target.value)}
                placeholder="e.g. Dow Jones Industrial Average"
              />
            )}
          </div>

          <div className="mt-3 grid grid-cols-2 gap-2">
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

          <div className="mt-3 flex items-center gap-2 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <input
              className="input"
              value={strategyName}
              onChange={(e) => setStrategyName(e.target.value)}
              placeholder="Strategy name"
            />
            <button onClick={save} className="btn-primary whitespace-nowrap">
              Save
            </button>
          </div>
          {saveStatus === "saved" && <p className="mt-1 text-[11px]" style={{ color: "var(--status-good)" }}>Saved to library</p>}
          {saveStatus === "error" && <p className="mt-1 text-[11px]" style={{ color: "var(--status-critical)" }}>Failed to save</p>}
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

        <div className="panel p-3">
          <div className="panel-label mb-2">Saved Strategies</div>
          {library.length === 0 && (
            <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>None yet.</p>
          )}
          <div className="grid gap-1">
            {library.map((s) => (
              <div key={s.id} className="rounded px-2 py-1.5" style={{ background: "var(--panel-raised)" }}>
                <div className="flex items-center justify-between">
                  <span className="text-[12px]" style={{ color: "var(--text-primary)" }}>{s.name}</span>
                </div>
                <div className="tabular mt-0.5 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                  {s.universe_index ?? (s.symbols ?? []).join(",")}
                </div>
                <div className="mt-1 flex gap-3">
                  <button onClick={() => loadStrategy(s)} className="text-[11px]" style={{ color: "var(--series-1)" }}>
                    Load
                  </button>
                  <button onClick={() => removeStrategy(s.id)} className="text-[11px]" style={{ color: "var(--status-critical)" }}>
                    Delete
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
