"use client";

import { useEffect, useMemo, useState } from "react";
import { apiGet, API_BASE } from "@/lib/api";
import type {
  AccountingResult,
  HoldingsResponse,
  LedgerResponse,
} from "@/lib/accounting";
import { MultiSeriesChart, type NamedSeries } from "./MultiSeriesChart";
import { PnlAttributionReport } from "./PnlAttributionReport";

function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return v.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: digits });
}
function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}
function eventDetail(e: Record<string, unknown>, currency = ""): string {
  const event = String(e.event ?? "");
  const num = (key: string): number | null => {
    const v = e[key];
    return typeof v === "number" && Number.isFinite(v) ? v : null;
  };
  const reasonLabel = (key: string) => key.replaceAll("_", " ");
  if (event === "margin_borrow") {
    const amount = num("amount");
    const ending = num("ending_balance");
    const starting = num("starting_balance");
    const repaid = num("repaid");
    const rate = num("rate_annualized");
    const count = typeof e.draw_count === "number" ? e.draw_count : null;
    const reasons = e.reasons && typeof e.reasons === "object"
      ? Object.entries(e.reasons as Record<string, unknown>)
          .map(([k, v]) => `${reasonLabel(k)} ${fmtNum(Number(v), 2)}`)
          .join(", ")
      : "";
    const parts = [
      amount !== null ? `Borrowed ${fmtNum(amount, 2)}${currency ? ` ${currency}` : ""}` : "",
      count !== null ? `across ${fmtNum(count, 0)} revolver draw${count === 1 ? "" : "s"}` : "",
      starting !== null && ending !== null
        ? `loan balance ${fmtNum(starting, 2)} → ${fmtNum(ending, 2)}`
        : ending !== null ? `ending margin loan ${fmtNum(ending, 2)}` : "",
      rate !== null ? `rate ${fmtPct(rate, 2)} ann.` : "",
      repaid !== null && repaid > 0 ? `repaid ${fmtNum(repaid, 2)} same day` : "",
      reasons ? `for ${reasons}` : "",
    ].filter(Boolean);
    return parts.join(" · ");
  }
  if (event === "margin_repayment") {
    const amount = num("amount");
    const starting = num("starting_balance");
    const ending = num("ending_balance");
    return [
      amount !== null ? `Repaid ${fmtNum(amount, 2)}${currency ? ` ${currency}` : ""} of margin loan` : "",
      starting !== null && ending !== null ? `loan balance ${fmtNum(starting, 2)} → ${fmtNum(ending, 2)}` : "",
    ].filter(Boolean).join(" · ");
  }
  if (event === "cash_buffer_shortfall") {
    const shortfall = num("amount_base");
    const target = num("target_base");
    const available = num("available_base");
    return `Cash-buffer floor shortfall ${fmtNum(shortfall, 2)} (target ${fmtNum(target, 2)}, available ${fmtNum(available, 2)}); borrowing unavailable.`;
  }
  if (event === "index_removal_exit") {
    const price = num("price");
    const qty = num("quantity");
    return [
      `Sold ${fmtNum(qty, 0)} ${String(e.symbol ?? "")}${price !== null ? ` @ ${fmtNum(price, 2)}` : ""}`,
      `after leaving ${String(e.index ?? "the index")} (forced exit at T+1 close)`,
    ].join(" ");
  }
  const keys = [
    "symbol", "from", "to", "index", "quantity", "side", "price", "amount_per_share",
    "cash_local", "currency", "factor", "contracts", "old_close", "new_close", "old_fill",
    "new_fill", "amount_local", "required_local", "amount_base", "target_base",
    "available_base", "reason", "liquidation_price", "haircut_bps", "sessions_missing",
  ];
  return keys
    .filter((k) => e[k] !== undefined && e[k] !== null && e[k] !== "")
    .map((k) => `${k}: ${typeof e[k] === "number" ? fmtNum(e[k] as number, 4) : String(e[k])}`)
    .join(" · ");
}

function eventLabel(event: string): string {
  const labels: Record<string, string> = {
    margin_borrow: "Margin borrow — daily total",
    margin_repayment: "Margin repayment — daily total",
    index_removal_exit: "Index-removal exit",
    cash_buffer_shortfall: "Cash-buffer shortfall",
    short_collateral_pledge: "Short collateral pledged",
    short_collateral_release: "Short collateral released",
    futures_margin_vm_draw: "Futures margin used for VM",
    futures_margin_posting: "Futures margin posted",
    futures_margin_release: "Futures margin released",
    futures_margin_transfer: "Futures margin transferred",
    futures_roll: "Futures roll",
    futures_roll_skipped: "Futures roll skipped",
    short_sale: "Short sale",
    short_cover: "Short cover",
    short_borrow_accrual: "Short borrow accrual",
  };
  return labels[event] ?? event.replaceAll("_", " ");
}

const REJECTION_INFO: Record<string, { label: string; description: string }> = {
  not_index_member: {
    label: "Not in PIT index at execution",
    description: "The signal on day T included this name while it was a point-in-time index constituent, but it was no longer a member at the T+1 execution close (typically an index add/remove effective that session). New buys/increases in non-members are skipped; exits from held names remain allowed and are logged as index-removal exits.",
  },
  below_min_price: {
    label: "Below minimum price",
    description: "Price was below the configured minimum price threshold.",
  },
  below_min_adv_dollars: {
    label: "Below minimum ADV",
    description: "Trailing average daily dollar volume was below the minimum threshold.",
  },
  no_price: {
    label: "No price on execution date",
    description: "No usable closing price was available for the symbol on that date.",
  },
  no_bar_on_date: {
    label: "No bar on execution date",
    description: "No market-data bar existed for the symbol on that date.",
  },
  incomplete_bar: {
    label: "Incomplete bar",
    description: "Price or volume data was missing/invalid on the execution date.",
  },
  no_valid_price: {
    label: "Invalid price",
    description: "Price was missing or non-positive on the execution date.",
  },
  no_volume: {
    label: "No volume",
    description: "No traded volume was reported on the execution date.",
  },
  no_adv: {
    label: "No ADV history",
    description: "No trailing average-volume observations were available.",
  },
  below_volume_cap: {
    label: "ADV cap below one unit",
    description: "The participation-rate cap rounded below one share or contract.",
  },
  residual_expired: {
    label: "Residual order expired",
    description: "An unfilled residual order reached its expiry before completing.",
  },
  unknown_instrument: {
    label: "Unknown instrument",
    description: "Instrument metadata was unavailable for the symbol.",
  },
  continuous_futures_not_tradable: {
    label: "Continuous futures alias",
    description: "A continuous futures alias is signal-only and must resolve to a dated contract.",
  },
  invalid_contract_notional: {
    label: "Invalid contract notional",
    description: "Futures contract price or point value was invalid.",
  },
  missing_contract_bar: {
    label: "Missing contract bar",
    description: "No bar was available for the dated futures contract.",
  },
};

function rejectionInfo(reason: string): { label: string; description: string } {
  return REJECTION_INFO[reason] ?? {
    label: reason.replaceAll("_", " "),
    description: "Order could not be executed under the simulation rules.",
  };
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
    const series: NamedSeries[] = [{
      name: "Portfolio NAV", color: "var(--series-1)",
      points: result.nav.map((p) => ({ date: p.date, value: p.nav })),
    }];
    if (result.benchmark?.nav?.length) {
      series.push({
        name: `${result.benchmark.name} (${result.benchmark.symbol})`,
        color: "var(--series-2)",
        points: result.benchmark.nav.map((p) => ({ date: p.date, value: p.nav })),
      });
    }
    return series;
  }, [result]);

  const rejectionSummary = useMemo(() => {
    const rejected = result?.rejected ?? [];
    const summaryRaw = result?.summary.rejected_by_reason;
    const hasFullCounts = Boolean(summaryRaw && Object.keys(summaryRaw).length > 0);
    const counts: Record<string, number> = {};
    if (hasFullCounts && summaryRaw) {
      for (const [reason, count] of Object.entries(summaryRaw)) counts[reason] = Number(count ?? 0);
    } else {
      for (const r of rejected) counts[r.reason] = (counts[r.reason] ?? 0) + 1;
    }
    const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
    const total = Number(result?.summary.rejected ?? rejected.length);
    const sampleSeen = new Set<string>();
    const samples: AccountingResult["rejected"] = [];
    for (const r of rejected) {
      const key = `${r.reason}::${r.symbol}`;
      if (sampleSeen.has(key)) continue;
      sampleSeen.add(key);
      samples.push(r);
      if (samples.length >= 8) break;
    }
    return {
      entries,
      counts,
      total,
      hasFullCounts,
      sampled: total > rejected.length,
      samples,
    };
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
  const weightHistory = meta?.weight_history ?? [];
  const sleeveMetrics = meta?.sleeve_metrics ?? {};
  const weightChartColors = [
    "var(--series-1)", "var(--series-2)", "var(--series-3)",
    "var(--series-4)", "var(--series-5)", "var(--series-6)",
  ];
  const weightChartSeries: NamedSeries[] = weightHistory.length > 1
    ? sleeves.map((s, idx) => ({
        name: s.name,
        color: weightChartColors[idx % weightChartColors.length],
        points: weightHistory.map((p) => ({
          date: p.decision_date,
          value: Number(p.weights?.[s.name] ?? 0),
        })),
      }))
    : [];
  const baseCurrency = result.trial_balance?.base_currency ?? result.pnl_attribution?.base_currency ?? "";
  const marginEventList = (events ?? []).filter(
    (e) => e.event === "margin_borrow" || e.event === "margin_repayment",
  );
  const totalBorrowed = (events ?? [])
    .filter((e) => e.event === "margin_borrow")
    .reduce((sum, e) => sum + Number(e.amount ?? 0), 0);
  const totalRepaid = (events ?? []).reduce((sum, e) => {
    if (e.event === "margin_repayment") return sum + Number(e.amount ?? 0);
    if (e.event === "margin_borrow") return sum + Number(e.repaid ?? 0);
    return sum;
  }, 0);
  const peakMarginLoan = (result.exposure ?? []).reduce(
    (peak, row) => Math.max(peak, Number(row.margin_loan ?? 0)),
    0,
  );
  const endingMarginLoan = (result.exposure ?? []).length > 0
    ? Number(result.exposure[result.exposure.length - 1].margin_loan ?? 0)
    : 0;
  const marginInterestExpense = Number(result.cost_totals?.interest_expense ?? 0);
  const hasMarginActivity =
    totalBorrowed > 0 || totalRepaid > 0 || peakMarginLoan > 0 || marginInterestExpense > 0;
  const rawDiag = result.diagnostics as Record<string, unknown>;
  const warmupDiag = rawDiag.warmup as
    | { requested_start?: string; effective_start?: string; warmup_days?: number; data_coverage_start?: string | null; start_adjusted?: boolean }
    | undefined;
  const capacityDiag = rawDiag.execution_capacity as
    | { avg_gross_exposure_pct_nav?: number | null; avg_cash_pct_nav?: number | null; orders_capped?: number; residual_orders_expired?: number; below_min_adv_rejections?: number; capacity_limited?: boolean }
    | undefined;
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
              <a
                className="rounded px-2 py-1"
                style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
                href={`${API_BASE}/accounting/runs/${runId}/export?format=pdf&template=board_review`}
                title="Full multi-page Board / Investment Committee review"
              >
                PDF Board Review
              </a>
              <a
                className="rounded px-2 py-1"
                style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
                href={`${API_BASE}/accounting/runs/${runId}/export?format=pdf&template=ic_pack`}
                title="Four-page Investment Committee pack"
              >
                PDF IC Pack
              </a>
              <a
                className="rounded px-2 py-1"
                style={{ background: "var(--panel-raised)", color: "var(--series-1)" }}
                href={`${API_BASE}/accounting/runs/${runId}/export?format=pdf&template=fact_sheet`}
                title="One-page dense Investor / LP fact sheet"
              >
                PDF Fact Sheet
              </a>
            </>
          )}
        </div>
      </div>

      {tab === "summary" && (
        <div className="flex flex-col gap-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
            {[
              ["Final NAV", fmtNum(result.summary.final_nav)],
              ["Total Return", fmtPct(result.summary.total_return)],
              ["Annualized Return", fmtPct(result.summary.annualized_return)],
              ["Annualized Vol", fmtPct(result.summary.annualized_vol)],
              ["Sharpe", fmtNum(result.summary.sharpe)],
              ["Sortino", fmtNum(result.summary.sortino)],
              ["Max Drawdown", fmtPct(result.summary.max_drawdown)],
              ["Calmar", fmtNum(result.summary.calmar)],
              ["Trading Days", String(result.summary.trading_days ?? result.nav.length)],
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

          {warmupDiag?.start_adjusted && (
            <div className="rounded px-3 py-2 text-[11px]" style={{ background: "var(--panel-raised)", border: "1px solid var(--border)", color: "var(--text-secondary)" }}>
              <b style={{ color: "var(--text-primary)" }}>Warmup start adjusted:</b>{" "}
              requested start {warmupDiag.requested_start} moved to {warmupDiag.effective_start} to provide{" "}
              {warmupDiag.warmup_days ?? 0} calendar days of warmup history
              {warmupDiag.data_coverage_start ? ` (price history begins ${warmupDiag.data_coverage_start})` : ""}.
              Trading begins on the first session at/after the adjusted start instead of carrying a flat no-trade prefix.
            </div>
          )}
          {capacityDiag?.capacity_limited && (
            <div className="rounded px-3 py-2 text-[11px]" style={{ background: "var(--panel-raised)", border: "1px solid var(--status-warning, #c98500)", color: "var(--text-secondary)" }}>
              <b style={{ color: "var(--status-warning, #c98500)" }}>Liquidity / capacity limited:</b>{" "}
              average gross exposure was {fmtPct(capacityDiag.avg_gross_exposure_pct_nav)} with{" "}
              {fmtPct(capacityDiag.avg_cash_pct_nav)} average cash. Orders were clipped to the ADV participation cap
              ({capacityDiag.orders_capped ?? 0} capping events; {capacityDiag.residual_orders_expired ?? 0} residuals expired;{" "}
              {capacityDiag.below_min_adv_rejections ?? 0} below min-ADV rejections). A flat/under-invested NAV can reflect
              mandate size vs. universe liquidity, residual-expiry settings, or an illiquid low-volatility selection rather than missing signals.
            </div>
          )}

          <section className="panel p-3">
            <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
              <span className="panel-label">Ex-post risk &amp; return statistics</span>
              <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                Daily returns, annualized with 252 trading days, risk-free 0%, net of modelled costs
              </span>
            </div>
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <table className="tabular w-full text-[11.5px]">
                <tbody>
                  {([
                    ["Annualized return", fmtPct(result.summary.annualized_return)],
                    ["Annualized volatility", fmtPct(result.summary.annualized_vol)],
                    ["Sharpe ratio", fmtNum(result.summary.sharpe)],
                    ["Sortino ratio", fmtNum(result.summary.sortino)],
                    ["Calmar ratio", fmtNum(result.summary.calmar)],
                    ["Omega ratio", fmtNum(result.summary.omega)],
                    ["Max drawdown", fmtPct(result.summary.max_drawdown)],
                    ["Max drawdown duration (days)", fmtNum(result.summary.max_drawdown_duration_days, 0)],
                    ["Ulcer index", fmtPct(result.summary.ulcer_index)],
                    ["Positive day rate", fmtPct(result.summary.positive_day_rate)],
                  ] as [string, string][]).map(([label, value]) => (
                    <tr key={label} style={{ borderBottom: "1px solid var(--border)" }}>
                      <td className="py-0.5">{label}</td>
                      <td className="py-0.5 text-right">{value}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <table className="tabular w-full text-[11.5px]">
                <tbody>
                  {([
                    ["VaR 95% (daily, historical)", fmtPct(result.summary.historical_var_95)],
                    ["CVaR 95% (daily, historical)", fmtPct(result.summary.historical_cvar_95)],
                    ["Skewness (daily)", fmtNum(result.summary.skewness)],
                    ["Excess kurtosis (daily)", fmtNum(result.summary.kurtosis)],
                    ["Best day", fmtPct(result.summary.best_day)],
                    ["Worst day", fmtPct(result.summary.worst_day)],
                    ["Trading days", String(result.summary.trading_days ?? result.nav.length)],
                    ["Fills", String(result.summary.fills ?? 0)],
                    ["Rejected / residual orders", `${result.summary.rejected ?? 0} / ${result.summary.residuals ?? 0}`],
                    ["Ledger balanced", result.trial_balance.balanced ? "Yes" : "No"],
                  ] as [string, string][]).map(([label, value]) => (
                    <tr key={label} style={{ borderBottom: "1px solid var(--border)" }}>
                      <td className="py-0.5">{label}</td>
                      <td className="py-0.5 text-right">{value}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {sleeves.length > 0 && (
            <section className="panel p-3">
              <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                <span className="panel-label">
                  {result.diagnostics.optimization ? "Optimized Sleeve Allocation — walk-forward" : "Sleeve Allocation"}
                </span>
                {meta?.dynamic_allocation && (
                  <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                    {meta.allocation_rebalance_frequency ?? "monthly"} ex-ante rebalance · {meta.rebalance_count ?? weightHistory.length} decision{weightHistory.length === 1 ? "" : "s"} · latest weights shown
                  </span>
                )}
              </div>
              <div className="overflow-x-auto">
                <table className="tabular w-full text-[11.5px]">
                  <thead>
                    <tr style={{ color: "var(--text-muted)" }}>
                      <th className="text-left">Sleeve</th>
                      <th className="text-right">Latest weight</th>
                      {meta?.dynamic_allocation && <th className="text-right">Average</th>}
                      {meta?.dynamic_allocation && <th className="text-right">Min–max</th>}
                      <th className="text-right">Ann. return</th>
                      <th className="text-right">Ann. vol</th>
                      <th className="text-right">Realized IR</th>
                      <th className="text-right">Active risk</th>
                      <th className="text-right">Rebalance / trading days</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sleeves.map((s) => {
                      const sm = sleeveMetrics[s.name];
                      return (
                        <tr key={s.name} style={{ borderTop: "1px solid var(--border)" }}>
                          <td className="py-1 pr-2">{s.name}</td>
                          <td className="py-1 text-right">{fmtPct(s.weight)}</td>
                          {meta?.dynamic_allocation && <td className="py-1 text-right">{fmtPct(sm?.weight_average ?? s.weight)}</td>}
                          {meta?.dynamic_allocation && (
                            <td className="py-1 text-right">
                              {fmtPct(sm?.weight_min ?? s.weight)}–{fmtPct(sm?.weight_max ?? s.weight)}
                            </td>
                          )}
                          <td className="py-1 text-right">{fmtPct(sm?.annualized_return)}</td>
                          <td className="py-1 text-right">{fmtPct(sm?.annualized_vol)}</td>
                          <td className="py-1 text-right">{fmtNum(sm?.information_ratio)}</td>
                          <td className="py-1 text-right">{fmtPct(sm?.active_risk_annualized)}</td>
                          <td className="py-1 text-right">{s.rebalance_days} / {s.trading_days}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              {meta?.optimize_mode === "target_te" && (
                <div className="mt-3 rounded border px-3 py-2 text-[11.5px]" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}>
                  <div className="flex flex-wrap gap-x-4 gap-y-1">
                    <span>Target TE: <b>{fmtPct(meta.target_tracking_error, 2)}</b></span>
                    <span>
                      Expected ex-ante TE (latest rebalance{meta.estimation_end ? `; data through ${meta.estimation_end}` : ""}):{" "}
                      <b>{fmtPct(meta.ex_ante_tracking_error, 2)}</b>
                    </span>
                    <span>Avg / max ex-ante TE: <b>{fmtPct(meta.ex_ante_tracking_error_avg, 2)} / {fmtPct(meta.ex_ante_tracking_error_max, 2)}</b></span>
                    <span>
                      Ex-post realized TE{meta.ex_post_benchmark_symbol ? ` vs ${meta.ex_post_benchmark_symbol}` : ""}:{" "}
                      <b>{fmtPct(meta.ex_post_tracking_error, 2)}</b>
                    </span>
                  </div>
                  <p className="mt-1 text-[10.5px] leading-snug" style={{ color: "var(--text-muted)" }}>
                    Each allocation decision constrains expected ex-ante {meta.te_basis === "benchmark_tracking_error" ? "tracking error versus the benchmark" : "portfolio volatility (benchmark-relative covariance was unavailable)"} using only return data strictly before that decision date (no lookahead); targets execute at T+1 close. The blended result is then simulated ex-post, so realized TE can differ from the target.
                  </p>
                </div>
              )}
            </section>
          )}

          {weightHistory.length > 0 && (
            <section className="panel p-3">
              <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                <span className="panel-label">Sleeve Weight History — ex-ante walk-forward allocation</span>
                <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                  Allocation re-estimated every {meta?.allocation_rebalance_frequency ?? "monthly"} rebalance using prior ex-post returns only
                </span>
              </div>
              {weightChartSeries.length > 0 && (
                <div className="mb-3">
                  <MultiSeriesChart series={weightChartSeries} height={240} valueFormat="number" />
                </div>
              )}
              <div className="max-h-96 overflow-auto rounded border" style={{ borderColor: "var(--border)" }}>
                <table className="tabular w-full text-[11px]">
                  <thead style={{ position: "sticky", top: 0, background: "var(--panel)" }}>
                    <tr style={{ color: "var(--text-muted)" }}>
                      <th className="whitespace-nowrap px-2 py-1 text-left">Decision (T)</th>
                      <th className="whitespace-nowrap px-2 py-1 text-left">Exec (T+1 close)</th>
                      <th className="whitespace-nowrap px-2 py-1 text-left">Estimation window (prior ex-post)</th>
                      {sleeves.map((s) => (
                        <th key={s.name} className="whitespace-nowrap px-2 py-1 text-right">{s.name}</th>
                      ))}
                      <th className="whitespace-nowrap px-2 py-1 text-right">Ex-ante TE</th>
                      <th className="whitespace-nowrap px-2 py-1 text-right">Exp. return</th>
                      <th className="whitespace-nowrap px-2 py-1 text-right">Exp. vol</th>
                      <th className="whitespace-nowrap px-2 py-1 text-left">Basis / reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {weightHistory.map((p, idx) => (
                      <tr key={`${p.decision_date}-${idx}`} style={{ borderTop: "1px solid var(--border)" }}>
                        <td className="whitespace-nowrap px-2 py-1">{p.decision_date}</td>
                        <td className="whitespace-nowrap px-2 py-1">{p.execution_date ?? "—"}</td>
                        <td className="whitespace-nowrap px-2 py-1">
                          {p.estimation_start && p.estimation_end
                            ? `${p.estimation_start} → ${p.estimation_end} (${p.estimation_observations} obs)`
                            : "— (initial seed weights)"}
                        </td>
                        {sleeves.map((s) => (
                          <td key={s.name} className="whitespace-nowrap px-2 py-1 text-right">
                            {fmtPct(p.weights?.[s.name] ?? 0)}
                          </td>
                        ))}
                        <td className="whitespace-nowrap px-2 py-1 text-right">{fmtPct(p.ex_ante_tracking_error)}</td>
                        <td className="whitespace-nowrap px-2 py-1 text-right">{fmtPct(p.expected_return_annualized)}</td>
                        <td className="whitespace-nowrap px-2 py-1 text-right">{fmtPct(p.expected_volatility_annualized)}</td>
                        <td className="whitespace-nowrap px-2 py-1">
                          {p.te_basis ? p.te_basis.replaceAll("_", " ") : "—"}
                          {p.reason ? ` · ${p.reason.replaceAll("_", " ")}` : ""}
                          {p.benchmark_symbol ? ` · ${p.benchmark_symbol}` : ""}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="mt-3 overflow-x-auto">
                <div className="panel-label mb-1">Sleeve signal / risk diagnostics (expected drivers of separate weights)</div>
                <table className="tabular w-full text-[11.5px]">
                  <thead>
                    <tr style={{ color: "var(--text-muted)" }}>
                      <th className="text-left">Sleeve</th>
                      <th className="text-right">Ann. return</th>
                      <th className="text-right">Ann. vol</th>
                      <th className="text-right">Sharpe</th>
                      <th className="text-right">Active return</th>
                      <th className="text-right">Active risk (TE)</th>
                      <th className="text-right">Info ratio</th>
                      <th className="text-right">IC</th>
                      <th className="text-right">Breadth (BR)</th>
                      <th className="text-right">Effective BR</th>
                      <th className="text-right">Implied IR</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sleeves.map((s) => {
                      const sm = sleeveMetrics[s.name];
                      return (
                        <tr key={s.name} style={{ borderTop: "1px solid var(--border)" }}>
                          <td className="py-1 pr-2">{s.name}</td>
                          <td className="py-1 text-right">{fmtPct(sm?.annualized_return)}</td>
                          <td className="py-1 text-right">{fmtPct(sm?.annualized_vol)}</td>
                          <td className="py-1 text-right">{fmtNum(sm?.sharpe)}</td>
                          <td className="py-1 text-right">{fmtPct(sm?.active_return_annualized)}</td>
                          <td className="py-1 text-right">{fmtPct(sm?.active_risk_annualized)}</td>
                          <td className="py-1 text-right">{fmtNum(sm?.information_ratio)}</td>
                          <td className="py-1 text-right">{fmtNum(sm?.information_coefficient)}</td>
                          <td className="py-1 text-right">{fmtNum(sm?.breadth, 0)}</td>
                          <td className="py-1 text-right">{fmtNum(sm?.effective_breadth, 0)}</td>
                          <td className="py-1 text-right">{fmtNum(sm?.implied_information_ratio)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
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

          {result.benchmark && (
            <section className="panel p-3">
              <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                <span className="panel-label">
                  Benchmark comparison — {result.benchmark.name} ({result.benchmark.symbol})
                </span>
                <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                  PIT index benchmark · {result.benchmark.kind.replaceAll("_", " ")} · Norgate membership/price data (no daily constituent weights) · rf 0%
                </span>
              </div>
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
                <div className="overflow-x-auto">
                  <table className="tabular w-full text-[11.5px]">
                    <thead>
                      <tr style={{ color: "var(--text-muted)" }}>
                        <th className="pb-1 text-left font-normal">Metric</th>
                        <th className="pb-1 text-right font-normal">Portfolio</th>
                        <th className="pb-1 text-right font-normal">Benchmark</th>
                        <th className="pb-1 text-right font-normal">Active</th>
                      </tr>
                    </thead>
                    <tbody>
                      {([
                        ["Total return", result.summary.total_return, result.benchmark.metrics.total_return, null, true],
                        ["Annualized return", result.summary.annualized_return, result.benchmark.metrics.annualized_return, result.benchmark.comparison.active_return_annualized, true],
                        ["Annualized volatility", result.summary.annualized_vol, result.benchmark.metrics.annualized_vol, null, true],
                        ["Sharpe", result.summary.sharpe, result.benchmark.metrics.sharpe, null, false],
                        ["Sortino", result.summary.sortino, result.benchmark.metrics.sortino, null, false],
                        ["Calmar", result.summary.calmar, result.benchmark.metrics.calmar, null, false],
                        ["Omega", result.summary.omega, result.benchmark.metrics.omega, null, false],
                        ["Max drawdown", result.summary.max_drawdown, result.benchmark.metrics.max_drawdown, null, true],
                        ["Max drawdown duration (days)", result.summary.max_drawdown_duration_days, result.benchmark.metrics.max_drawdown_duration_days, null, false],
                        ["Ulcer index", result.summary.ulcer_index, result.benchmark.metrics.ulcer_index, null, true],
                        ["VaR 95% (daily)", result.summary.historical_var_95, result.benchmark.metrics.historical_var_95, null, true],
                        ["CVaR 95% (daily)", result.summary.historical_cvar_95, result.benchmark.metrics.historical_cvar_95, null, true],
                        ["Positive day rate", result.summary.positive_day_rate, result.benchmark.metrics.positive_day_rate, null, true],
                        ["Best day", result.summary.best_day, result.benchmark.metrics.best_day, null, true],
                      ] as [string, number | null | undefined, number | null | undefined, number | null | undefined, boolean][]).map(([label, port, bm, active, isPct]) => (
                        <tr key={label} style={{ borderTop: "1px solid var(--border)" }}>
                          <td className="py-1">{label}</td>
                          <td className="py-1 text-right">{isPct ? fmtPct(port) : fmtNum(port)}</td>
                          <td className="py-1 text-right" style={{ color: "var(--series-2)" }}>{isPct ? fmtPct(bm) : fmtNum(bm)}</td>
                          <td className="py-1 text-right" style={{ color: active != null && active < 0 ? "var(--status-critical)" : undefined }}>
                            {active == null ? "—" : isPct ? fmtPct(active) : fmtNum(active)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="overflow-x-auto">
                  <table className="tabular w-full text-[11.5px]">
                    <thead>
                      <tr style={{ color: "var(--text-muted)" }}>
                        <th className="pb-1 text-left font-normal">Ex-post relative metric</th>
                        <th className="pb-1 text-right font-normal">Value</th>
                      </tr>
                    </thead>
                    <tbody>
                      {([
                        ["Information ratio", result.benchmark.comparison.information_ratio, false],
                        ["Tracking error (ann.)", result.benchmark.comparison.tracking_error, true],
                        ["Active return (ann.)", result.benchmark.comparison.active_return_annualized, true],
                        ["Hit rate (active days)", result.benchmark.comparison.hit_rate, true],
                        ["Beta", result.benchmark.comparison.beta, false],
                        ["Jensen's alpha (ann.)", result.benchmark.comparison.jensens_alpha, true],
                        ["Appraisal ratio", result.benchmark.comparison.appraisal_ratio, false],
                        ["Up capture", result.benchmark.comparison.up_capture, false],
                        ["Down capture", result.benchmark.comparison.down_capture, false],
                        ["Treynor ratio", result.benchmark.comparison.treynor_ratio, false],
                        ["M2 absolute", result.benchmark.comparison.m2_absolute, true],
                        ["M2 alpha", result.benchmark.comparison.m2_alpha, true],
                        ["Correlation", result.benchmark.comparison.correlation, false],
                        ["R-squared", result.benchmark.comparison.r_squared, false],
                        ["Ulcer index", result.benchmark.comparison.ulcer_index, true],
                        ["Omega ratio", result.benchmark.comparison.omega, false],
                        ["Skewness", result.benchmark.comparison.skewness, false],
                        ["Excess kurtosis", result.benchmark.comparison.kurtosis, false],
                        ["Benchmark Sharpe", result.benchmark.comparison.benchmark_sharpe, false],
                      ] as [string, number | null | undefined, boolean][]).map(([label, value, isPct]) => (
                        <tr key={label} style={{ borderTop: "1px solid var(--border)" }}>
                          <td className="py-1">{label}</td>
                          <td className="py-1 text-right">{isPct ? fmtPct(value) : fmtNum(value)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>
          )}

          <section className="panel p-3">
            <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
              <span className="panel-label">P&amp;L Attribution &amp; Balance-Sheet Reconciliation</span>
              <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                Complete income, marking, expense, asset, liability and equity mini-report — components sum to net P&amp;L; assets − liabilities = NAV
              </span>
            </div>
            <PnlAttributionReport result={result} />
          </section>

          <section className="panel p-3">
            <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
              <span className="panel-label">Rejections &amp; Execution Exceptions</span>
              <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                Total rejected orders: <b style={{ color: "var(--text-primary)" }}>{fmtNum(rejectionSummary.total, 0)}</b>
                {rejectionSummary.sampled
                  ? ` · ${rejectionSummary.hasFullCounts ? "reason counts cover the full run; details show stored samples" : `counts/details based on the stored ${result.rejected.length}-order sample`}`
                  : ""}
              </span>
            </div>
            {rejectionSummary.entries.length === 0 ? (
              <div className="text-[11.5px]" style={{ color: "var(--text-muted)" }}>No rejected orders were recorded in this run.</div>
            ) : (
              <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(300px,0.9fr)_minmax(0,1.4fr)]">
                <div>
                  <div className="panel-label mb-1">By reason</div>
                  <table className="tabular w-full text-[11.5px]">
                    <thead>
                      <tr style={{ color: "var(--text-muted)" }}>
                        <th className="pb-1 text-left font-normal">Reason</th>
                        <th className="pb-1 text-right font-normal">Orders</th>
                        <th className="pb-1 text-right font-normal">Share</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rejectionSummary.entries.map(([reason, count]) => {
                        const info = rejectionInfo(reason);
                        const share = rejectionSummary.total > 0 ? count / rejectionSummary.total : null;
                        return (
                          <tr key={reason} style={{ borderTop: "1px solid var(--border)" }}>
                            <td className="py-1 pr-2" title={info.description}>
                              <div>{info.label}</div>
                              <div className="text-[10px] leading-snug" style={{ color: "var(--text-muted)" }}>{info.description}</div>
                            </td>
                            <td className="py-1 text-right align-top">{fmtNum(count, 0)}</td>
                            <td className="py-1 text-right align-top" style={{ color: "var(--text-muted)" }}>{fmtPct(share, 1)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                <div>
                  <div className="mb-1 flex items-baseline justify-between gap-2">
                    <span className="panel-label">Rejected order samples</span>
                    <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                      One representative sample per symbol + reason
                    </span>
                  </div>
                  <div className="max-h-72 overflow-auto rounded border" style={{ borderColor: "var(--border)" }}>
                    <table className="tabular w-full text-[11.5px]">
                      <thead style={{ position: "sticky", top: 0, background: "var(--panel)" }}>
                        <tr style={{ color: "var(--text-muted)" }}>
                          <th className="px-2 py-1 text-left font-normal">Date</th>
                          <th className="px-2 py-1 text-left font-normal">Symbol</th>
                          <th className="px-2 py-1 text-left font-normal">Side</th>
                          <th className="px-2 py-1 text-right font-normal">Requested qty</th>
                          <th className="px-2 py-1 text-right font-normal">Target wt</th>
                          <th className="px-2 py-1 text-left font-normal">Reason</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rejectionSummary.samples.map((r, idx) => {
                          const info = rejectionInfo(r.reason);
                          return (
                            <tr key={`${r.date ?? "na"}-${r.symbol}-${r.reason}-${idx}`} style={{ borderTop: "1px solid var(--border)" }}>
                              <td className="px-2 py-0.5 whitespace-nowrap">{r.date ?? "—"}</td>
                              <td className="px-2 py-0.5">{r.symbol}</td>
                              <td className="px-2 py-0.5">{r.side}</td>
                              <td className="px-2 py-0.5 text-right">{fmtNum(r.requested_quantity, 0)}</td>
                              <td className="px-2 py-0.5 text-right">{fmtPct(r.target_weight, 2)}</td>
                              <td className="px-2 py-0.5" title={info.description}>
                                {info.label}
                                <span className="ml-1 text-[10px]" style={{ color: "var(--text-muted)" }}>({r.reason})</span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            )}
            {capacityDiag && (
              ((capacityDiag.orders_capped ?? 0) > 0 ||
                (capacityDiag.residual_orders_expired ?? 0) > 0 ||
                (capacityDiag.below_min_adv_rejections ?? 0) > 0) && (
                <div className="mt-2 flex flex-wrap gap-2 text-[11px]">
                  <span className="rounded px-2 py-0.5" style={{ background: "var(--panel-raised)" }}>
                    ADV-capped orders: {capacityDiag.orders_capped ?? 0}
                  </span>
                  <span className="rounded px-2 py-0.5" style={{ background: "var(--panel-raised)" }}>
                    Residuals expired: {capacityDiag.residual_orders_expired ?? 0}
                  </span>
                  <span className="rounded px-2 py-0.5" style={{ background: "var(--panel-raised)" }}>
                    Min-ADV rejections: {capacityDiag.below_min_adv_rejections ?? 0}
                  </span>
                </div>
              )
            )}
          </section>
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
                      Total cash {fmtNum(holdings.margin.cash as number)}
                    </span>
                    <span className="rounded px-2 py-1" style={{ background: "var(--panel-raised)" }}>
                      Operating {fmtNum(holdings.margin.operating_cash as number)}
                    </span>
                    <span className="rounded px-2 py-1" style={{ background: "var(--panel-raised)" }}>
                      Restricted collateral {fmtNum(holdings.margin.restricted_cash as number)}
                    </span>
                    <span className="rounded px-2 py-1" style={{ background: "var(--panel-raised)" }}>
                      Parked (swept) {fmtNum(holdings.margin.parked_cash as number)}
                    </span>
                    <span className="rounded px-2 py-1" style={{ background: "var(--panel-raised)" }}>
                      Free / available {fmtNum(holdings.margin.free_cash as number)}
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
                  <div className="panel-label mb-1">Cash by currency (local currency)</div>
                  <div className="overflow-auto rounded border" style={{ borderColor: "var(--border)" }}>
                    <table className="tabular w-full text-[11px]">
                      <thead>
                        <tr style={{ color: "var(--text-muted)" }}>
                          <th className="px-2 py-1 text-left">CCY</th>
                          <th className="px-2 py-1 text-right" title="Unrestricted asset:cash balance outside subaccounts">Operating</th>
                          <th className="px-2 py-1 text-right" title="Per-short asset:short_collateral:<SYMBOL> subaccounts">Restricted collateral</th>
                          <th className="px-2 py-1 text-right" title="asset:parked_cash swept cash earning policy rate minus spread">Parked (swept)</th>
                          <th className="px-2 py-1 text-right" title="Per-contract asset:futures_margin:<SYMBOL> initial margin subaccounts">Futures margin</th>
                          <th className="px-2 py-1 text-right" title="Operating + parked cash available for trading/FX/margin">Free / available</th>
                          <th className="px-2 py-1 text-right" title="Operating + parked + restricted collateral (cash and equivalents; futures margin shown separately)">Total cash</th>
                          <th className="px-2 py-1 text-right" title="Total cash converted to base currency at the day's FX rate">Base value</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(holdings?.cash ?? []).map((c) => (
                          <tr key={c.currency} style={{ borderTop: "1px solid var(--border)" }}>
                            <td className="px-2 py-0.5">{c.currency}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(c.operating_cash)}</td>
                            <td className="px-2 py-0.5 text-right" style={{ color: c.restricted_cash > 0 ? "var(--status-warning)" : undefined }}>{fmtNum(c.restricted_cash)}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(c.parked_cash)}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(c.futures_margin_cash ?? 0)}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(c.free_cash)}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(c.total_cash)}</td>
                            <td className="px-2 py-0.5 text-right">{fmtNum(c.total_cash_base)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {(holdings?.cash_subaccounts ?? []).length > 0 && (
                    <div className="mt-2 overflow-auto rounded border" style={{ borderColor: "var(--border)" }}>
                      <table className="tabular w-full text-[11px]">
                        <thead>
                          <tr style={{ color: "var(--text-muted)" }}>
                            <th className="px-2 py-1 text-left">Cash subaccount</th>
                            <th className="px-2 py-1 text-left">Symbol</th>
                            <th className="px-2 py-1 text-left">CCY</th>
                            <th className="px-2 py-1 text-right">Balance (local)</th>
                            <th className="px-2 py-1 text-right">Balance (base)</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(holdings?.cash_subaccounts ?? []).map((sc) => (
                            <tr key={sc.account} style={{ borderTop: "1px solid var(--border)" }}>
                              <td className="px-2 py-0.5">{sc.kind === "short_collateral" ? "Short collateral" : "Futures margin"}</td>
                              <td className="px-2 py-0.5">{sc.symbol}</td>
                              <td className="px-2 py-0.5">{sc.currency}</td>
                              <td className="px-2 py-0.5 text-right">{fmtNum(sc.balance_local)}</td>
                              <td className="px-2 py-0.5 text-right">{fmtNum(sc.balance_base)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                  <div className="mt-2 rounded border p-2 text-[10.5px] leading-relaxed" style={{ borderColor: "var(--border)", background: "var(--panel-raised)", color: "var(--text-muted)" }}>
                    <div className="panel-label mb-1">Cash definitions</div>
                    <div><b style={{ color: "var(--text-secondary)" }}>Operating</b> = unrestricted <code>asset:cash</code> balance outside subaccounts.</div>
                    <div><b style={{ color: "var(--text-secondary)" }}>Restricted collateral</b> = per-short ledger subaccounts (<code>asset:short_collateral:&lt;SYMBOL&gt;</code>) held at <code>short_collateral_ratio</code> (default 102%) x short market value, marked daily and funded automatically from cash/parked/revolver when shorts move against the book.</div>
                    <div><b style={{ color: "var(--text-secondary)" }}>Parked (swept)</b> = <code>asset:parked_cash</code>, swept daily from free operating cash (unless disabled); liquid and disinvested first before borrowing/FX.</div>
                    <div><b style={{ color: "var(--text-secondary)" }}>Futures margin</b> = per-contract ledger subaccounts (<code>asset:futures_margin:&lt;SYMBOL&gt;</code>) for initial margin, with old-to-new contract transfers on roll.</div>
                    <div><b style={{ color: "var(--text-secondary)" }}>Free / available</b> = operating + parked; <b style={{ color: "var(--text-secondary)" }}>Total cash</b> = operating + parked + restricted collateral; futures margin is shown separately.</div>
                  </div>                </div>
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
            <>
              {hasMarginActivity && (
                <div className="mb-3 rounded border p-2.5" style={{ borderColor: "var(--border)", background: "var(--panel-raised)" }}>
                  <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                    <span className="panel-label">Margin borrowing summary</span>
                    <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                      Revolver / margin-loan activity; one consolidated borrow event per day
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-2 md:grid-cols-5 text-[11.5px]">
                    {[
                      ["Total borrowed", fmtNum(totalBorrowed, 2)],
                      ["Total repaid", fmtNum(totalRepaid, 2)],
                      ["Peak margin loan", fmtNum(peakMarginLoan, 2)],
                      ["Ending margin loan", fmtNum(endingMarginLoan, 2)],
                      ["Margin interest expense", fmtNum(marginInterestExpense, 2)],
                    ].map(([label, value]) => (
                      <div key={label} className="rounded border px-2.5 py-2" style={{ borderColor: "var(--border)", background: "var(--panel)" }}>
                        <div className="panel-label">{label}</div>
                        <div className="tabular mt-0.5 text-[13px]">
                          {value}{baseCurrency ? ` ${baseCurrency}` : ""}
                        </div>
                      </div>
                    ))}
                  </div>
                  <p className="mt-2 text-[10.5px] leading-snug" style={{ color: "var(--text-muted)" }}>
                    Intraday revolver draws used to settle buys, collateral, fees or the free-cash floor are
                    summed into one <code>margin_borrow</code> row per day, showing the amount, the number of
                    underlying draws, the loan balance before/after, the annualized revolver rate and the
                    reason breakdown ({marginEventList.length} daily borrow/repayment row{marginEventList.length === 1 ? "" : "s"}).
                  </p>
                </div>
              )}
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
                        }} title={String(e.event ?? "")}>
                          {eventLabel(String(e.event ?? ""))}
                        </td>
                        <td className="px-2 py-0.5">{eventDetail(e, baseCurrency)}</td>
                      </tr>
                    ))}
                    {(events ?? []).length === 0 && (
                      <tr><td colSpan={3} className="px-2 py-3" style={{ color: "var(--text-muted)" }}>No events recorded.</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
            </>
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
