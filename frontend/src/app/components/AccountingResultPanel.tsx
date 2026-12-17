"use client";

import { useEffect, useMemo, useState } from "react";
import { apiGet, API_BASE } from "@/lib/api";
import type {
  AccountingResult,
  HoldingsResponse,
  LedgerResponse,
} from "@/lib/accounting";
import { MultiSeriesChart, type NamedSeries } from "./MultiSeriesChart";

function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return v.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: digits });
}
function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}
function eventDetail(e: Record<string, unknown>): string {
  const keys = ["symbol", "from", "to", "index", "quantity", "side", "amount_per_share", "cash_local", "factor", "contracts", "old_close", "new_close", "reason", "liquidation_price"];
  return keys
    .filter((k) => e[k] !== undefined && e[k] !== null && e[k] !== "")
    .map((k) => `${k}: ${typeof e[k] === "number" ? fmtNum(e[k] as number, 4) : String(e[k])}`)
    .join(" · ");
}

type Tab = "summary" | "holdings" | "events" | "ledger" | "trades";

export function AccountingResultPanel({ result }: { result: AccountingResult | null }) {
  const [tab, setTab] = useState<Tab>("summary");
  const [holdingsDate, setHoldingsDate] = useState<string>("");
  const [holdings, setHoldings] = useState<HoldingsResponse | null>(null);
  const [events, setEvents] = useState<Record<string, unknown>[] | null>(null);
  const [ledger, setLedger] = useState<LedgerResponse | null>(null);
  const [ledgerPage, setLedgerPage] = useState(1);
  const [ledgerAccount, setLedgerAccount] = useState("");
  const [ledgerFrom, setLedgerFrom] = useState("");
  const [ledgerTo, setLedgerTo] = useState("");
  const [ledgerLoading, setLedgerLoading] = useState(false);
  const [panelLoading, setPanelLoading] = useState(false);

  const runId = result?.run_id ?? null;

  useEffect(() => {
    const timer = setTimeout(() => {
      setTab("summary");
      setHoldings(null);
      setHoldingsDate("");
      setEvents(null);
      setLedger(null);
      setLedgerPage(1);
      setLedgerAccount("");
      setLedgerFrom("");
      setLedgerTo("");
    }, 0);
    return () => clearTimeout(timer);
  }, [runId]);

  useEffect(() => {
    if (!runId || tab !== "holdings") return;
    let cancelled = false;
    const load = async () => {
      setPanelLoading(true);
      try {
        const params = holdingsDate ? `?date=${encodeURIComponent(holdingsDate)}` : "";
        const res = await apiGet<HoldingsResponse>(`/accounting/runs/${runId}/holdings${params}`);
        if (!cancelled) {
          setHoldings(res);
          if (res.date) setHoldingsDate(res.date);
        }
      } catch {
        if (!cancelled) setHoldings(null);
      } finally {
        if (!cancelled) setPanelLoading(false);
      }
    };
    void Promise.resolve().then(load);
    return () => { cancelled = true; };
  }, [runId, tab, holdingsDate]);

  useEffect(() => {
    if (!runId || tab !== "events") return;
    let cancelled = false;
    const load = async () => {
      setPanelLoading(true);
      try {
        const res = await apiGet<{ events: Record<string, unknown>[] }>(`/accounting/runs/${runId}/events`);
        if (!cancelled) setEvents(res.events);
      } catch {
        if (!cancelled) setEvents([]);
      } finally {
        if (!cancelled) setPanelLoading(false);
      }
    };
    void Promise.resolve().then(load);
    return () => { cancelled = true; };
  }, [runId, tab]);

  useEffect(() => {
    if (!runId || tab !== "ledger") return;
    let cancelled = false;
    const load = async () => {
      setLedgerLoading(true);
      try {
        const params = new URLSearchParams({ page: String(ledgerPage), page_size: "100" });
        if (ledgerAccount) params.set("account", ledgerAccount);
        if (ledgerFrom) params.set("date_from", ledgerFrom);
        if (ledgerTo) params.set("date_to", ledgerTo);
        const res = await apiGet<LedgerResponse>(`/accounting/runs/${runId}/ledger?${params.toString()}`);
        if (!cancelled) setLedger(res);
      } catch {
        if (!cancelled) setLedger(null);
      } finally {
        if (!cancelled) setLedgerLoading(false);
      }
    };
    void Promise.resolve().then(load);
    return () => { cancelled = true; };
  }, [runId, tab, ledgerPage, ledgerAccount, ledgerFrom, ledgerTo]);

  const navSeries: NamedSeries[] = useMemo(() => {
    if (!result?.nav?.length) return [];
    return [{
      name: "NAV", color: "var(--series-1)",
      points: result.nav.map((p) => ({ date: p.date, value: p.nav })),
    }];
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
  const tabs: { id: Tab; label: string }[] = [
    { id: "summary", label: "Summary" },
    { id: "holdings", label: "Daily Holdings" },
    { id: "events", label: "Events / Corporate Actions" },
    { id: "ledger", label: "Ledger" },
    { id: "trades", label: "Trades" },
  ];

  return (
    <div className="flex flex-col gap-3">
      <div className="panel flex flex-wrap items-center justify-between gap-2 p-2">
        <div className="flex flex-wrap gap-1">
          {tabs.map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              className="rounded px-2.5 py-1 text-[11.5px]"
              style={{
                background: tab === t.id ? "var(--series-1)" : "var(--panel-raised)",
                color: tab === t.id ? "var(--plane)" : "var(--text-secondary)",
              }}
            >
              {t.label}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[11px]">
          <span style={{ color: "var(--text-muted)" }}>Run: {runId ?? "—"}</span>
          {runId && (
            <>
              <a className="rounded px-2 py-1" style={{ background: "var(--panel-raised)", color: "var(--series-1)" }} href={`${API_BASE}/accounting/runs/${runId}/export?format=csv`}>
                CSV zip
              </a>
              <a className="rounded px-2 py-1" style={{ background: "var(--panel-raised)", color: "var(--series-1)" }} href={`${API_BASE}/accounting/runs/${runId}/export?format=excel`}>
                Excel
              </a>
              <a className="rounded px-2 py-1" style={{ background: "var(--panel-raised)", color: "var(--series-1)" }} href={`${API_BASE}/accounting/runs/${runId}/export?format=pdf`}>
                PDF fact sheet
              </a>
            </>
          )}
        </div>
      </div>

      {tab === "summary" && (
        <div className="flex flex-col gap-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
            {[
              ["Final NAV", fmtNum(result.summary.final_nav)],
              ["Total Return", fmtPct(result.summary.total_return)],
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

          {sleeves.length > 0 && (
            <section className="panel p-3">
              <div className="panel-label mb-2">
                {result.diagnostics.optimization ? "Optimized Sleeve Allocation" : "Sleeve Allocation"}
              </div>
              <table className="tabular w-full text-[11.5px]">
                <thead>
                  <tr style={{ color: "var(--text-muted)" }}>
                    <th className="text-left">Sleeve</th><th className="text-right">Weight</th>
                    <th className="text-right">Rebalance days</th><th className="text-right">Trading days</th>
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
                      <th className="text-left">Account</th><th className="text-right">Debit</th><th className="text-right">Credit</th>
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
        </div>
      )}

      {tab === "holdings" && (
        <section className="panel p-3">
          {!runId ? (
            <div className="text-[12px]" style={{ color: "var(--text-muted)" }}>No persisted run id for this result.</div>
          ) : (
            <>
              <div className="mb-3 flex flex-wrap items-end gap-3">
                <label className="block">
                  <span className="panel-label mb-1 block">Date</span>
                  <select
                    className="input w-40"
                    value={holdingsDate}
                    onChange={(e) => setHoldingsDate(e.target.value)}
                  >
                    {(holdings?.dates ?? []).map((d) => <option key={d} value={d}>{d}</option>)}
                  </select>
                </label>
                {holdings?.margin && Object.keys(holdings.margin).length > 0 && (
                  <div className="flex flex-wrap gap-2 text-[11px]">
                    <span className="rounded px-2 py-1" style={{ background: "var(--panel-raised)" }}>
                      NAV {fmtNum(holdings.margin.nav as number)}
                    </span>
                    <span className="rounded px-2 py-1" style={{ background: "var(--panel-raised)" }}>
                      Parked cash {fmtNum(holdings.margin.parked_cash as number)}
                    </span>
                    <span className="rounded px-2 py-1" style={{ background: "var(--panel-raised)" }}>
                      Restricted {fmtNum(holdings.margin.restricted_cash as number)}
                    </span>
                    <span className="rounded px-2 py-1" style={{ background: "var(--panel-raised)" }}>
                      Margin loan {fmtNum(holdings.margin.margin_loan as number)}
                    </span>
                    <span className="rounded px-2 py-1" style={{ background: "var(--panel-raised)" }}>
                      Futures margin {fmtNum(holdings.margin.futures_margin_deposit as number)}
                    </span>
                  </div>
                )}
              </div>
              {panelLoading && <div className="text-[12px]" style={{ color: "var(--text-muted)" }}>Loading holdings…</div>}
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
                <div className="xl:col-span-2">
                  <div className="panel-label mb-1">Positions</div>
                  <div className="max-h-96 overflow-auto rounded border" style={{ borderColor: "var(--border)" }}>
                    <table className="tabular w-full text-[11.5px]">
                      <thead style={{ position: "sticky", top: 0, background: "var(--panel)" }}>
                        <tr style={{ color: "var(--text-muted)" }}>
                          <th className="px-2 py-1 text-left">Symbol</th><th className="px-2 py-1 text-left">Side</th>
                          <th className="px-2 py-1 text-right">Qty</th><th className="px-2 py-1 text-right">Price</th>
                          <th className="px-2 py-1 text-left">CCY</th><th className="px-2 py-1 text-right">Value (base)</th>
                          <th className="px-2 py-1 text-right">Weight</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(holdings?.positions ?? []).map((p) => (
                          <tr key={`${p.symbol}-${p.side}`} style={{ borderTop: "1px solid var(--border)" }}>
                            <td className="px-2 py-0.5">{p.symbol}</td>
                            <td className="px-2 py-0.5">{p.side}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(p.quantity, 4)}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(p.price_local, 4)}</td>
                            <td className="px-2 py-0.5">{p.currency}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(p.market_value_base)}</td>
                            <td className="px-2 py-0.5 text-right">{fmtPct(p.weight)}</td>
                          </tr>
                        ))}
                        {(holdings?.positions ?? []).length === 0 && !panelLoading && (
                          <tr><td colSpan={7} className="px-2 py-3" style={{ color: "var(--text-muted)" }}>No positions on this date.</td></tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
                <div>
                  <div className="panel-label mb-1">Cash by currency</div>
                  <div className="overflow-auto rounded border" style={{ borderColor: "var(--border)" }}>
                    <table className="tabular w-full text-[11.5px]">
                      <thead>
                        <tr style={{ color: "var(--text-muted)" }}>
                          <th className="px-2 py-1 text-left">CCY</th><th className="px-2 py-1 text-right">Operating</th>
                          <th className="px-2 py-1 text-right">Parked</th><th className="px-2 py-1 text-right">Restricted</th>
                          <th className="px-2 py-1 text-right">Free</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(holdings?.cash ?? []).map((c) => (
                          <tr key={c.currency} style={{ borderTop: "1px solid var(--border)" }}>
                            <td className="px-2 py-0.5">{c.currency}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(c.operating_cash)}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(c.parked_cash)}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(c.restricted_cash)}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(c.free_cash)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </>
          )}
        </section>
      )}

      {tab === "events" && (
        <section className="panel p-3">
          {!runId ? (
            <div className="text-[12px]" style={{ color: "var(--text-muted)" }}>No persisted run id for this result.</div>
          ) : panelLoading ? (
            <div className="text-[12px]" style={{ color: "var(--text-muted)" }}>Loading events…</div>
          ) : (
            <div className="max-h-[28rem] overflow-auto">
              <table className="tabular w-full text-[11.5px]">
                <thead style={{ position: "sticky", top: 0, background: "var(--panel)" }}>
                  <tr style={{ color: "var(--text-muted)" }}>
                    <th className="px-2 py-1 text-left">Date</th><th className="px-2 py-1 text-left">Event</th>
                    <th className="px-2 py-1 text-left">Details</th>
                  </tr>
                </thead>
                <tbody>
                  {(events ?? []).map((e, i) => (
                    <tr key={i} style={{ borderTop: "1px solid var(--border)" }}>
                      <td className="whitespace-nowrap px-2 py-0.5">{String(e.date ?? "")}</td>
                      <td className="whitespace-nowrap px-2 py-0.5" style={{
                        color: String(e.event).includes("removal") || String(e.event).includes("liquidat") ? "var(--status-serious)" : undefined,
                      }}>
                        {String(e.event ?? "")}
                      </td>
                      <td className="px-2 py-0.5">{eventDetail(e)}</td>
                    </tr>
                  ))}
                  {(events ?? []).length === 0 && (
                    <tr><td colSpan={3} className="px-2 py-3" style={{ color: "var(--text-muted)" }}>No events recorded.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {tab === "ledger" && (
        <section className="panel p-3">
          <div className="mb-3 flex flex-wrap items-end gap-2">
            <label className="block">
              <span className="panel-label mb-1 block">From</span>
              <input type="date" className="input" value={ledgerFrom} onChange={(e) => { setLedgerFrom(e.target.value); setLedgerPage(1); }} />
            </label>
            <label className="block">
              <span className="panel-label mb-1 block">To</span>
              <input type="date" className="input" value={ledgerTo} onChange={(e) => { setLedgerTo(e.target.value); setLedgerPage(1); }} />
            </label>
            <label className="block">
              <span className="panel-label mb-1 block">Account prefix</span>
              <select className="input w-60" value={ledgerAccount} onChange={(e) => { setLedgerAccount(e.target.value); setLedgerPage(1); }}>
                <option value="">All accounts</option>
                {(ledger?.accounts ?? []).map((a) => <option key={a} value={a}>{a}</option>)}
              </select>
            </label>
            {ledger && (
              <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                {ledger.total} journal entries · page {ledger.page}
              </span>
            )}
          </div>
          {!runId ? (
            <div className="text-[12px]" style={{ color: "var(--text-muted)" }}>No persisted run id for this result.</div>
          ) : ledgerLoading ? (
            <div className="text-[12px]" style={{ color: "var(--text-muted)" }}>Loading ledger…</div>
          ) : (
            <>
              <div className="max-h-[30rem] overflow-auto rounded border" style={{ borderColor: "var(--border)" }}>
                <table className="tabular w-full text-[11px]">
                  <thead style={{ position: "sticky", top: 0, background: "var(--panel)" }}>
                    <tr style={{ color: "var(--text-muted)" }}>
                      <th className="px-2 py-1 text-left">Date</th><th className="px-2 py-1 text-left">Description</th>
                      <th className="px-2 py-1 text-left">Account</th><th className="px-2 py-1 text-right">Debit</th>
                      <th className="px-2 py-1 text-right">Credit</th><th className="px-2 py-1 text-left">CCY</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(ledger?.entries ?? []).flatMap((e) =>
                      e.postings.map((p, pi) => (
                        <tr key={`${e.entry_id}-${pi}`} style={{ borderTop: pi === 0 ? "1px solid var(--border)" : "1px solid rgba(255,255,255,0.04)" }}>
                          <td className="whitespace-nowrap px-2 py-0.5">{pi === 0 ? e.date : ""}</td>
                          <td className="px-2 py-0.5">{pi === 0 ? e.description : ""}</td>
                          <td className="px-2 py-0.5">{p.account}</td>
                          <td className="px-2 py-0.5 text-right">{p.amount > 0 ? fmtNum(p.base_amount) : ""}</td>
                          <td className="px-2 py-0.5 text-right">{p.amount < 0 ? fmtNum(-p.base_amount) : ""}</td>
                          <td className="px-2 py-0.5">{p.currency}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
              <div className="mt-2 flex items-center gap-2">
                <button className="rounded px-2 py-1 text-[11px]" style={{ background: "var(--panel-raised)" }} disabled={ledgerPage <= 1} onClick={() => setLedgerPage((p) => Math.max(1, p - 1))}>
                  ← Prev
                </button>
                <button className="rounded px-2 py-1 text-[11px]" style={{ background: "var(--panel-raised)" }} disabled={!ledger || ledgerPage * ledger.page_size >= ledger.total} onClick={() => setLedgerPage((p) => p + 1)}>
                  Next →
                </button>
              </div>
            </>
          )}
        </section>
      )}

      {tab === "trades" && (
        <div className="flex flex-col gap-4">
          <section className="panel p-3">
            <div className="panel-label mb-2">Fills (auction execution, whole shares / contracts)</div>
            <div className="max-h-72 overflow-y-auto">
              <table className="tabular w-full text-[11.5px]">
                <thead>
                  <tr style={{ color: "var(--text-muted)" }}>
                    <th className="text-left">Date</th><th className="text-left">Symbol</th><th className="text-left">Side</th>
                    <th className="text-right">Qty</th><th className="text-right">Close</th><th className="text-right">Fill</th>
                    <th className="text-right">bps</th><th className="text-right">Participation</th><th className="text-right">Commission</th>
                    <th className="text-left">Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {result.fills.slice(0, 300).map((f, i) => (
                    <tr key={`${f.date}-${f.symbol}-${i}`} style={{ borderBottom: "1px solid var(--border)" }}>
                      <td className="py-0.5">{f.date}</td><td className="py-0.5">{f.symbol}</td>
                      <td className="py-0.5">{f.side}</td><td className="py-0.5 text-right">{f.quantity}</td>
                      <td className="py-0.5 text-right">{f.close_price.toFixed(4)}</td>
                      <td className="py-0.5 text-right">{f.fill_price.toFixed(4)}</td>
                      <td className="py-0.5 text-right">{f.total_bps.toFixed(1)}</td>
                      <td className="py-0.5 text-right">{(f.participation * 100).toFixed(2)}%</td>
                      <td className="py-0.5 text-right">{f.commission_local.toFixed(2)}</td>
                      <td className="py-0.5">{f.asset_class}</td>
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
                      <th className="text-left">Date</th><th className="text-left">Symbol</th><th className="text-left">Side</th>
                      <th className="text-right">Requested</th><th className="text-left">Reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.rejected.slice(0, 200).map((r, i) => (
                      <tr key={`${r.date}-${r.symbol}-${i}`} style={{ borderBottom: "1px solid var(--border)" }}>
                        <td className="py-0.5">{r.date ?? ""}</td><td className="py-0.5">{r.symbol}</td>
                        <td className="py-0.5">{r.side}</td><td className="py-0.5 text-right">{r.requested_quantity}</td>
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
  );
}
