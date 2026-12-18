"use client";

import type {
  AccountingResult,
  PnlAttribution,
  PnlAttributionAsset,
  PnlAttributionComponent,
  PnlAttributionLine,
} from "@/lib/accounting";

function fmtNum(v: number | null | undefined, digits = 0): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const safe = Math.abs(v) < 1e-6 ? 0 : v;
  return safe.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}

function tone(v: number): string | undefined {
  if (v > 0.005) return "var(--status-good)";
  if (v < -0.005) return "var(--status-critical)";
  return "var(--text-muted)";
}

const INCOME_KEYS: [string, string][] = [
  ["dividends", "Dividend income"],
  ["interest_income", "Interest income"],
  ["realized_gain", "Realized gain / (loss)"],
  ["unrealized_gain", "Unrealized gain / (loss)"],
  ["futures_mtm", "Futures variation margin (MTM)"],
  ["fx_pnl", "FX translation & conversion P&L"],
];

const EXPENSE_KEYS: [string, string][] = [
  ["commissions", "Commissions"],
  ["interest_expense", "Margin / financing interest"],
  ["mer", "Management fee (MER)"],
  ["short_borrow_expense", "Short borrow fees"],
  ["dividend_expense", "Short dividend expense"],
];

function fallbackAttribution(result: AccountingResult): PnlAttribution {
  const costs = result.cost_totals ?? {};
  const avgNav = result.nav.length
    ? result.nav.reduce((acc, p) => acc + p.nav, 0) / result.nav.length
    : null;
  const pct = (amount: number) => (avgNav && avgNav > 0 ? amount / avgNav : null);
  const components: PnlAttributionComponent[] = [
    ...INCOME_KEYS.map(([key, label]): PnlAttributionComponent => {
      const amount = Number(costs[key] ?? 0);
      return { key, label, kind: "income", amount, pct_avg_nav: pct(amount) };
    }),
    ...EXPENSE_KEYS.map(([key, label]): PnlAttributionComponent => {
      const amount = -Number(costs[key] ?? 0);
      return { key, label, kind: "expense", amount, pct_avg_nav: pct(amount) };
    }),
  ];
  // Include any additional cost-total key not covered above so the sum stays complete.
  const known = new Set([...INCOME_KEYS.map(([k]) => k), ...EXPENSE_KEYS.map(([k]) => k)]);
  for (const [key, raw] of Object.entries(costs)) {
    if (known.has(key)) continue;
    const amount = Number(raw ?? 0);
    if (Math.abs(amount) < 1e-9) continue;
    components.push({
      key,
      label: key.replaceAll("_", " "),
      kind: "expense",
      amount: -amount,
      pct_avg_nav: pct(-amount),
    });
  }
  const incomeSubtotal = components.filter((c) => c.kind === "income").reduce((s, c) => s + c.amount, 0);
  const expensesSubtotal = components.filter((c) => c.kind === "expense").reduce((s, c) => s + c.amount, 0);
  const netPnl = incomeSubtotal + expensesSubtotal;

  const rows = result.trial_balance?.rows ?? [];
  const lastExposure = result.exposure[result.exposure.length - 1];

  // Assets from the final trial balance (fallback: final exposure snapshot).
  const assetBuckets: Record<string, number> = {
    cash_operating: 0,
    cash_parked: 0,
    restricted_collateral: 0,
    securities_long: 0,
    futures_margin: 0,
    other_assets: 0,
  };
  let sawAssetRow = false;
  for (const row of rows) {
    if (row.account_type !== "asset") continue;
    sawAssetRow = true;
    const acct = row.account;
    const value = row.debit - row.credit;
    if (acct === "asset:cash") assetBuckets.cash_operating += value;
    else if (acct === "asset:parked_cash") assetBuckets.cash_parked += value;
    else if (
      acct === "asset:short_collateral" ||
      acct.startsWith("asset:short_collateral:") ||
      acct === "asset:short_collateral_valuation"
    ) assetBuckets.restricted_collateral += value;
    else if (acct === "asset:securities" || acct.startsWith("asset:securities:")) assetBuckets.securities_long += value;
    else if (
      acct === "asset:futures_margin" ||
      acct.startsWith("asset:futures_margin:") ||
      acct === "asset:futures_margin_valuation" ||
      acct === "asset:margin_deposit" ||
      acct === "asset:margin_deposit_valuation"
    ) assetBuckets.futures_margin += value;
    else assetBuckets.other_assets += value;
  }
  if (!sawAssetRow && lastExposure) {
    assetBuckets.cash_operating = Number(lastExposure.operating_cash ?? 0);
    assetBuckets.cash_parked = Number(lastExposure.parked_cash ?? 0);
    assetBuckets.restricted_collateral = Number(lastExposure.restricted_cash ?? 0);
    assetBuckets.securities_long = Number(lastExposure.securities ?? 0);
    assetBuckets.futures_margin = Number(lastExposure.futures_margin_deposit ?? 0);
  }
  const assetDefs: [string, string][] = [
    ["cash_operating", "Cash - operating"],
    ["cash_parked", "Cash - parked (swept)"],
    ["restricted_collateral", "Restricted short collateral"],
    ["securities_long", "Stocks & securities (long)"],
    ["futures_margin", "Futures margin deposit"],
  ];
  const assets: PnlAttributionAsset[] = assetDefs.map(([key, label]) => ({
    key,
    label,
    amount: assetBuckets[key],
  }));
  if (Math.abs(assetBuckets.other_assets) > 1e-9) {
    assets.push({ key: "other_assets", label: "FX valuation & other assets", amount: assetBuckets.other_assets });
  }
  const totalAssets = assets.reduce((s, a) => s + a.amount, 0);

  // Liabilities from the final trial balance (fallback: final exposure snapshot).
  const liabilityByAccount: Record<string, number> = {};
  for (const row of rows) {
    if (row.account_type !== "liability") continue;
    liabilityByAccount[row.account] = (liabilityByAccount[row.account] ?? 0) + (row.credit - row.debit);
  }
  const sumPrefix = (prefix: string) =>
    Object.entries(liabilityByAccount)
      .filter(([acct]) => acct === prefix || acct.startsWith(`${prefix}:`))
      .reduce((s, [, v]) => s + v, 0);
  const liabilities: PnlAttributionLine[] = [
    {
      key: "margin_loan",
      label: "Margin loan / financing payable",
      amount: sumPrefix("liability:margin_loan") || Number(lastExposure?.margin_loan ?? 0),
    },
    {
      key: "short_borrow_payable",
      label: "Short borrow payable",
      amount: sumPrefix("liability:short_borrow_payable") || Number(lastExposure?.short_borrow_payable ?? 0),
    },
    {
      key: "short_security",
      label: "Short securities obligation",
      amount: sumPrefix("liability:short_security") || Number(lastExposure?.short_securities ?? 0),
    },
  ];
  const matched = new Set(["liability:margin_loan", "liability:short_borrow_payable", "liability:short_security"]);
  const otherLiabilities = Object.entries(liabilityByAccount)
    .filter(([acct]) => !matched.has(acct) && ![...matched].some((p) => acct.startsWith(`${p}:`)))
    .reduce((s, [, v]) => s + v, 0);
  if (Math.abs(otherLiabilities) > 0.005) {
    liabilities.push({ key: "other_liabilities", label: "Other liabilities", amount: otherLiabilities });
  }
  const totalLiabilities = liabilities.reduce((s, l) => s + l.amount, 0);

  const identity = result.accounting_identity ?? {};
  const contributed = Number(identity.contributed_capital ?? result.summary.initial_capital ?? 0);
  const ending = Number(identity.net_assets ?? result.summary.final_nav ?? 0);
  const retained = Number(identity.retained_earnings ?? ending - contributed);
  const totalEquity = contributed + retained;
  const netAssets = totalAssets - totalLiabilities;
  return {
    base_currency: result.trial_balance?.base_currency,
    components,
    income_subtotal: incomeSubtotal,
    expenses_subtotal: expensesSubtotal,
    net_pnl: netPnl,
    retained_earnings: retained,
    reconciliation: {
      opening_capital: contributed,
      net_pnl: netPnl,
      ending_nav: ending,
      difference: contributed + netPnl - ending,
      ledger_identity_error: Number(identity.accounting_identity_error ?? 0),
    },
    assets,
    total_assets: totalAssets,
    liabilities,
    total_liabilities: totalLiabilities,
    net_assets: netAssets,
    equity: {
      contributed_capital: contributed,
      retained_earnings: retained,
      total_equity: totalEquity,
    },
    balance_sheet_check: totalAssets - totalLiabilities - totalEquity,
    avg_nav: avgNav,
  };
}

export function PnlAttributionReport({ result }: { result: AccountingResult }) {
  const pnl: PnlAttribution =
    result.pnl_attribution?.components?.length && Array.isArray(result.pnl_attribution.assets)
      ? result.pnl_attribution
      : fallbackAttribution(result);
  const ccy = pnl.base_currency || result.trial_balance?.base_currency || "";
  const income = pnl.components.filter((c) => c.kind === "income");
  const expenses = pnl.components.filter((c) => c.kind === "expense");
  const equity = pnl.equity;
  const check = pnl.balance_sheet_check;

  const renderRows = (rows: PnlAttributionComponent[]) =>
    rows.map((c) => (
      <tr key={c.key} style={{ borderTop: "1px solid var(--border)" }}>
        <td className="py-0.5">{c.label}</td>
        <td className="py-0.5 text-right" style={{ color: tone(c.amount) }}>{fmtNum(c.amount)}</td>
        <td className="py-0.5 text-right" style={{ color: "var(--text-muted)" }}>{fmtPct(c.pct_avg_nav)}</td>
      </tr>
    ));

  const renderLineRows = (rows: PnlAttributionLine[]) =>
    rows.map((item) => (
      <tr key={item.key} style={{ borderTop: "1px solid var(--border)" }}>
        <td className="py-0.5">{item.label}</td>
        <td className="py-0.5 text-right">{fmtNum(item.amount)}</td>
      </tr>
    ));

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.25fr)_minmax(320px,1fr)]">
      <div>
        <div className="mb-2 flex items-baseline justify-between gap-2">
          <span className="panel-label">P&amp;L components ({ccy || "base ccy"})</span>
          <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
            Signed contribution to net P&amp;L; expenses shown negative
          </span>
        </div>
        <table className="tabular w-full text-[11.5px]">
          <thead>
            <tr style={{ color: "var(--text-muted)" }}>
              <th className="pb-1 text-left font-normal">Component</th>
              <th className="pb-1 text-right font-normal">Amount</th>
              <th className="pb-1 text-right font-normal">% avg NAV</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td colSpan={3} className="pt-1 text-[10px] font-semibold uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
                Income, gains &amp; marking
              </td>
            </tr>
            {renderRows(income)}
            <tr style={{ borderTop: "1px solid var(--border-strong)" }}>
              <td className="py-1 font-semibold">Total income (net)</td>
              <td className="py-1 text-right font-semibold" style={{ color: tone(pnl.income_subtotal) }}>{fmtNum(pnl.income_subtotal)}</td>
              <td className="py-1 text-right" style={{ color: "var(--text-muted)" }}>{fmtPct(pnl.avg_nav ? pnl.income_subtotal / pnl.avg_nav : null)}</td>
            </tr>
            <tr>
              <td colSpan={3} className="pt-2 text-[10px] font-semibold uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
                Expenses, financing &amp; fees
              </td>
            </tr>
            {renderRows(expenses)}
            <tr style={{ borderTop: "1px solid var(--border-strong)" }}>
              <td className="py-1 font-semibold">Total expenses</td>
              <td className="py-1 text-right font-semibold" style={{ color: tone(pnl.expenses_subtotal) }}>{fmtNum(pnl.expenses_subtotal)}</td>
              <td className="py-1 text-right" style={{ color: "var(--text-muted)" }}>{fmtPct(pnl.avg_nav ? pnl.expenses_subtotal / pnl.avg_nav : null)}</td>
            </tr>
            <tr style={{ borderTop: "2px solid var(--border-strong)", background: "var(--panel-raised)" }}>
              <td className="py-1.5 font-semibold">Net P&amp;L / retained earnings (sum of components)</td>
              <td className="py-1.5 text-right font-semibold" style={{ color: tone(pnl.net_pnl) }}>{fmtNum(pnl.net_pnl)}</td>
              <td className="py-1.5 text-right font-semibold" style={{ color: "var(--text-secondary)" }}>{fmtPct(pnl.avg_nav ? pnl.net_pnl / pnl.avg_nav : null)}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div>
        <div className="mb-2 flex items-baseline justify-between gap-2">
          <span className="panel-label">Balance sheet &amp; NAV reconciliation ({ccy || "base ccy"})</span>
          <span className="text-[10.5px]" style={{ color: "var(--text-muted)" }}>
            NAV is net assets / equity
          </span>
        </div>
        <table className="tabular w-full text-[11.5px]">
          <tbody>
            <tr>
              <td colSpan={2} className="text-[10px] font-semibold uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
                Assets
              </td>
            </tr>
            {renderLineRows(pnl.assets)}
            <tr style={{ borderTop: "1px solid var(--border-strong)" }}>
              <td className="py-1 font-semibold">Total assets</td>
              <td className="py-1 text-right font-semibold">{fmtNum(pnl.total_assets)}</td>
            </tr>
            <tr>
              <td colSpan={2} className="pt-2 text-[10px] font-semibold uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
                Liabilities
              </td>
            </tr>
            {renderLineRows(pnl.liabilities)}
            <tr style={{ borderTop: "1px solid var(--border-strong)" }}>
              <td className="py-1 font-semibold">Total liabilities</td>
              <td className="py-1 text-right font-semibold">{fmtNum(pnl.total_liabilities)}</td>
            </tr>
            <tr style={{ borderTop: "2px solid var(--border-strong)", background: "var(--panel-raised)" }}>
              <td className="py-1.5 font-semibold">NAV / net assets (total assets − liabilities)</td>
              <td className="py-1.5 text-right font-semibold">{fmtNum(pnl.net_assets)}</td>
            </tr>
            <tr>
              <td colSpan={2} className="pt-2 text-[10px] font-semibold uppercase tracking-wide" style={{ color: "var(--text-muted)" }}>
                Equity reconciliation
              </td>
            </tr>
            <tr style={{ borderTop: "1px solid var(--border)" }}>
              <td className="py-0.5">Contributed capital</td>
              <td className="py-0.5 text-right">{fmtNum(equity.contributed_capital)}</td>
            </tr>
            <tr style={{ borderTop: "1px solid var(--border)" }}>
              <td className="py-0.5">Retained earnings / cumulative P&amp;L</td>
              <td className="py-0.5 text-right" style={{ color: tone(equity.retained_earnings) }}>{fmtNum(equity.retained_earnings)}</td>
            </tr>
            <tr style={{ borderTop: "1px solid var(--border-strong)" }}>
              <td className="py-1 font-semibold">Total equity / NAV</td>
              <td className="py-1 text-right font-semibold">{fmtNum(equity.total_equity)}</td>
            </tr>
            <tr style={{ borderTop: "1px solid var(--border)" }}>
              <td className="py-0.5" style={{ color: "var(--text-muted)" }}>Balance-sheet check (must equal 0)</td>
              <td
                className="py-0.5 text-right"
                style={{ color: Math.abs(check) > 0.01 ? "var(--status-warning, #c98500)" : "var(--status-good)" }}
              >
                {fmtNum(check)}
              </td>
            </tr>
          </tbody>
        </table>
        <div className="mt-2 text-[10.5px] leading-relaxed" style={{ color: "var(--text-muted)" }}>
          NAV is net assets / equity: total assets less liabilities. Liabilities are already deducted
          from assets and do not reduce contributed capital again. Assets include cash, long securities
          and futures margin; futures notional itself is off-balance-sheet.
        </div>
      </div>
    </div>
  );
}
