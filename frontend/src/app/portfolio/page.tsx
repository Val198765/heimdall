"use client";

import { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, downloadFile } from "@/lib/api";
import { AllocationDial } from "../components/AllocationDial";
import {
  BacktestResultPanel,
  type BacktestResultShape,
  type BenchmarkComparison,
  type CostTotals,
  type Diagnostics,
  type LeveragePoint,
  type MarginLedgerPoint,
  type Metrics,
} from "../components/BacktestResultPanel";
import { MultiSeriesChart, type NamedSeries } from "../components/MultiSeriesChart";
import { StrategyPicker, type SavedStrategy } from "../components/StrategyPicker";
import { SymbolTypeahead } from "../components/SymbolTypeahead";
import { UniversePicker } from "../components/UniversePicker";

const SLEEVE_COLORS = ["#3987e5", "#199e70", "#c98500", "#d55181", "#9085e9", "#e66767"];

type LayerType = "beta" | "alpha";

type Sleeve = {
  id: string;
  name: string;
  mode: "symbols" | "index";
  symbols: string;
  universeIndex: string;
  code: string;
  weight: number;
  enforceMembershipEligibility: boolean;
  layerType: LayerType;
  // Sleeve-level opt-in for the fund's revolver -- only takes effect when the fund-level
  // "Allow revolver" toggle (Settings, margin_mode="reg_t") is also on; a fund-level off always
  // overrides this regardless of what any sleeve sets.
  allowRevolver: boolean;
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
    layerType: "alpha",
    allowRevolver: true,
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
    layerType: "alpha",
    allowRevolver: true,
  },
];

type SavedPortfolioSleeve = {
  name: string;
  code: string;
  symbols: string[] | null;
  universe_index: string | null;
  weight: number;
  enforce_membership_eligibility?: boolean;
  layer_type?: LayerType;
  allow_revolver?: boolean;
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
  margin_ledger_series?: MarginLedgerPoint[];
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
    margin_ledger_series: result.margin_ledger_series,
    additional_benchmarks: result.additional_benchmarks,
    diagnostics: result.diagnostics,
    error: result.error,
  };
}

type BlendJobStatus = {
  status: "running" | "done" | "error";
  completed: number;
  total: number;
  result: BlendResponse | null;
  error: string | null;
};

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export default function PortfolioPage() {
  const [sleeves, setSleeves] = useState<Sleeve[]>(DEFAULT_SLEEVES);
  const [benchmark, setBenchmark] = useState("SPY");
  const [compareBenchmarks, setCompareBenchmarks] = useState("");
  const [parallelSleeves, setParallelSleeves] = useState(false);
  const [wholeShares, setWholeShares] = useState(false);
  const [start, setStart] = useState("2024-08-01");
  const [end, setEnd] = useState("2024-09-15");
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<{ completed: number; total: number } | null>(null);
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
          layer_type: s.layerType,
          allow_revolver: s.allowRevolver,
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
        layerType: s.layer_type ?? "alpha",
        allowRevolver: s.allow_revolver ?? true,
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

  // At most one sleeve can be the beta (market/passive core) layer -- marking one as beta
  // silently clears any other sleeve currently marked beta, mirroring the backend's
  // one-beta-max validator so the UI can never build a payload the server would reject.
  const setSleeveLayerType = (id: string, layerType: LayerType) => {
    setSleeves((prev) =>
      prev.map((s) => {
        if (s.id === id) return { ...s, layerType };
        if (layerType === "beta" && s.layerType === "beta") return { ...s, layerType: "alpha" };
        return s;
      })
    );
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
        layerType: "alpha",
        allowRevolver: true,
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
          layerType: "alpha",
          allowRevolver: true,
        },
      ];
    });
  };

  const removeSleeve = (id: string) => {
    setSleeves((prev) => prev.filter((s) => s.id !== id));
  };

  const buildBlendRequest = () => ({
    sleeves: sleeves.map((s) => ({
      name: s.name,
      code: s.code,
      symbols: s.mode === "symbols" ? s.symbols.split(",").map((x) => x.trim()).filter(Boolean) : null,
      universe_index: s.mode === "index" ? s.universeIndex : null,
      weight: s.weight,
      enforce_membership_eligibility: s.mode === "index" ? s.enforceMembershipEligibility : false,
      allow_revolver: s.allowRevolver,
    })),
    benchmark_symbol: benchmark,
    start,
    end,
    compare_benchmark_symbols: compareBenchmarks.split(",").map((s) => s.trim()).filter(Boolean),
    parallel_sleeves: parallelSleeves,
    whole_shares: wholeShares,
  });

  const run = async () => {
    setRunning(true);
    setProgress(null);
    try {
      const { job_id } = await apiPost<{ job_id: string }>("/portfolio/backtest/start", buildBlendRequest());

      // Poll the job instead of holding one long request open -- a multi-sleeve blend is often
      // slower than a single strategy backtest (sum of every sleeve's own cost, run
      // sequentially), so this shows real per-sleeve progress instead of a silent wait.
      for (;;) {
        const status = await apiGet<BlendJobStatus>(`/portfolio/backtest/${job_id}`);
        if (status.status === "running") {
          setProgress({ completed: status.completed, total: status.total });
          await sleep(400);
          continue;
        }
        if (status.status === "done" && status.result) {
          setResult(status.result);
        } else {
          setResult({
            ok: false,
            capital_allocation_leverage: 0,
            series: [],
            sleeve_series: {},
            gross_metrics: null,
            net_metrics: null,
            cost_totals: null,
            leverage_series: [],
            error: status.error ?? "Blend failed.",
          });
        }
        break;
      }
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
      setProgress(null);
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

          {(() => {
            const indexed = sleeves.map((sleeve, i) => ({ sleeve, i }));
            const betaRows = indexed.filter((r) => r.sleeve.layerType === "beta");
            const alphaRows = indexed.filter((r) => r.sleeve.layerType === "alpha");

            const renderRow = ({ sleeve, i }: { sleeve: Sleeve; i: number }) => (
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
                  <div className="flex items-center gap-2">
                    <input
                      className="input flex-1"
                      value={sleeve.name}
                      onChange={(e) => updateSleeve(sleeve.id, { name: e.target.value })}
                    />
                    <div className="flex overflow-hidden rounded" style={{ border: "1px solid var(--border)" }}>
                      {(["beta", "alpha"] as LayerType[]).map((lt) => (
                        <button
                          key={lt}
                          type="button"
                          onClick={() => setSleeveLayerType(sleeve.id, lt)}
                          className="px-2 py-1 text-[10.5px] font-medium uppercase tracking-wide"
                          style={{
                            background: sleeve.layerType === lt ? "var(--series-1)" : "var(--panel-raised)",
                            color: sleeve.layerType === lt ? "var(--plane)" : "var(--text-secondary)",
                          }}
                          title={
                            lt === "beta"
                              ? "Market/passive core -- at most one sleeve can be the beta layer"
                              : "An active bet -- any number of alpha layers"
                          }
                        >
                          {lt}
                        </button>
                      ))}
                    </div>
                  </div>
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
                  <label
                    className="flex items-center gap-1.5 text-[11px]"
                    style={{ color: "var(--text-secondary)" }}
                    title="Only matters with margin_mode=reg_t and the fund-level 'Allow revolver' toggle (Settings) on -- a fund-level off always overrides this. When off (and the fund allows revolver), this sleeve's own overage gets forced-liquidated rather than draw the revolver."
                  >
                    <input
                      type="checkbox"
                      checked={sleeve.allowRevolver}
                      onChange={(e) => updateSleeve(sleeve.id, { allowRevolver: e.target.checked })}
                    />
                    Allow revolver (Reg T)
                  </label>
                </div>
                <button
                  onClick={() => removeSleeve(sleeve.id)}
                  className="text-[11px]"
                  style={{ color: "var(--status-critical)" }}
                >
                  Remove
                </button>
              </div>
            );

            return (
              <>
                <div className="panel-label mb-2" style={{ color: "var(--text-muted)" }}>
                  Beta Layer (market core -- at most one)
                </div>
                {betaRows.length > 0 ? (
                  <div className="grid gap-3">{betaRows.map(renderRow)}</div>
                ) : (
                  <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                    No beta layer set -- mark a sleeve &quot;beta&quot; below to designate the passive core.
                  </p>
                )}
                <div className="panel-label mb-2 mt-4" style={{ color: "var(--text-muted)" }}>
                  Alpha Layers
                </div>
                <div className="grid gap-3">{alphaRows.map(renderRow)}</div>
              </>
            );
          })()}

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
          <label className="mt-2 flex items-center gap-2 text-[12px] font-medium">
            <input
              type="checkbox"
              checked={parallelSleeves}
              onChange={(e) => setParallelSleeves(e.target.checked)}
            />
            Run sleeves in parallel
          </label>
          <p className="mt-1 text-[11px]" style={{ color: "var(--text-muted)" }}>
            Runs each sleeve&apos;s backtest in its own process instead of one after another — measured ~2x faster
            on a real 5-sleeve blend, but only worth it with several sleeves and/or slow strategy code, since every
            process re-fetches its own price data instead of sharing one cached fetch. Off by default.
          </p>

          <label className="mt-2 flex items-center gap-2 text-[12px] font-medium">
            <input
              type="checkbox"
              checked={wholeShares}
              onChange={(e) => setWholeShares(e.target.checked)}
            />
            Whole shares (enables US tax-lot tracking in reports, per Settings)
          </label>

          <button onClick={run} disabled={running} className="btn-primary mt-3">
            {running ? "Running…" : "Run blend"}
          </button>
          {running && (
            <div className="mt-2">
              <div className="h-1.5 w-full overflow-hidden rounded-full" style={{ background: "var(--panel-raised)" }}>
                <div
                  className="h-full rounded-full transition-all"
                  style={{
                    background: "var(--series-1)",
                    width: progress && progress.total > 0 ? `${Math.min(100, (progress.completed / progress.total) * 100)}%` : "8%",
                  }}
                />
              </div>
              <p className="mt-1 text-[11px] tabular" style={{ color: "var(--text-muted)" }}>
                {progress && progress.total > 0
                  ? `Sleeve ${progress.completed} of ${progress.total} (${Math.round((progress.completed / progress.total) * 100)}%)`
                  : "Starting…"}
              </p>
            </div>
          )}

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
          <BacktestResultPanel
            result={toBacktestResultShape(result)}
            benchmarkLabel={`Benchmark (${benchmark})`}
            onExportPdf={() => downloadFile("/portfolio/backtest/report/pdf", buildBlendRequest(), "tear_sheet.pdf")}
            onExportExcel={() => downloadFile("/portfolio/backtest/report/excel", buildBlendRequest(), "tear_sheet.xlsx")}
          />
        </div>
      )}
    </div>
  );
}
