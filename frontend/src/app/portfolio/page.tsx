"use client";

import { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost } from "@/lib/api";
import { AllocationDial } from "../components/AllocationDial";
import {
  BacktestResultPanel,
  type BacktestResultShape,
  type BenchmarkComparison,
  type CostTotals,
  type Diagnostics,
  type LeveragePoint,
  type Metrics,
} from "../components/BacktestResultPanel";
import { MultiSeriesChart, type NamedSeries } from "../components/MultiSeriesChart";
import { StrategyPicker, type SavedStrategy } from "../components/StrategyPicker";
import { SymbolTypeahead } from "../components/SymbolTypeahead";
import { UniversePicker } from "../components/UniversePicker";

const SLEEVE_COLORS = ["#3987e5", "#199e70", "#c98500", "#d55181", "#9085e9", "#e66767"];

type Sleeve = {
  id: string;
  name: string;
  mode: "symbols" | "index";
  symbols: string;
  universeIndex: string;
  code: string;
  weight: number;
  enforceMembershipEligibility: boolean;
};

const DEFAULT_SLEEVES: Sleeve[] = [
  {
    id: "1",
    name: "Mega-cap tech EW",
    mode: "symbols",
    symbols: "AAPL,MSFT",
    universeIndex: "",
    code: `def on_rebalance(snapshot):
    s = list(snapshot.bars.keys())
    w = 1.0 / len(s)
    return {x: w for x in s}
`,
    weight: 0.5,
    enforceMembershipEligibility: false,
  },
  {
    id: "2",
    name: "AAPL only",
    mode: "symbols",
    symbols: "AAPL",
    universeIndex: "",
    code: `def on_rebalance(snapshot):
    return {"AAPL": 1.0}
`,
    weight: 0.3,
    enforceMembershipEligibility: false,
  },
];

type SavedPortfolioSleeve = {
  name: string;
  code: string;
  symbols: string[] | null;
  universe_index: string | null;
  weight: number;
  enforce_membership_eligibility?: boolean;
};

type SavedPortfolio = {
  id: string;
  name: string;
  benchmark_symbol: string;
  compare_benchmark_symbols: string[];
  sleeves: SavedPortfolioSleeve[];
};

type BlendResponse = {
  ok: boolean;
  capital_allocation_leverage: number;
  series: { date: string; blended_gross_cum_return: number; blended_net_cum_return: number; benchmark_cum_return: number }[];
  sleeve_series: Record<string, { date: string; cum_return: number }[]>;
  gross_metrics: Metrics | null;
  net_metrics: Metrics | null;
  cost_totals: CostTotals | null;
  leverage_series: LeveragePoint[];
  additional_benchmarks?: BenchmarkComparison[];
  diagnostics?: Diagnostics | null;
  error: string | null;
};

/** BacktestResultPanel expects `gross_cum_return`/`net_cum_return` (the single-strategy field
 * names); a blend's series carries the same numbers under `blended_*` names since it's also
 * tracking sleeve-count and per-sleeve series alongside. Remapped here rather than renaming
 * either side, so each response shape stays named for what it actually is. */
function toBacktestResultShape(result: BlendResponse): BacktestResultShape {
  return {
    ok: result.ok,
    series: result.series.map((p) => ({
      date: p.date,
      gross_cum_return: p.blended_gross_cum_return,
      net_cum_return: p.blended_net_cum_return,
      benchmark_cum_return: p.benchmark_cum_return,
    })),
    gross_metrics: result.gross_metrics,
    net_metrics: result.net_metrics,
    cost_totals: result.cost_totals,
    leverage_series: result.leverage_series,
    additional_benchmarks: result.additional_benchmarks,
    diagnostics: result.diagnostics,
    error: result.error,
  };
}

export default function PortfolioPage() {
  const [sleeves, setSleeves] = useState<Sleeve[]>(DEFAULT_SLEEVES);
  const [benchmark, setBenchmark] = useState("SPY");
  const [compareBenchmarks, setCompareBenchmarks] = useState("");
  const [start, setStart] = useState("2024-08-01");
  const [end, setEnd] = useState("2024-09-15");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<BlendResponse | null>(null);

  const [portfolioName, setPortfolioName] = useState("");
  const [portfolioLibrary, setPortfolioLibrary] = useState<SavedPortfolio[]>([]);
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");

  const loadPortfolioLibrary = () => {
    apiGet<SavedPortfolio[]>("/portfolio-library").then(setPortfolioLibrary).catch(() => setPortfolioLibrary([]));
  };

  useEffect(() => {
    loadPortfolioLibrary();
  }, []);

  const savePortfolio = async () => {
    if (!portfolioName.trim()) return;
    setSaveStatus("saving");
    try {
      await apiPost("/portfolio-library", {
        name: portfolioName.trim(),
        benchmark_symbol: benchmark,
        compare_benchmark_symbols: compareBenchmarks.split(",").map((s) => s.trim()).filter(Boolean),
        sleeves: sleeves.map((s) => ({
          name: s.name,
          code: s.code,
          symbols: s.mode === "symbols" ? s.symbols.split(",").map((x) => x.trim()).filter(Boolean) : null,
          universe_index: s.mode === "index" ? s.universeIndex : null,
          weight: s.weight,
          enforce_membership_eligibility: s.mode === "index" ? s.enforceMembershipEligibility : false,
        })),
      });
      setSaveStatus("saved");
      setPortfolioName("");
      loadPortfolioLibrary();
    } catch {
      setSaveStatus("error");
    }
  };

  const loadPortfolio = (p: SavedPortfolio) => {
    setSleeves(
      p.sleeves.map((s) => ({
        id: crypto.randomUUID(),
        name: s.name,
        mode: s.universe_index ? "index" : "symbols",
        symbols: (s.symbols ?? []).join(","),
        universeIndex: s.universe_index ?? "",
        code: s.code,
        weight: s.weight,
        enforceMembershipEligibility: s.enforce_membership_eligibility ?? false,
      }))
    );
    setBenchmark(p.benchmark_symbol);
    setCompareBenchmarks(p.compare_benchmark_symbols.join(","));
  };

  const removePortfolio = async (id: string) => {
    await apiDelete(`/portfolio-library/${id}`);
    loadPortfolioLibrary();
  };

  const updateSleeve = (id: string, patch: Partial<Sleeve>) => {
    setSleeves((prev) => prev.map((s) => (s.id === id ? { ...s, ...patch } : s)));
  };

  const addCustomSleeve = () => {
    setSleeves((prev) => [
      ...prev,
      {
        id: crypto.randomUUID(),
        name: `Sleeve ${prev.length + 1}`,
        mode: "symbols",
        symbols: "SPY",
        universeIndex: "",
        code: `def on_rebalance(snapshot):\n    return {"SPY": 1.0}\n`,
        weight: 0.2,
        enforceMembershipEligibility: false,
      },
    ]);
  };

  const toggleLibraryStrategy = (strategy: SavedStrategy) => {
    setSleeves((prev) => {
      const existing = prev.find((s) => s.id === strategy.id);
      if (existing) return prev.filter((s) => s.id !== strategy.id);
      return [
        ...prev,
        {
          id: strategy.id,
          name: strategy.name,
          mode: strategy.universe_index ? "index" : "symbols",
          symbols: (strategy.symbols ?? []).join(","),
          universeIndex: strategy.universe_index ?? "",
          code: strategy.code,
          weight: 0.2,
          enforceMembershipEligibility: false,
        },
      ];
    });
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
          symbols: s.mode === "symbols" ? s.symbols.split(",").map((x) => x.trim()).filter(Boolean) : null,
          universe_index: s.mode === "index" ? s.universeIndex : null,
          weight: s.weight,
          enforce_membership_eligibility: s.mode === "index" ? s.enforceMembershipEligibility : false,
        })),
        benchmark_symbol: benchmark,
        start,
        end,
        compare_benchmark_symbols: compareBenchmarks.split(",").map((s) => s.trim()).filter(Boolean),
      });
      setResult(res);
    } catch (e) {
      setResult({
        ok: false,
        capital_allocation_leverage: 0,
        series: [],
        sleeve_series: {},
        gross_metrics: null,
        net_metrics: null,
        cost_totals: null,
        leverage_series: [],
        error: String(e),
      });
    } finally {
      setRunning(false);
    }
  };

  const capitalAllocationLeverage = sleeves.reduce((sum, s) => sum + Math.abs(s.weight), 0);

  const sleeveComparisonSeries: NamedSeries[] =
    result?.ok
      ? Object.entries(result.sleeve_series).map(([name, points], i) => ({
          name,
          color: SLEEVE_COLORS[i % SLEEVE_COLORS.length],
          points: points.map((p) => ({ date: p.date, value: p.cum_return })),
        }))
      : [];

  return (
    <div>
      <div className="mb-4 flex items-baseline justify-between">
        <h1 className="text-sm font-semibold tracking-tight">Portfolio Builder</h1>
        <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
          Mix multiple alpha sleeves, dial in allocations, see the blended result vs beta — net of costs.
        </p>
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_320px]">
        <div className="panel p-4">
          <div className="mb-3 flex items-center justify-between">
            <div className="panel-label">Sleeves</div>
            <div className="tabular text-[11px]" style={{ color: "var(--text-muted)" }}>
              Capital allocated: <span style={{ color: "var(--text-primary)" }}>{capitalAllocationLeverage.toFixed(2)}x</span>
            </div>
          </div>

          <div className="grid gap-3">
            {sleeves.map((sleeve, i) => (
              <div
                key={sleeve.id}
                className="grid grid-cols-[160px_1fr_auto] items-center gap-3 border-t pt-3 first:border-t-0 first:pt-0"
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
                  <textarea
                    spellCheck={false}
                    value={sleeve.code}
                    onChange={(e) => updateSleeve(sleeve.id, { code: e.target.value })}
                    className="tabular h-16 w-full resize-none rounded border p-2 text-[11px] leading-snug"
                    style={{ borderColor: "var(--border)", background: "var(--plane)", color: "var(--text-primary)" }}
                  />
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
            onClick={addCustomSleeve}
            className="mt-3 text-[11px] font-medium"
            style={{ color: "var(--series-1)" }}
          >
            + Add custom sleeve
          </button>

          <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <div className="panel-label mb-2">Add from Strategy Library</div>
            <StrategyPicker selectedIds={sleeves.map((s) => s.id)} onToggle={toggleLibraryStrategy} />
          </div>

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
          <label className="mt-2 block">
            <span className="panel-label mb-1 block">Compare against (optional, comma separated)</span>
            <input
              className="input"
              placeholder="e.g. QQQ, IWM"
              value={compareBenchmarks}
              onChange={(e) => setCompareBenchmarks(e.target.value)}
            />
          </label>

          <button onClick={run} disabled={running} className="btn-primary mt-3">
            {running ? "Running…" : "Run blend"}
          </button>

          <div className="mt-4 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <div className="panel-label mb-2">Save this blend</div>
            <div className="flex gap-2">
              <input
                className="input flex-1"
                placeholder="Portfolio name"
                value={portfolioName}
                onChange={(e) => setPortfolioName(e.target.value)}
              />
              <button onClick={savePortfolio} className="btn-primary" disabled={saveStatus === "saving"}>
                Save
              </button>
            </div>
            {saveStatus === "saved" && <p className="mt-1 text-[11px]" style={{ color: "var(--status-good)" }}>Saved</p>}
            {saveStatus === "error" && <p className="mt-1 text-[11px]" style={{ color: "var(--status-critical)" }}>Failed to save</p>}

            {portfolioLibrary.length > 0 && (
              <div className="mt-3 grid gap-1">
                {portfolioLibrary.map((p) => (
                  <div
                    key={p.id}
                    className="flex items-center justify-between gap-2 rounded px-2 py-1.5 text-[12px]"
                    style={{ background: "var(--panel-raised)" }}
                  >
                    <button
                      onClick={() => loadPortfolio(p)}
                      className="flex-1 cursor-pointer rounded px-1 -mx-1 text-left transition-colors hover:underline"
                      style={{ color: "var(--text-primary)" }}
                      onMouseEnter={(e) => (e.currentTarget.style.background = "var(--panel)")}
                      onMouseLeave={(e) => (e.currentTarget.style.background = "transparent")}
                      title={`Load "${p.name}" into the builder`}
                    >
                      {p.name}
                      <span className="tabular ml-2 text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                        {p.sleeves.length} sleeve{p.sleeves.length === 1 ? "" : "s"} · {p.benchmark_symbol}
                      </span>
                    </button>
                    <button onClick={() => removePortfolio(p.id)} className="text-[11px]" style={{ color: "var(--status-critical)" }}>
                      Delete
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="panel p-4">
          <div className="panel-label mb-3">Sleeves vs Blended vs Benchmark</div>
          {!result && <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>No run yet.</p>}
          {result && !result.ok && (
            <p className="whitespace-pre-wrap text-[12px]" style={{ color: "var(--status-critical)" }}>
              {result.error}
            </p>
          )}
          {result && result.ok && sleeveComparisonSeries.length > 0 && (
            <MultiSeriesChart series={sleeveComparisonSeries} height={220} />
          )}
        </div>
      </div>

      {result?.ok && (
        <div className="panel mt-4 p-4">
          <BacktestResultPanel result={toBacktestResultShape(result)} benchmarkLabel={`Benchmark (${benchmark})`} />
        </div>
      )}
    </div>
  );
}
