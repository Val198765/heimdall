"use client";

import { useMemo } from "react";
import type { AccountingResult } from "@/lib/accounting";
import { MultiSeriesChart, type NamedSeries } from "./MultiSeriesChart";

function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return v.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: digits });
}
function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}

export function AccountingResultPanel({ result }: { result: AccountingResult | null }) {
  const navSeries: NamedSeries[] = useMemo(() => {
    if (!result?.nav?.length) return [];
    return [
      {
        name: "NAV",
        color: "var(--series-1)",
        points: result.nav.map((p) => ({ date: p.date, value: p.nav })),
      },
    ];
  }, [result]);

  const rejectionCounts = useMemo(() => {
    const out: Record<string, number> = {};
    for (const r of result?.rejected ?? []) out[r.reason] = (out[r.reason] ?? 0) + 1;
    return out;
  }, [result]);

  if (!result) return null;
  if (!result.ok) {
    return (
      <div className="panel p-3 text-[12px]" style={{ color: "var(--status-critical)" }}>
        {result.error ?? "Backtest failed."}
      </div>
    );
  }

  const meta = result.diagnostics.optimization ?? result.diagnostics.portfolio;
  const sleeves = meta?.sleeves ?? [];

  return (
    <div className="flex flex-col gap-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <div className="panel p-3">
          <div className="panel-label">Final NAV</div>
          <div className="tabular mt-1 text-[15px]">{fmtNum(result.summary.final_nav)}</div>
        </div>
        <div className="panel p-3">
          <div className="panel-label">Total Return</div>
          <div className="tabular mt-1 text-[15px]">{fmtPct(result.summary.total_return)}</div>
        </div>
        <div className="panel p-3">
          <div className="panel-label">Fills</div>
          <div className="tabular mt-1 text-[15px]">{result.summary.fills ?? 0}</div>
        </div>
        <div className="panel p-3">
          <div className="panel-label">Rejected / Residual</div>
          <div className="tabular mt-1 text-[15px]">{result.summary.rejected ?? 0} / {result.summary.residuals ?? 0}</div>
        </div>
        <div className="panel p-3">
          <div className="panel-label">Ledger Balanced</div>
          <div className="tabular mt-1 text-[15px]" style={{ color: result.trial_balance.balanced ? "var(--status-good)" : "var(--status-critical)" }}>
            {result.trial_balance.balanced ? "Yes" : "No"}
          </div>
        </div>
      </div>

      {sleeves.length > 0 && (
        <section className="panel p-3">
          <div className="panel-label mb-2">
            {result.diagnostics.optimization ? "Optimized Sleeve Allocation" : "Sleeve Allocation"}
          </div>
          <table className="tabular w-full text-[11.5px]">
            <thead>
              <tr style={{ color: "var(--text-muted)" }}>
                <th className="text-left">Sleeve</th>
                <th className="text-right">Weight</th>
                <th className="text-right">Rebalance days</th>
                <th className="text-right">Trading days</th>
              </tr>
            </thead>
            <tbody>
              {sleeves.map((s) => (
                <tr key={s.name} style={{ borderTop: "1px solid var(--border)" }}>
                  <td className="py-1">{s.name}</td>
                  <td className="py-1 text-right">{fmtPct(s.weight)}</td>
                  <td className="py-1 text-right">{s.rebalance_days}</td>
                  <td className="py-1 text-right">{s.trading_days}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {result.diagnostics.optimization?.sleeve_metrics && (
            <div className="mt-2 grid grid-cols-2 gap-2 md:grid-cols-4">
              {Object.entries(result.diagnostics.optimization.sleeve_metrics).map(([name, m]) => (
                <div key={name} className="rounded border p-2 text-[11px]" style={{ borderColor: "var(--border)" }}>
                  <div className="panel-label">{name}</div>
                  <div className="tabular">Return {fmtPct(m.total_return)} · Vol {fmtPct(m.annualized_vol)}</div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      <section className="panel p-3">
        <div className="mb-2 flex items-center justify-between">
          <span className="panel-label">NAV (base currency)</span>
          <span className="tabular text-[11px]" style={{ color: "var(--text-muted)" }}>
            {result.diagnostics.wall_seconds?.toFixed(3)}s server
            {result.diagnostics.peak_rss_mb != null ? ` · peak RSS ${result.diagnostics.peak_rss_mb} MB` : ""}
          </span>
        </div>
        {navSeries.length > 0 && <MultiSeriesChart series={navSeries} height={260} valueFormat="number" />}
      </section>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <section className="panel p-3">
          <div className="panel-label mb-2">Costs &amp; P&amp;L Attribution</div>
          <table className="tabular w-full text-[11.5px]">
            <tbody>
              {Object.entries(result.cost_totals).map(([k, v]) => (
                <tr key={k} style={{ borderBottom: "1px solid var(--border)" }}>
                  <td className="py-1">{k.replaceAll("_", " ")}</td>
                  <td className="py-1 text-right">{fmtNum(v)}</td>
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
        <div className="panel-label mb-2">Fills (auction execution, whole shares / contracts)</div>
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
  );
}
