"""Small reusable table-row builders and snapshot widgets shared by report templates."""

from __future__ import annotations

from typing import Any


from app.accounting.pdf_report.components import (
    fit_text,
    rule,
    text,
)
from app.accounting.pdf_report.data import ReportData
from app.accounting.pdf_report.formatting import (
    fmt_int,
    fmt_money,
    fmt_num,
    fmt_pct,
    fmt_ratio,
    fmt_signed_pct,
    label_for_cost,
    label_for_rejection,
    safe_float,
)
from app.accounting.pdf_report.theme import (
    BLUE,
    LIGHT_RULE,
    INK,
    NEG,
    ORANGE,
    POS,
    SLATE,
    hx,
    PAGE_H,
)


def tone_cell(text_value: str, value: float | None) -> dict[str, Any]:
    v = safe_float(value)
    if v is None:
        return {"text": text_value, "color": SLATE}
    return {"text": text_value, "color": POS if v >= 0 else NEG}


def period_returns_rows(data: ReportData, *, with_benchmark: bool = True) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for r in data.period_returns:
        label = r["label"]
        s_val = r.get("strategy")
        p_cell = tone_cell(fmt_signed_pct(s_val, 1), s_val) if s_val is not None else "—"
        if with_benchmark and data.has_benchmark:
            b_val = r.get("benchmark")
            a_val = r.get("active")
            rows.append([
                label,
                p_cell,
                fmt_signed_pct(b_val, 1) if b_val is not None else "—",
                tone_cell(fmt_signed_pct(a_val, 1), a_val) if a_val is not None else "—",
            ])
        else:
            rows.append([label, p_cell])
    return rows


def detailed_stats_rows(data: ReportData, *, with_benchmark: bool = True) -> list[list[Any]]:
    s = data.summary
    bm = data.bm_metrics or {}

    def pair(key: str, pct: bool = False, digits: int = 1, ratio: bool = False, int_fmt: bool = False):
        sv = safe_float(s.get(key))
        bv = safe_float(bm.get(key))
        if pct:
            a = fmt_pct(sv, digits)
            b = fmt_pct(bv, digits) if with_benchmark and data.has_benchmark else None
        elif ratio:
            a = fmt_ratio(sv, 2)
            b = fmt_ratio(bv, 2) if with_benchmark and data.has_benchmark else None
        elif int_fmt:
            a = fmt_int(sv)
            b = fmt_int(bv) if with_benchmark and data.has_benchmark else None
        else:
            a = fmt_num(sv, 2)
            b = fmt_num(bv, 2) if with_benchmark and data.has_benchmark else None
        return a, b

    specs = [
        ("Total return (cumulative)", "total_return", True, 1, False, False),
        ("Annualized return", "annualized_return", True, 1, False, False),
        ("Annualized volatility", "annualized_vol", True, 1, False, False),
        ("Sharpe ratio", "sharpe", False, 2, True, False),
        ("Sortino ratio", "sortino", False, 2, True, False),
        ("Calmar ratio", "calmar", False, 2, True, False),
        ("Omega ratio", "omega", False, 2, True, False),
        ("Maximum drawdown", "max_drawdown", True, 1, False, False),
        ("Max drawdown duration (days)", "max_drawdown_duration_days", False, 0, False, True),
        ("Ulcer index", "ulcer_index", True, 2, False, False),
        ("Historical VaR 95% (daily)", "historical_var_95", True, 2, False, False),
        ("Historical CVaR 95% (daily)", "historical_cvar_95", True, 2, False, False),
        ("Positive day rate", "positive_day_rate", True, 1, False, False),
        ("Skewness (daily)", "skewness", False, 2, True, False),
        ("Excess kurtosis (daily)", "kurtosis", False, 2, True, False),
    ]
    rows: list[list[Any]] = []
    for label, key, pct, digits, ratio, int_fmt in specs:
        a, b = pair(key, pct=pct, digits=digits, ratio=ratio, int_fmt=int_fmt)
        row: list[Any] = [label, a]
        if with_benchmark and data.has_benchmark:
            row.append(b or "—")
        rows.append(row)
    return rows


def relative_pairs(data: ReportData) -> list[tuple[str, str]]:
    comp = data.comparison or {}
    return [
        ("Information ratio", fmt_ratio(comp.get("information_ratio"))),
        ("Tracking error (ann.)", fmt_pct(comp.get("tracking_error"), 1)),
        ("Active return (ann.)", fmt_signed_pct(comp.get("active_return_annualized"), 1)),
        ("Hit rate (active days)", fmt_pct(comp.get("hit_rate"), 1)),
        ("Beta", fmt_ratio(comp.get("beta"))),
        ("Jensen's alpha (ann.)", fmt_signed_pct(comp.get("jensens_alpha"), 1)),
        ("Appraisal ratio", fmt_ratio(comp.get("appraisal_ratio"))),
        ("Treynor ratio", fmt_ratio(comp.get("treynor_ratio"))),
        ("Up capture", fmt_ratio(comp.get("up_capture"))),
        ("Down capture", fmt_ratio(comp.get("down_capture"))),
        ("Correlation", fmt_ratio(comp.get("correlation"))),
        ("R-squared", fmt_ratio(comp.get("r_squared"))),
        ("M2 absolute", fmt_pct(comp.get("m2_absolute"), 1)),
        ("M2 alpha", fmt_pct(comp.get("m2_alpha"), 1)),
    ]


def relative_table_rows(data: ReportData) -> list[list[Any]]:
    pairs = relative_pairs(data)
    rows: list[list[Any]] = []
    half = (len(pairs) + 1) // 2
    for i in range(half):
        left = pairs[i]
        right = pairs[i + half] if i + half < len(pairs) else ("", "")
        rows.append([left[0], left[1], right[0], right[1]])
    return rows


def cash_table_rows(data: ReportData) -> list[list[Any]]:
    rows: list[list[Any]] = []
    if data.cash_latest is None or data.cash_latest.empty:
        return rows
    for r in data.cash_latest.to_dict("records"):
        op = safe_float(r.get("operating_cash")) or 0.0
        parked = safe_float(r.get("parked_cash")) or 0.0
        restricted = safe_float(r.get("restricted_cash")) or 0.0
        margin = safe_float(r.get("futures_margin_cash")) or 0.0
        free = op + parked
        total = op + parked + restricted
        ccy = str(r.get("currency") or data.base_currency)
        rows.append([
            ccy,
            fmt_money(op, ccy, compact=True),
            fmt_money(restricted, ccy, compact=True),
            fmt_money(parked, ccy, compact=True),
            fmt_money(margin, ccy, compact=True),
            fmt_money(free, ccy, compact=True),
            fmt_money(total, ccy, compact=True),
            fmt_money(r.get("total_base"), data.base_currency, compact=True),
        ])
    return rows


def subaccount_rows(data: ReportData, limit: int = 12) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for item in data.cash_subaccounts[:limit]:
        kind = "Short collateral" if item.get("kind") == "short_collateral" else "Futures margin"
        rows.append([
            kind,
            str(item.get("symbol") or "—"),
            str(item.get("currency") or "—"),
            fmt_money(item.get("balance_local"), str(item.get("currency") or data.base_currency), compact=True),
            fmt_money(item.get("balance_base"), data.base_currency, compact=True),
        ])
    return rows


def activity_rows(data: ReportData) -> list[list[Any]]:
    a = data.activity
    identity = data.accounting_identity_error
    return [
        ["Fills", fmt_int(a.get("fills"))],
        ["Rejected orders", fmt_int(a.get("rejected"))],
        ["Residual orders outstanding", fmt_int(a.get("residuals"))],
        ["Trading days in period", fmt_int(a.get("trading_days"))],
        ["Ledger trial balance balanced", "Yes" if a.get("trial_balanced") else "No"],
        ["Accounting identity error", fmt_num(identity, 4)],
    ]


def cost_rows(data: ReportData, *, limit: int | None = None) -> tuple[list[list[Any]], float]:
    costs = data.costs or {}
    avg_nav = safe_float(data.nav.mean()) if len(data.nav) else None
    rows: list[list[Any]] = []
    items = list(costs.items())
    if limit is not None:
        # show non-zero / material lines first, preserving order
        items = items[:limit]
    for key, value in items:
        v = safe_float(value)
        pct_avg = (v / avg_nav) if (v is not None and avg_nav and avg_nav > 0) else None
        rows.append([
            label_for_cost(str(key)),
            fmt_money(v, data.base_currency, compact=True),
            fmt_pct(pct_avg, 2) if pct_avg is not None else "—",
        ])
    return rows, avg_nav or 0.0


def _signed_amount_cell(value: Any, ccy: str) -> dict[str, Any]:
    v = safe_float(value) or 0.0
    if abs(v) < 0.5:
        v = 0.0
    color = POS if v > 0 else (NEG if v < 0 else SLATE)
    return {"text": fmt_money(v, ccy, compact=True), "color": color}


def _pnl_row(
    label: str,
    amount: Any,
    data: ReportData,
    *,
    bold: bool = False,
    kind: str | None = None,
    border_top: bool = False,
    label_color: str | None = None,
) -> Any:
    ccy = data.base_currency
    v = safe_float(amount)
    if v is not None and abs(v) < 0.5:
        v = 0.0
    avg_nav = safe_float(data.pnl_attribution.get("avg_nav")) if isinstance(data.pnl_attribution, dict) else None
    pct = (v / avg_nav) if (v is not None and avg_nav and avg_nav > 0) else None
    if pct is not None and abs(pct) < 0.00005:
        pct = 0.0
    row: dict[str, Any] = {"cells": [
        {"text": label, "color": label_color or INK, "bold": bold},
        _signed_amount_cell(v, ccy),
        fmt_pct(pct, 2) if pct is not None else "—",
    ]}
    if bold:
        row["bold"] = True
    if kind:
        row["kind"] = kind
    if border_top:
        row["border_top"] = True
    if label_color:
        row["color"] = label_color
    return row


def _nonzero_for_display(value: Any) -> bool:
    return abs(safe_float(value) or 0.0) >= 0.5


_COMPACT_PNL_LABELS = {
    "Net P&L / retained earnings (sum)": "Net P&L (sum)",
    "NAV / net assets (assets - liabilities)": "NAV / net assets",
    "Retained earnings / cumulative P&L": "Retained earnings",
    "Balance-sheet check (must equal 0)": "Balance-sheet check",
    "Futures variation margin (MTM)": "Futures MTM",
    "FX translation & conversion P&L": "FX P&L",
    "Margin loan / financing payable": "Margin loan / financing",
    "Short securities obligation": "Short securities",
}


def pnl_attribution_rows(
    data: ReportData,
    *,
    compact: bool = False,
    hide_zero: bool = False,
    include_liabilities: bool = True,
) -> list[Any]:
    """Complete P&L attribution and balance-sheet reconciliation mini-report rows.

    The flow is income/expense -> net P&L, then total assets -> total liabilities ->
    NAV / net assets, then equity (contributed capital + retained earnings) -> NAV plus an
    explicit balance-sheet check.  `hide_zero` is used for compact templates so one-page packs
    stay legible while all material lines remain visible.
    """
    pnl = data.pnl_attribution if isinstance(data.pnl_attribution, dict) else {}
    components = list(pnl.get("components") or [])
    recon = pnl.get("reconciliation") or {}
    rows: list[Any] = []
    if not components and not recon:
        return rows

    def _row(label: str, amount: Any, **kwargs: Any) -> Any:
        shown_label = _COMPACT_PNL_LABELS.get(label, label) if compact else label
        return _pnl_row(shown_label, amount, data, **kwargs)

    income = [c for c in components if c.get("kind") == "income"]
    expenses = [c for c in components if c.get("kind") == "expense"]
    if not compact:
        rows.append({"span": "INCOME"})
    for item in income:
        if hide_zero and not _nonzero_for_display(item.get("amount")):
            continue
        rows.append(_row(str(item.get("label") or item.get("key")), item.get("amount")))
    rows.append(_row(
        "Total income (net)", pnl.get("income_subtotal"),
        bold=True, kind="total", border_top=True,
    ))
    if not compact:
        rows.append({"span": "EXPENSES & FINANCING"})
    for item in expenses:
        if hide_zero and not _nonzero_for_display(item.get("amount")):
            continue
        rows.append(_row(str(item.get("label") or item.get("key")), item.get("amount")))
    rows.append(_row(
        "Total expenses", pnl.get("expenses_subtotal"),
        bold=True, kind="total", border_top=True,
    ))
    rows.append(_row(
        "Net P&L / retained earnings (sum)", pnl.get("net_pnl"),
        bold=True, kind="total", border_top=True,
    ))

    # Balance-sheet reconciliation: show gross assets and liabilities so NAV reads as net
    # assets/equity rather than gross assets being confused with liabilities.
    assets = list(pnl.get("assets") or [])
    liabilities = list(pnl.get("liabilities") or [])
    equity = pnl.get("equity") or {}
    if not compact:
        rows.append({"span": "BALANCE SHEET: ASSETS"})
    if compact:
        cash_ops = next((a.get("amount") for a in assets if a.get("key") == "cash_operating"), 0.0)
        cash_parked = next((a.get("amount") for a in assets if a.get("key") == "cash_parked"), 0.0)
        cash_total = safe_float(cash_ops) or 0.0
        cash_total += safe_float(cash_parked) or 0.0
        if _nonzero_for_display(cash_total):
            rows.append(_row("Cash & cash equivalents", cash_total))
    for item in assets:
        if compact and item.get("key") in {"cash_operating", "cash_parked"}:
            continue
        if hide_zero and not _nonzero_for_display(item.get("amount")):
            continue
        rows.append(_row(str(item.get("label") or item.get("key")), item.get("amount")))
    rows.append(_row(
        "Total assets", pnl.get("total_assets"),
        bold=True, kind="total", border_top=True,
    ))

    if include_liabilities:
        if not compact:
            rows.append({"span": "BALANCE SHEET: LIABILITIES"})
        for item in liabilities:
            if hide_zero and not _nonzero_for_display(item.get("amount")):
                continue
            rows.append(_row(str(item.get("label") or item.get("key")), item.get("amount")))
        rows.append(_row(
            "Total liabilities", pnl.get("total_liabilities"),
            bold=True, kind="total", border_top=True,
        ))

    if not compact:
        rows.append({"span": "NAV & EQUITY RECONCILIATION"})
    rows.append(_row(
        "NAV / net assets (assets - liabilities)",
        pnl.get("net_assets", recon.get("ending_nav")),
        bold=True, kind="total", border_top=True,
    ))
    rows.append(_row(
        "Contributed capital", equity.get("contributed_capital", recon.get("opening_capital")),
    ))
    rows.append(_row(
        "Retained earnings / cumulative P&L",
        equity.get("retained_earnings", pnl.get("retained_earnings", recon.get("net_pnl"))),
    ))
    rows.append(_row(
        "Total equity / NAV",
        equity.get("total_equity", recon.get("ending_nav")),
        bold=True, kind="total", border_top=True,
    ))
    rows.append(_row("Balance-sheet check (must equal 0)", pnl.get("balance_sheet_check")))
    return rows


def pnl_attribution_commentary(data: ReportData) -> str:
    pnl = data.pnl_attribution if isinstance(data.pnl_attribution, dict) else {}
    recon = pnl.get("reconciliation") or {}
    equity = pnl.get("equity") or {}
    ccy = data.base_currency
    if not pnl.get("components"):
        return "No P&L attribution was captured for this run."
    net = fmt_money(pnl.get("net_pnl"), ccy, compact=True)
    assets = fmt_money(pnl.get("total_assets"), ccy, compact=True)
    liab = fmt_money(pnl.get("total_liabilities"), ccy, compact=True)
    nav = fmt_money(pnl.get("net_assets", recon.get("ending_nav")), ccy, compact=True)
    contrib = fmt_money(equity.get("contributed_capital", recon.get("opening_capital")), ccy, compact=True)
    retained = fmt_money(
        equity.get("retained_earnings", pnl.get("retained_earnings", recon.get("net_pnl"))),
        ccy, compact=True,
    )
    total_equity = fmt_money(equity.get("total_equity", recon.get("ending_nav")), ccy, compact=True)
    check = safe_float(pnl.get("balance_sheet_check")) or 0.0
    return (
        f"Net P&L of {net} sums the attribution lines above. Assets of {assets} less liabilities of "
        f"{liab} equal NAV / net assets of {nav}; NAV is equity, so liabilities are already deducted "
        f"from assets and do not reduce contributed capital again. Equity reconciles: contributed "
        f"capital {contrib} + retained earnings {retained} = {total_equity} "
        f"(balance-sheet check {fmt_money(check, ccy, compact=True)})."
    )


def rejection_reason_rows(data: ReportData, limit: int | None = 6) -> list[list[Any]]:
    items = list((data.rejected_by_reason or {}).items())
    total = sum(count for _key, count in items) or int(safe_float(data.activity.get("rejected")) or 0)
    if limit is not None:
        items = items[:limit]
    rows: list[list[Any]] = []
    for key, count in items:
        rows.append([
            label_for_rejection(key),
            fmt_int(count),
            fmt_pct(count / total, 1) if total else "—",
        ])
    return rows


def rejected_order_rows(data: ReportData, limit: int = 5) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for item in data.rejected[:limit]:
        rows.append([
            str(item.get("date") or "—"),
            str(item.get("symbol") or "—"),
            str(item.get("side") or "—"),
            fmt_int(item.get("requested_quantity")),
            label_for_rejection(str(item.get("reason") or "unknown")),
        ])
    return rows


def holdings_rows(data: ReportData, limit: int = 15) -> list[list[Any]]:
    rows: list[list[Any]] = []
    if data.latest_holdings is None or data.latest_holdings.empty:
        return rows
    for r in data.latest_holdings.head(limit).to_dict("records"):
        qty = safe_float(r.get("quantity")) or 0.0
        qty_str = fmt_num(qty, 0 if abs(qty) >= 100 else 2)
        weight = safe_float(r.get("weight"))
        rows.append([
            str(r.get("symbol") or "—"),
            str(r.get("asset_class") or "").title() or "—",
            str(r.get("side") or "").title() or "—",
            qty_str,
            str(r.get("currency") or "—"),
            fmt_num(r.get("price_local"), 2),
            fmt_pct(weight, 2) if weight is not None else "—",
            fmt_money(r.get("market_value_base"), data.base_currency, compact=True),
        ])
    return rows


def allocation_table_rows(data: ReportData) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for r in data.allocation_rows:
        rows.append([
            str(r["label"]),
            fmt_money(r.get("value_base"), data.base_currency, compact=True),
            fmt_pct(r.get("weight"), 1),
        ])
    return rows


def exposure_stat_rows(data: ReportData) -> list[list[Any]]:
    st = data.exposure_stats
    rows = [
        ["Average gross exposure", fmt_pct(st.get("avg_gross"), 1)],
        ["Maximum gross exposure", fmt_pct(st.get("max_gross"), 1)],
        ["Average long exposure", fmt_pct(st.get("avg_long"), 1)],
        ["Maximum long exposure", fmt_pct(st.get("max_long"), 1)],
        ["Average short exposure", fmt_pct(st.get("avg_short"), 1)],
        ["Maximum short exposure", fmt_pct(st.get("max_short"), 1)],
        ["Average net exposure", fmt_pct(st.get("avg_net"), 1)],
        ["Average cash & equivalents", fmt_pct(st.get("avg_cash"), 1)],
        ["Minimum free cash", fmt_pct(st.get("min_free_cash"), 1)],
        ["Average futures notional", fmt_pct(st.get("avg_futures"), 1)],
        ["Maximum futures notional", fmt_pct(st.get("max_futures"), 1)],
        ["Maximum margin loan / debt", fmt_money(st.get("max_margin_loan"), data.base_currency, compact=True)],
        ["Maximum futures margin", fmt_money(st.get("max_futures_margin"), data.base_currency, compact=True)],
    ]
    return rows


def risk_distribution_rows(data: ReportData) -> list[list[Any]]:
    s = data.summary
    return [
        ["Annualized volatility", fmt_pct(s.get("annualized_vol"), 1)],
        ["Maximum drawdown", fmt_pct(s.get("max_drawdown"), 1)],
        ["Max drawdown duration (days)", fmt_int(s.get("max_drawdown_duration_days"))],
        ["Ulcer index", fmt_pct(s.get("ulcer_index"), 2)],
        ["Historical VaR 95% (daily)", fmt_pct(s.get("historical_var_95"), 2)],
        ["Historical CVaR 95% (daily)", fmt_pct(s.get("historical_cvar_95"), 2)],
        ["Skewness (daily)", fmt_ratio(s.get("skewness"))],
        ["Excess kurtosis (daily)", fmt_ratio(s.get("kurtosis"))],
        ["Positive day rate", fmt_pct(s.get("positive_day_rate"), 1)],
        ["Best day / worst day", f"{fmt_signed_pct(s.get('best_day'), 2)} / {fmt_signed_pct(s.get('worst_day'), 2)}"],
    ]


def key_fact_rows(data: ReportData) -> list[tuple[str, str]]:
    exp = data.latest_exposure or {}
    positions = data.concentration.get("positions", data.holdings_count)
    longs = data.concentration.get("long_positions", 0)
    shorts = data.concentration.get("short_positions", 0)
    pct_cash = None
    nav = safe_float(exp.get("nav")) or data.final_nav
    if nav and safe_float(exp.get("cash")) is not None:
        pct_cash = safe_float(exp.get("cash")) / nav
    return [
        ("Initial capital", fmt_money(data.initial_capital, data.base_currency, compact=True)),
        ("Final NAV", fmt_money(data.final_nav, data.base_currency, compact=True)),
        ("Benchmark", data.benchmark_short if data.has_benchmark else "None"),
        ("Period", f"{data.period_start} to {data.period_end}"),
        ("Rebalance", data.rebalance_frequency),
        ("Positions (L / S)", f"{positions} ({longs} / {shorts})"),
        ("Cash & equivalents", fmt_pct(pct_cash, 1) if pct_cash is not None else "—"),
        ("Sharpe ratio", fmt_ratio(data.metric("sharpe"))),
        ("Max drawdown", fmt_pct(data.metric("max_drawdown"), 1)),
        ("Annualized volatility", fmt_pct(data.metric("annualized_vol"), 1)),
        ("Status", "Simulated / hypothetical"),
    ]


def snapshot_exposure_values(data: ReportData) -> list[tuple[str, float]]:
    exp = data.latest_exposure or {}
    nav = safe_float(exp.get("nav")) or data.final_nav
    if not nav:
        return []
    vals = []
    for label, key, sign in [
        ("Long equity / securities", "securities", 1.0),
        ("Short equity / securities", "short_securities", -1.0),
        ("Futures notional", "futures_notional", 1.0),
        ("Cash & equivalents", "cash", 1.0),
    ]:
        v = safe_float(exp.get(key)) or 0.0
        if abs(v) > 1e-9 or label == "Cash & equivalents":
            vals.append((label, sign * v / nav * 100.0))
    return vals


def draw_snapshot_bars(
    c,
    x: float,
    y_top: float,
    width: float,
    rows: list[tuple[str, float]],
    *,
    label_w: float = 86.0,
    row_h: float = 16.0,
) -> float:
    """Compact signed horizontal bars for a one-page snapshot (zero at 35% of bar area)."""
    if not rows:
        text(c, x, y_top + 10, "No exposure data captured.", "Helvetica", 6.7, SLATE)
        return y_top + 20
    max_abs = max(abs(v) for _, v in rows) or 1.0
    bar_x = x + label_w
    bar_w = max(20.0, width - label_w - 38.0)
    zero = bar_x + bar_w * 0.35
    y = y_top
    for label, value in rows:
        lab, ls = fit_text(c, label, "Helvetica", 6.4, 5.2, label_w - 5)
        text(c, x, y + 8, lab, "Helvetica", ls, INK)
        c.setFillColor(hx("#EDF2F6"))
        c.rect(bar_x, PAGE_H - y - 7.5, bar_w, 4.6, stroke=0, fill=1)
        length = bar_w * 0.62 * (value / max_abs)
        if value >= 0:
            c.setFillColor(hx(BLUE))
            c.rect(zero, PAGE_H - y - 7.5, max(1.2, length), 4.6, stroke=0, fill=1)
        else:
            c.setFillColor(hx(ORANGE))
            c.rect(zero + length, PAGE_H - y - 7.5, max(1.2, -length), 4.6, stroke=0, fill=1)
        text(c, x + width, y + 8, fmt_pct(value / 100.0, 0, signed=True), "Helvetica-Bold", 6.2, INK, align="right")
        y += row_h
    rule(c, x, y + 2, x + width, LIGHT_RULE, 0.35)
    return y + 6


def settings_assumption_pairs(data: ReportData) -> list[tuple[str, str]]:
    s = data.settings or {}
    return [
        ("Base currency", data.base_currency),
        ("Initial capital", fmt_money(data.initial_capital, data.base_currency, compact=True)),
        ("Rebalance frequency", data.rebalance_frequency),
        ("Min cash floor", fmt_pct(s.get("min_cash_pct"), 1) if s.get("min_cash_pct") is not None else "—"),
        ("Max gross leverage", fmt_ratio(s.get("max_gross_leverage"), 2)),
        ("Allow margin / revolver", f"{'Yes' if s.get('allow_margin') else 'No'} / {'Yes' if s.get('allow_revolver') else 'No'}"),
        ("Short collateral ratio", fmt_pct(s.get("short_collateral_ratio"), 1) if s.get("short_collateral_ratio") is not None else "—"),
        ("Cash sweep enabled", "Yes" if s.get("cash_sweep_enabled") else "No"),
        ("Futures contract offset", fmt_int(s.get("futures_contract_offset"))),
        ("Futures roll days before expiry", fmt_int(s.get("futures_roll_days_before_expiry"))),
        ("Commission / share", fmt_num(s.get("commission_per_share"), 4)),
        ("Min commission", fmt_num(s.get("min_commission"), 2)),
        ("Futures commission / contract", fmt_num(s.get("futures_commission_per_contract"), 2)),
        ("Auction spread / slippage / impact (bps)",
         f"{fmt_num(s.get('auction_spread_bps'), 1)} / {fmt_num(s.get('slippage_bps'), 1)} / {fmt_num(s.get('impact_bps'), 1)}"),
        ("Max participation rate", fmt_pct(s.get("max_participation_rate"), 1)),
        ("Minimum price / ADV ($)",
         f"{fmt_num(s.get('min_price'), 2)} / {fmt_money(s.get('min_adv_dollars'), data.base_currency, compact=True)}"),
        ("Short borrow bps", fmt_num(s.get("short_borrow_bps"), 1)),
        ("MER (annual)", fmt_pct(s.get("mer_annual"), 2)),
    ]
