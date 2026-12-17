"use client";

import { useState } from "react";
import { apiPost } from "@/lib/api";
import { CodeEditor } from "../components/CodeEditor";
import { MultiSeriesChart, type NamedSeries } from "../components/MultiSeriesChart";

const DEFAULT_CODE = `# The accounting engine passes CAPITAL-adjusted OHLC to this function for signals.
# Orders execute at the next day's close auction with spread/slippage, liquidity filters
# and an ADV participation cap, and every cash/position movement is posted to the ledger.

def on_rebalance(snapshot):
    symbols = sorted(snapshot.bars.keys())
    if not symbols:
        return {}
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
`;

type NavPoint = { date: string; nav: number };
type ReturnPoint = { date: string; return: number };
type FillRow = {
  date: string;
  symbol: string;
  side: string;
  quantity: number;
  close_price: number;
  fill_price: number;
  notional_local: number;
  commission_local: number;
  currency: string;
  participation: number;
  total_bps: number;
  asset_class: string;
};
type RejectRow = {
  date: string | null;
  symbol: string;
  side: string;
  requested_quantity: number;
  reason: string;
  target_weight: number;
};
type ExposureRow = {
  date: string;
  nav: number;
  cash: number;
  securities: number;
  futures_notional: number;
  futures_margin_deposit: number;
  margin_loan: number;
};
type TrialRow = {
  account: string;
  account_type: string;
  debit: number;
  credit: number;
};
type AccountingResult = {
  ok: boolean;
  error: string | null;
  nav: NavPoint[];
  returns: ReturnPoint[];
  summary: {
    final_nav?: number;
    total_return?: number;
    fills?: number;
    rejected?: number;
    residuals?: number;
  };
  cost_totals: Record<string, number>;
  fills: FillRow[];
  rejected: RejectRow[];
  events: Record<string, string | number>[];
  exposure: ExposureRow[];
  cash_by_currency: Record<string, string | number>[];
  trial_balance: {
    base_currency?: string;
    balanced?: boolean;
    total_debit?: number;
    total_credit?: number;
    rows?: TrialRow[];
  };
  accounting_identity: Record<string, number>;
  diagnostics: {
    wall_seconds?: number;
    cpu_seconds?: number;
    peak_rss_mb?: number | null;
    cpu_utilization?: number | null;
    stages?: { name: string; calls: number; seconds: number; max_seconds: number }[];
  };
};

export default function AccountingPage() {
  const [code, setCode] = useState(DEFAULT_CODE);
  const [universeMode, setUniverseMode] = useState<"symbols" | "index">("symbols");
  const [symbols, setSymbols] = useState("RY.ca,BMO.ca,CNR.ca");
  const [universeIndex, setUniverseIndex] = useState("Dow Jones Industrial Average");
  const [start, setStart] = useState("2025-06-02");
  const [end, setEnd] = useState("2026-12-15");
  const [baseCurrency, setBaseCurrency] = useState("CAD");
  const [initialCapital, setInitialCapital] = useState(1000000);
  const [lookbackDays, setLookbackDays] = useState(0);
  const [participationPct, setParticipationPct] = useState(3);
  const [spreadBps, setSpreadBps] = useState(2);
  const [slippageBps, setSlippageBps] = useState(3);
  const [impactBps, setImpactBps] = useState(5);
  const [minAdvMillions, setMinAdvMillions] = useState(1);
  const [policyRatePct, setPolicyRatePct] = useState(0);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<AccountingResult | null>(null);
  const [elapsed, setElapsed] = useState<number | null>(null);

  const run = async () => {
    setRunning(true);
    setResult(null);
    const t0 = performance.now();
    try {
      const res = await apiPost<AccountingResult>("/accounting/backtest/run", {
        code,
        symbols: universeMode === "symbols" ? symbols.split(",").map((s) => s.trim()).filter(Boolean) : null,
        universe_index: universeMode === "index" ? universeIndex : null,
        start,
        end,
        base_currency: baseCurrency.toUpperCase(),
        initial_capital: initialCapital,
        lookback_days: lookbackDays,
        default_policy_rate: policyRatePct / 100,
        execution: {
          max_participation_rate: participationPct / 100,
          auction_spread_bps: spreadBps,
          slippage_bps: slippageBps,
          impact_bps: impactBps,
          min_adv_dollars: minAdvMillions * 1_000_000,
        },
      });
      setResult(res);
    } catch (e) {
      setResult({
        ok: false,
        error: String(e),
        nav: [],
        returns: [],
        summary: {},
        cost_totals: {},
        fills: [],
        rejected: [],
        events: [],
        exposure: [],
        cash_by_currency: [],
        trial_balance: {},
        accounting_identity: {},
        diagnostics: {},
      });
    } finally {
      setElapsed((performance.now() - t0) / 1000);
      setRunning(false);
    }
  };

  const navSeries: NamedSeries[] = result?.nav?.length
    ? [
        {
          name: "NAV",
          color: "var(--series-1)",
          points: result.nav.map((p) => ({ date: p.date, value: p.nav })),
        },
      ]
    : [];

  const rejectionCounts = (result?.rejected ?? []).reduce<Record<string, number>>((acc, r) => {
    acc[r.reason] = (acc[r.reason] ?? 0) + 1;
    return acc;
  }, {});

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <div className="flex h-9 shrink-0 items-center justify-between border-b px-4" style={{ borderColor: "var(--border)" }}>
        <span className="panel-label">Accounting Engine (Ledger-Backed)</span>
        <span className="tabular text-[11px]" style={{ color: "var(--text-muted)" }}>
          per-run in-memory Norgate data · no market-data cache
        </span>
      </div>

      <div className="flex-1 overflow-y-auto p-4">
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <section className="panel p-3">
            <div className="mb-2 flex items-center justify-between">
              <span className="panel-label">Strategy Code</span>
              <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                on_rebalance(snapshot) → {"{symbol: weight}"}
              </span>
            </div>
            <CodeEditor value={code} onChange={setCode} height={260} />
          </section>

          <section className="panel p-3">
            <span className="panel-label">Run Configuration</span>
            <div className="mt-2 grid grid-cols-2 gap-2 text-[12px] sm:grid-cols-3">
              <label className="flex flex-col gap-1">
                <span style={{ color: "var(--text-muted)" }}>Universe mode</span>
                <select
                  className="input"
                  value={universeMode}
                  onChange={(e) => setUniverseMode(e.target.value as "symbols" | "index")}
                >
                  <option value="symbols">Symbols</option>
                  <option value="index">Point-in-time index</option>
                </select>
              </label>
              {universeMode === "symbols" ? (
                <label className="col-span-2 flex flex-col gap-1">
                  <span style={{ color: "var(--text-muted)" }}>Symbols (comma-separated)</span>
                  <input className="input" value={symbols} onChange={(e) => setSymbols(e.target.value)} />
                </label>
              ) : (
                <label className="col-span-2 flex flex-col gap-1">
                  <span style={{ color: "var(--text-muted)" }}>Index name</span>
                  <input className="input" value={universeIndex} onChange={(e) => setUniverseIndex(e.target.value)} />
                </label>
              )}
              <label className="flex flex-col gap-1">
                <span style={{ color: "var(--text-muted)" }}>Start</span>
                <input className="input" value={start} onChange={(e) => setStart(e.target.value)} />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: "var(--text-muted)" }}>End</span>
                <input className="input" value={end} onChange={(e) => setEnd(e.target.value)} />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: "var(--text-muted)" }}>Base currency</span>
                <input className="input" value={baseCurrency} maxLength={3} onChange={(e) => setBaseCurrency(e.target.value)} />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: "var(--text-muted)" }}>Initial capital</span>
                <input className="input" type="number" value={initialCapital} onChange={(e) => setInitialCapital(Number(e.target.value))} />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: "var(--text-muted)" }}>Lookback days</span>
                <input className="input" type="number" value={lookbackDays} onChange={(e) => setLookbackDays(Number(e.target.value))} />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: "var(--text-muted)" }}>Policy rate %</span>
                <input className="input" type="number" step="0.01" value={policyRatePct} onChange={(e) => setPolicyRatePct(Number(e.target.value))} />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: "var(--text-muted)" }}>Max participation % ADV</span>
                <input className="input" type="number" step="0.5" value={participationPct} onChange={(e) => setParticipationPct(Number(e.target.value))} />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: "var(--text-muted)" }}>Auction spread bps</span>
                <input className="input" type="number" value={spreadBps} onChange={(e) => setSpreadBps(Number(e.target.value))} />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: "var(--text-muted)" }}>Slippage bps</span>
                <input className="input" type="number" value={slippageBps} onChange={(e) => setSlippageBps(Number(e.target.value))} />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: "var(--text-muted)" }}>Impact bps</span>
                <input className="input" type="number" value={impactBps} onChange={(e) => setImpactBps(Number(e.target.value))} />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: "var(--text-muted)" }}>Min ADV $M</span>
                <input className="input" type="number" step="0.1" value={minAdvMillions} onChange={(e) => setMinAdvMillions(Number(e.target.value))} />
              </label>
            </div>
            <div className="mt-3 flex items-center gap-3">
              <button className="btn-primary" onClick={run} disabled={running}>
                {running ? "Running ledger backtest…" : "Run Accounting Backtest"}
              </button>
              {elapsed !== null && (
                <span className="tabular text-[11px]" style={{ color: "var(--text-muted)" }}>
                  client {elapsed.toFixed(2)}s
                </span>
              )}
            </div>
          </section>
        </div>

        {result && !result.ok && (
          <div className="panel mt-4 p-3 text-[12px]" style={{ color: "var(--status-critical)" }}>
            {result.error ?? "Run failed."}
          </div>
        )}

        {result && result.ok && (
          <div className="mt-4 flex flex-col gap-4">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
              {[
                ["Final NAV", `$${(result.summary.final_nav ?? 0).toLocaleString(undefined, { maximumFractionDigits: 2 })}`],
                ["Total Return", `${((result.summary.total_return ?? 0) * 100).toFixed(2)}%`],
                ["Fills", String(result.summary.fills ?? 0)],
                ["Rejected / Residual", `${result.summary.rejected ?? 0} / ${result.summary.residuals ?? 0}`],
                ["Ledger Balanced", result.trial_balance.balanced ? "Yes" : "No"],
              ].map(([label, value]) => (
                <div key={label} className="panel p-3">
                  <div className="panel-label">{label}</div>
                  <div className="tabular mt-1 text-[15px]">{value}</div>
                </div>
              ))}
            </div>

            <section className="panel p-3">
              <div className="mb-2 flex items-center justify-between">
                <span className="panel-label">NAV (base currency)</span>
                <span className="tabular text-[11px]" style={{ color: "var(--text-muted)" }}>
                  {result.diagnostics.wall_seconds?.toFixed(3)}s server · peak RSS {result.diagnostics.peak_rss_mb ?? "n/a"} MB
                </span>
              </div>
              {navSeries.length > 0 && (
                <MultiSeriesChart series={navSeries} height={260} valueFormat="number" />
              )}
            </section>

            <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
              <section className="panel p-3">
                <div className="panel-label mb-2">Costs & P&L Attribution</div>
                <table className="tabular w-full text-[11.5px]">
                  <tbody>
                    {Object.entries(result.cost_totals).map(([k, v]) => (
                      <tr key={k} style={{ borderBottom: "1px solid var(--border)" }}>
                        <td className="py-1">{k.replaceAll("_", " ")}</td>
                        <td className="py-1 text-right">{v.toLocaleString(undefined, { maximumFractionDigits: 2 })}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div className="panel-label mb-1 mt-3">Rejections by Reason</div>
                {Object.keys(rejectionCounts).length === 0 ? (
                  <div className="text-[11.5px]" style={{ color: "var(--text-muted)" }}>None</div>
                ) : (
                  <div className="flex flex-wrap gap-2 text-[11.5px]">
                    {Object.entries(rejectionCounts).map(([reason, count]) => (
                      <span key={reason} className="rounded px-2 py-0.5" style={{ background: "var(--panel-raised)" }}>
                        {reason}: {count}
                      </span>
                    ))}
                  </div>
                )}
              </section>

              <section className="panel p-3">
                <div className="panel-label mb-2">Trial Balance (final)</div>
                <div className="max-h-64 overflow-y-auto">
                  <table className="tabular w-full text-[11.5px]">
                    <thead>
                      <tr style={{ color: "var(--text-muted)" }}>
                        <th className="text-left">Account</th>
                        <th className="text-right">Debit</th>
                        <th className="text-right">Credit</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(result.trial_balance.rows ?? []).map((r) => (
                        <tr key={r.account} style={{ borderBottom: "1px solid var(--border)" }}>
                          <td className="py-0.5">{r.account}</td>
                          <td className="py-0.5 text-right">{r.debit ? r.debit.toFixed(2) : ""}</td>
                          <td className="py-0.5 text-right">{r.credit ? r.credit.toFixed(2) : ""}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>

            <section className="panel p-3">
              <div className="panel-label mb-2">Fills (auction execution)</div>
              <div className="max-h-72 overflow-y-auto">
                <table className="tabular w-full text-[11.5px]">
                  <thead>
                    <tr style={{ color: "var(--text-muted)" }}>
                      <th className="text-left">Date</th>
                      <th className="text-left">Symbol</th>
                      <th className="text-left">Side</th>
                      <th className="text-right">Qty</th>
                      <th className="text-right">Close</th>
                      <th className="text-right">Fill</th>
                      <th className="text-right">bps</th>
                      <th className="text-right">Participation</th>
                      <th className="text-right">Commission</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.fills.slice(0, 300).map((f, i) => (
                      <tr key={`${f.date}-${f.symbol}-${i}`} style={{ borderBottom: "1px solid var(--border)" }}>
                        <td className="py-0.5">{f.date}</td>
                        <td className="py-0.5">{f.symbol}</td>
                        <td className="py-0.5">{f.side}</td>
                        <td className="py-0.5 text-right">{f.quantity}</td>
                        <td className="py-0.5 text-right">{f.close_price.toFixed(4)}</td>
                        <td className="py-0.5 text-right">{f.fill_price.toFixed(4)}</td>
                        <td className="py-0.5 text-right">{f.total_bps.toFixed(1)}</td>
                        <td className="py-0.5 text-right">{(f.participation * 100).toFixed(2)}%</td>
                        <td className="py-0.5 text-right">{f.commission_local.toFixed(2)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            {result.rejected.length > 0 && (
              <section className="panel p-3">
                <div className="panel-label mb-2">Rejected Orders ({result.rejected.length})</div>
                <div className="max-h-56 overflow-y-auto">
                  <table className="tabular w-full text-[11.5px]">
                    <thead>
                      <tr style={{ color: "var(--text-muted)" }}>
                        <th className="text-left">Date</th>
                        <th className="text-left">Symbol</th>
                        <th className="text-left">Side</th>
                        <th className="text-right">Requested</th>
                        <th className="text-left">Reason</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.rejected.slice(0, 200).map((r, i) => (
                        <tr key={`${r.date}-${r.symbol}-${i}`} style={{ borderBottom: "1px solid var(--border)" }}>
                          <td className="py-0.5">{r.date ?? ""}</td>
                          <td className="py-0.5">{r.symbol}</td>
                          <td className="py-0.5">{r.side}</td>
                          <td className="py-0.5 text-right">{r.requested_quantity}</td>
                          <td className="py-0.5">{r.reason}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
