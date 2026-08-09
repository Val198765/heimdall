"use client";

import { useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, downloadFile } from "@/lib/api";
import { BacktestResultPanel, type BacktestResultShape } from "../components/BacktestResultPanel";
import { CodeEditor } from "../components/CodeEditor";
import { Collapsible } from "../components/Collapsible";
import { MultiSeriesChart, type NamedSeries } from "../components/MultiSeriesChart";
import type { SavedStrategy } from "../components/StrategyPicker";
import { SymbolTypeahead } from "../components/SymbolTypeahead";
import { UniversePicker } from "../components/UniversePicker";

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
type OutputMode = "weights" | "backtest" | "walk-forward";

type BacktestJobStatus = {
  status: "running" | "done" | "error";
  completed: number;
  total: number;
  result: BacktestResultShape | null;
  error: string | null;
};

type ParamWalkForwardSegment = {
  train_start: string;
  train_end: string;
  test_start: string;
  test_end: string;
  params: Record<string, number | string>;
  in_sample_sharpe: number | null;
  out_of_sample_sharpe: number | null;
  out_of_sample_active_return_annualized: number | null;
};

type ParamWalkForwardResult = {
  ok: boolean;
  param_grid: Record<string, (number | string)[]>;
  segments: ParamWalkForwardSegment[];
  series: { date: string; out_of_sample_cum_return: number; benchmark_cum_return: number }[];
  out_of_sample_metrics: { sharpe: number | null; active_return_annualized: number | null } | null;
  error: string | null;
};

type ParamWalkForwardJobStatus = {
  status: "running" | "done" | "error";
  completed: number;
  total: number;
  result: ParamWalkForwardResult | null;
  error: string | null;
};

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export default function StrategiesPage() {
  const [code, setCode] = useState(DEFAULT_CODE);
  const [universeMode, setUniverseMode] = useState<UniverseMode>("symbols");
  const [symbols, setSymbols] = useState("AAPL,MSFT");
  const [universeIndex, setUniverseIndex] = useState("Dow Jones Industrial Average");
  const [benchmark, setBenchmark] = useState("SPY");
  const [compareBenchmarks, setCompareBenchmarks] = useState("");
  const [start, setStart] = useState("2024-08-01");
  const [end, setEnd] = useState("2024-08-15");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<RunResult | null>(null);

  const [backtestRunning, setBacktestRunning] = useState(false);
  const [backtestResult, setBacktestResult] = useState<BacktestResultShape | null>(null);
  const [backtestProgress, setBacktestProgress] = useState<{ completed: number; total: number } | null>(null);
  const [outputMode, setOutputMode] = useState<OutputMode>("weights");
  const [wholeShares, setWholeShares] = useState(false);
  const [minCashPct, setMinCashPct] = useState(0);
  const [maxGrossLeverage, setMaxGrossLeverage] = useState(1.0);
  const [lookbackDays, setLookbackDays] = useState(0);
  const [enforceMembershipEligibility, setEnforceMembershipEligibility] = useState(false);

  const [trainWindowDays, setTrainWindowDays] = useState(126);
  const [testWindowDays, setTestWindowDays] = useState(21);
  const [walkForwardRunning, setWalkForwardRunning] = useState(false);
  const [walkForwardResult, setWalkForwardResult] = useState<ParamWalkForwardResult | null>(null);
  const [walkForwardProgress, setWalkForwardProgress] = useState<{ completed: number; total: number } | null>(null);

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
    setOutputMode("weights");
    try {
      const res = await apiPost<RunResult>("/strategies/run", {
        code,
        symbols: universeMode === "symbols" ? symbols.split(",").map((s) => s.trim()).filter(Boolean) : null,
        universe_index: universeMode === "index" ? universeIndex : null,
        start,
        end,
        lookback_days: lookbackDays,
        enforce_membership_eligibility: universeMode === "index" ? enforceMembershipEligibility : false,
      });
      setResult(res);
    } catch (e) {
      setResult({ ok: false, results: [], error: String(e) });
    } finally {
      setRunning(false);
    }
  };

  const buildBacktestRequest = () => ({
    code,
    symbols: universeMode === "symbols" ? symbols.split(",").map((s) => s.trim()).filter(Boolean) : null,
    universe_index: universeMode === "index" ? universeIndex : null,
    benchmark_symbol: benchmark,
    start,
    end,
    whole_shares: wholeShares,
    min_cash_pct: minCashPct / 100,
    max_gross_leverage: maxGrossLeverage,
    lookback_days: lookbackDays,
    compare_benchmark_symbols: compareBenchmarks.split(",").map((s) => s.trim()).filter(Boolean),
    enforce_membership_eligibility: universeMode === "index" ? enforceMembershipEligibility : false,
  });

  const runBacktest = async () => {
    setBacktestRunning(true);
    setBacktestResult(null);
    setBacktestProgress(null);
    setOutputMode("backtest");
    try {
      const { job_id } = await apiPost<{ job_id: string }>("/backtest/run/start", buildBacktestRequest());

      // Poll the job instead of holding one long request open -- a full S&P 500 daily-rebalance
      // run can take a while, and this way the UI can show real per-day progress.
      for (;;) {
        const status = await apiGet<BacktestJobStatus>(`/backtest/run/${job_id}`);
        if (status.status === "running") {
          setBacktestProgress({ completed: status.completed, total: status.total });
          await sleep(400);
          continue;
        }
        if (status.status === "done" && status.result) {
          setBacktestResult(status.result);
        } else {
          setBacktestResult({
            ok: false,
            series: [],
            gross_metrics: null,
            net_metrics: null,
            cost_totals: null,
            leverage_series: [],
            error: status.error ?? "Backtest failed.",
          });
        }
        break;
      }
    } catch (e) {
      setBacktestResult({ ok: false, series: [], gross_metrics: null, net_metrics: null, cost_totals: null, leverage_series: [], error: String(e) });
    } finally {
      setBacktestRunning(false);
      setBacktestProgress(null);
    }
  };

  const buildParamWalkForwardRequest = () => ({
    code,
    symbols: universeMode === "symbols" ? symbols.split(",").map((s) => s.trim()).filter(Boolean) : null,
    universe_index: universeMode === "index" ? universeIndex : null,
    benchmark_symbol: benchmark,
    start,
    end,
    lookback_days: lookbackDays,
    enforce_membership_eligibility: universeMode === "index" ? enforceMembershipEligibility : false,
    train_window_days: trainWindowDays,
    test_window_days: testWindowDays,
  });

  const runWalkForward = async () => {
    setWalkForwardRunning(true);
    setWalkForwardResult(null);
    setWalkForwardProgress(null);
    setOutputMode("walk-forward");
    try {
      const { job_id } = await apiPost<{ job_id: string }>(
        "/backtest/param-walk-forward/start",
        buildParamWalkForwardRequest()
      );

      for (;;) {
        const status = await apiGet<ParamWalkForwardJobStatus>(`/backtest/param-walk-forward/${job_id}`);
        if (status.status === "running") {
          setWalkForwardProgress({ completed: status.completed, total: status.total });
          await sleep(400);
          continue;
        }
        if (status.status === "done" && status.result) {
          setWalkForwardResult(status.result);
        } else {
          setWalkForwardResult({
            ok: false, param_grid: {}, segments: [], series: [], out_of_sample_metrics: null,
            error: status.error ?? "Walk-forward search failed.",
          });
        }
        break;
      }
    } catch (e) {
      setWalkForwardResult({
        ok: false, param_grid: {}, segments: [], series: [], out_of_sample_metrics: null, error: String(e),
      });
    } finally {
      setWalkForwardRunning(false);
      setWalkForwardProgress(null);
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
          <CodeEditor value={code} onChange={setCode} height={320} />

          <p className="mt-2 text-[10.5px] leading-snug" style={{ color: "var(--text-muted)" }}>
            Tip: <code className="tabular">on_rebalance</code> runs once per symbol per rebalance
            day, in plain interpreted Python -- the engine can&apos;t vectorize your own loop body
            for you. Chained pandas calls per symbol (e.g.{" "}
            <code className="tabular">.tail().pct_change().dropna().std()</code>) measured 15-45x
            slower than the same calculation done with a couple of{" "}
            <code className="tabular">.iloc[scalar]</code> lookups or raw numpy, at the same
            universe size. Worth rewriting a hot per-symbol loop this way if a backtest feels slow.
            Full guide: <code className="tabular">docs/WRITING_STRATEGIES.md</code> — the
            contract, what&apos;s in scope, performance dos/don&apos;ts, and worked examples.
          </p>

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
              <SymbolTypeahead value={symbols} onChange={setSymbols} />
            ) : (
              <UniversePicker value={universeIndex} onChange={setUniverseIndex} />
            )}
          </div>

          <div className="mt-3 grid grid-cols-3 gap-2">
            <label className="block">
              <span className="panel-label mb-1 block">Benchmark</span>
              <input className="input" value={benchmark} onChange={(e) => setBenchmark(e.target.value)} />
            </label>
            <label className="col-span-2 block">
              <span className="panel-label mb-1 block">Compare against (optional, comma separated)</span>
              <input
                className="input"
                placeholder="e.g. QQQ, IWM"
                value={compareBenchmarks}
                onChange={(e) => setCompareBenchmarks(e.target.value)}
              />
            </label>
          </div>

          <div className="mt-3 grid grid-cols-3 gap-2">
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
            <span className="panel-label mb-1 block">Lookback buffer (calendar days)</span>
            <input
              type="number"
              step="1"
              min="0"
              className="input"
              value={lookbackDays}
              onChange={(e) => setLookbackDays(parseInt(e.target.value, 10) || 0)}
              title="Fetches extra price history before Start so a signal needing e.g. 273 days of lookback (a 12-1 momentum signal) has real data on day one instead of returning empty weights."
            />
          </label>

          {universeMode === "index" && (
            <label
              className="mt-3 flex items-center gap-2 border-t pt-3 text-[12px]"
              style={{ borderColor: "var(--border)", color: "var(--text-secondary)" }}
              title="Once on, a name can only be newly bought while it's an actual current index constituent, and a name already held when it drops out of the index can only be sold/covered toward 0, never added to -- it stays visible in snapshot.bars so the strategy has real data to unwind it, instead of just vanishing the day it leaves."
            >
              <input
                type="checkbox"
                checked={enforceMembershipEligibility}
                onChange={(e) => setEnforceMembershipEligibility(e.target.checked)}
              />
              Enforce index membership eligibility (buy only current members, sell-only after departure)
            </label>
          )}

          <div className="mt-3 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <label className="flex items-center gap-2 text-[12px]" style={{ color: "var(--text-secondary)" }}>
              <input type="checkbox" checked={wholeShares} onChange={(e) => setWholeShares(e.target.checked)} />
              Whole shares (real dividend cash + splits, reinvested at next rebalance)
            </label>
            {wholeShares && (
              <div className="mt-2 grid grid-cols-2 gap-2">
                <label className="block">
                  <span className="panel-label mb-1 block">Min cash on hand (%)</span>
                  <input
                    type="number"
                    step="1"
                    min="0"
                    max="100"
                    className="input"
                    value={minCashPct}
                    onChange={(e) => setMinCashPct(parseFloat(e.target.value) || 0)}
                  />
                </label>
                <label className="block">
                  <span className="panel-label mb-1 block">Max gross leverage</span>
                  <input
                    type="number"
                    step="0.1"
                    min="0"
                    className="input"
                    value={maxGrossLeverage}
                    onChange={(e) => setMaxGrossLeverage(parseFloat(e.target.value) || 0)}
                  />
                </label>
              </div>
            )}
          </div>

          <div className="mt-3 border-t pt-3" style={{ borderColor: "var(--border)" }}>
            <Collapsible title="Walk-Forward parameter search">
              <p className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                Requires the code to declare a module-level <code>PARAM_GRID</code> (candidate values) alongside a
                <code> PARAMS</code> dict it reads at call time (e.g. <code>PARAMS[&quot;FAST&quot;]</code> instead of
                a hardcoded local constant). Rolls a training window forward, picks the best in-sample-Sharpe
                combination from the grid on each step, and scores that fixed choice on the following unseen test
                window — the same overfitting check Walk-Forward already applies to sleeve allocation weights,
                extended to a strategy&apos;s own tunable constants.
              </p>
              <div className="mt-2 grid grid-cols-2 gap-2">
                <label className="block">
                  <span className="panel-label mb-1 block">Train window (trading days)</span>
                  <input
                    type="number"
                    step="1"
                    min="2"
                    className="input"
                    value={trainWindowDays}
                    onChange={(e) => setTrainWindowDays(parseInt(e.target.value, 10) || 126)}
                  />
                </label>
                <label className="block">
                  <span className="panel-label mb-1 block">Test window (trading days)</span>
                  <input
                    type="number"
                    step="1"
                    min="1"
                    className="input"
                    value={testWindowDays}
                    onChange={(e) => setTestWindowDays(parseInt(e.target.value, 10) || 21)}
                  />
                </label>
              </div>
              <button onClick={runWalkForward} disabled={walkForwardRunning} className="btn-primary mt-2">
                {walkForwardRunning ? "Searching…" : "Run walk-forward parameter search"}
              </button>
              {walkForwardRunning && (
                <div className="mt-2">
                  <div className="h-1.5 w-full overflow-hidden rounded-full" style={{ background: "var(--panel-raised)" }}>
                    <div
                      className="h-full rounded-full transition-all"
                      style={{
                        background: "var(--series-1)",
                        width:
                          walkForwardProgress && walkForwardProgress.total > 0
                            ? `${Math.min(100, (walkForwardProgress.completed / walkForwardProgress.total) * 100)}%`
                            : "8%",
                      }}
                    />
                  </div>
                  <p className="mt-1 text-[11px] tabular" style={{ color: "var(--text-muted)" }}>
                    {walkForwardProgress && walkForwardProgress.total > 0
                      ? `${walkForwardProgress.completed} / ${walkForwardProgress.total} parameter combinations`
                      : "Starting…"}
                  </p>
                </div>
              )}
            </Collapsible>
          </div>

          <div className="mt-3 flex gap-2">
            <button onClick={run} disabled={running} className="btn-primary flex-1">
              {running ? "Running…" : "Run weights"}
            </button>
            <button onClick={runBacktest} disabled={backtestRunning} className="btn-primary flex-1">
              {backtestRunning ? "Backtesting…" : "Run backtest"}
            </button>
          </div>
          {backtestRunning && (
            <div className="mt-2">
              <div className="h-1.5 w-full overflow-hidden rounded-full" style={{ background: "var(--panel-raised)" }}>
                <div
                  className="h-full rounded-full transition-all"
                  style={{
                    background: "var(--series-1)",
                    width:
                      backtestProgress && backtestProgress.total > 0
                        ? `${Math.min(100, (backtestProgress.completed / backtestProgress.total) * 100)}%`
                        : "8%",
                  }}
                />
              </div>
              <p className="mt-1 text-[11px] tabular" style={{ color: "var(--text-muted)" }}>
                {backtestProgress && backtestProgress.total > 0
                  ? `${backtestProgress.completed.toLocaleString()} / ${backtestProgress.total.toLocaleString()} rebalance days (${Math.round((backtestProgress.completed / backtestProgress.total) * 100)}%)`
                  : "Starting…"}
              </p>
            </div>
          )}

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
          <div className="mb-2 flex items-center justify-between">
            <div className="panel-label">Output</div>
            <div className="flex gap-1">
              <button
                onClick={() => setOutputMode("weights")}
                className="rounded px-2 py-0.5 text-[11px] font-medium"
                style={{
                  background: outputMode === "weights" ? "var(--series-1)" : "var(--panel-raised)",
                  color: outputMode === "weights" ? "var(--plane)" : "var(--text-secondary)",
                }}
              >
                Weights
              </button>
              <button
                onClick={() => setOutputMode("backtest")}
                className="rounded px-2 py-0.5 text-[11px] font-medium"
                style={{
                  background: outputMode === "backtest" ? "var(--series-1)" : "var(--panel-raised)",
                  color: outputMode === "backtest" ? "var(--plane)" : "var(--text-secondary)",
                }}
              >
                Backtest
              </button>
              <button
                onClick={() => setOutputMode("walk-forward")}
                className="rounded px-2 py-0.5 text-[11px] font-medium"
                style={{
                  background: outputMode === "walk-forward" ? "var(--series-1)" : "var(--panel-raised)",
                  color: outputMode === "walk-forward" ? "var(--plane)" : "var(--text-secondary)",
                }}
              >
                Walk-Forward
              </button>
            </div>
          </div>

          {outputMode === "weights" && (
            <>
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
            </>
          )}

          {outputMode === "backtest" && (
            <div className="max-h-[36rem] overflow-auto">
              <BacktestResultPanel
                result={backtestResult}
                benchmarkLabel={`Benchmark (${benchmark})`}
                onExportPdf={() => downloadFile("/backtest/run/report/pdf", buildBacktestRequest(), "tear_sheet.pdf")}
                onExportExcel={() => downloadFile("/backtest/run/report/excel", buildBacktestRequest(), "tear_sheet.xlsx")}
              />
            </div>
          )}

          {outputMode === "walk-forward" && (
            <div className="max-h-[36rem] overflow-auto">
              {!walkForwardResult && (
                <p className="text-[12px]" style={{ color: "var(--text-muted)" }}>No walk-forward search run yet.</p>
              )}
              {walkForwardResult && !walkForwardResult.ok && (
                <p className="whitespace-pre-wrap text-[12px]" style={{ color: "var(--status-critical)" }}>
                  {walkForwardResult.error}
                </p>
              )}
              {walkForwardResult && walkForwardResult.ok && (
                <>
                  {walkForwardResult.out_of_sample_metrics && (
                    <div className="mb-3 grid grid-cols-2 gap-2 text-[12px]">
                      <div>
                        <span className="panel-label mr-1">OOS Sharpe</span>
                        <span className="tabular">
                          {walkForwardResult.out_of_sample_metrics.sharpe?.toFixed(2) ?? "—"}
                        </span>
                      </div>
                      <div>
                        <span className="panel-label mr-1">OOS Active Return (ann.)</span>
                        <span className="tabular">
                          {walkForwardResult.out_of_sample_metrics.active_return_annualized != null
                            ? `${(walkForwardResult.out_of_sample_metrics.active_return_annualized * 100).toFixed(2)}%`
                            : "—"}
                        </span>
                      </div>
                    </div>
                  )}
                  {walkForwardResult.series.length > 0 && (
                    <MultiSeriesChart
                      series={
                        [
                          {
                            name: "Out-of-sample",
                            color: "#3987e5",
                            points: walkForwardResult.series.map((p) => ({
                              date: p.date, value: p.out_of_sample_cum_return * 100,
                            })),
                          },
                          {
                            name: `Benchmark (${benchmark})`,
                            color: "#898781",
                            points: walkForwardResult.series.map((p) => ({
                              date: p.date, value: p.benchmark_cum_return * 100,
                            })),
                          },
                        ] as NamedSeries[]
                      }
                    />
                  )}
                  <table className="mt-3 w-full text-left text-[12px]">
                    <thead>
                      <tr className="panel-label">
                        <th className="pb-1.5 pr-4">Train</th>
                        <th className="pb-1.5 pr-4">Test</th>
                        <th className="pb-1.5 pr-4">Chosen params</th>
                        <th className="pb-1.5 pr-4">In-sample Sharpe</th>
                        <th className="pb-1.5">OOS Sharpe</th>
                      </tr>
                    </thead>
                    <tbody>
                      {walkForwardResult.segments.map((seg, i) => (
                        <tr key={i} className="border-t" style={{ borderColor: "var(--gridline)" }}>
                          <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                            {seg.train_start} → {seg.train_end}
                          </td>
                          <td className="tabular py-1 pr-4" style={{ color: "var(--text-secondary)" }}>
                            {seg.test_start} → {seg.test_end}
                          </td>
                          <td className="tabular py-1 pr-4" style={{ color: "var(--text-primary)" }}>
                            {Object.entries(seg.params).map(([k, v]) => `${k}=${v}`).join(", ")}
                          </td>
                          <td className="tabular py-1 pr-4">{seg.in_sample_sharpe?.toFixed(2) ?? "—"}</td>
                          <td className="tabular py-1">{seg.out_of_sample_sharpe?.toFixed(2) ?? "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}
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
