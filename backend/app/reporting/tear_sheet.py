"""Real, archivable tear-sheet export -- a PDF fact sheet and a multi-sheet Excel workbook,
replacing the old `window.print()` "export" button. Modeled on the artifacts JMTL's own
`Master_Backtest.py` (github.com/Val198765/JMTL-Index-Series) produces, stripped of JMTL's
education-specific branding/disclaimers (this is a research terminal, not a public index sheet).

PDF renderer uses `reportlab` (pure Python, no native deps) rather than WeasyPrint -- WeasyPrint
pip-installs cleanly but fails at import time on a plain Windows box (needs the GTK3/Pango/Cairo
runtime, which isn't present here; confirmed by trying it). `TearSheetData` below is renderer-
agnostic on purpose, so swapping the PDF backend later wouldn't touch the data-assembly layer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from io import BytesIO

import matplotlib

matplotlib.use("Agg")  # headless: no display, safe to import inside a request handler
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.analytics.costs import CostModel
from app.analytics.tear_sheet_extras import (
    daily_contribution,
    monthly_returns_table,
    top_holdings,
    trailing_horizon_returns,
)
from app.core.config import settings


def build_run_params(
    cost_model: CostModel, min_cash_pct: float = 0.0, max_gross_leverage: float | None = None
) -> dict:
    """The settings that actually produced a run, for the "Fund Parameters" PDF section / Excel
    Run_Parameters sheet -- called by each of the three report endpoints' `_build_tear_sheet_data`
    with whatever `CostModel` (request override or `default_cost_model(settings)`) and
    leverage/cash-floor request fields that specific run actually used."""
    return {
        "aum": cost_model.aum,
        "commission_bps": cost_model.commission_bps,
        "slippage_bps": cost_model.slippage_bps,
        "mer_annual": cost_model.mer_annual,
        "financing_base_rate": cost_model.financing_base_rate,
        "financing_spread": cost_model.financing_spread,
        "margin_mode": cost_model.margin_mode,
        "allow_revolver": cost_model.allow_revolver,
        "short_borrow_bps": cost_model.short_borrow_bps,
        "max_gross_leverage": max_gross_leverage,
        "min_cash_pct": min_cash_pct,
    }

NAVY_HEX = "#0A192F"
NAVY = colors.HexColor(NAVY_HEX)
LIGHT_GRID = colors.HexColor("#CBD5E0")
GREEN_BG = colors.HexColor("#DEF7EC")
RED_BG = colors.HexColor("#FDE8E8")
HEADER_GRAY_HEX = "#EDF2F7"
HEADER_GRAY = colors.HexColor(HEADER_GRAY_HEX)
ZEBRA_GRAY_HEX = "#F8FAFC"
ZEBRA_GRAY = colors.HexColor(ZEBRA_GRAY_HEX)
BENCHMARK_LINE_HEX = "#7A8B99"

BRAND_NAME = settings.app_name

# Full compliance disclosures -- shown prominently on the executive-summary page (short form)
# and in full on a dedicated final PDF page / first Excel sheet. One source of truth reused by
# both renderers and both placements, so the language never drifts between them. Keeps the
# margin/tax caveats consistent with the actual modeling limitations documented in
# analytics/costs.py's module docstring and analytics/taxes.py's module docstring -- restated
# here rather than re-derived, so a change to either model's real behavior doesn't silently
# leave this report text describing something the engine no longer does.
DISCLOSURES_TEXT: list[str] = [
    f"{BRAND_NAME} is a research and backtesting tool. Nothing in this document is investment, "
    "trading, or tax advice, and nothing here is a recommendation to buy, sell, or hold any "
    "security. This is a research project, not a registered investment adviser, broker-dealer, "
    "or portfolio manager in any jurisdiction (including under the US Investment Advisers Act "
    "of 1940 or Canadian securities/CIRO registration categories), and no advisory, brokerage, "
    "or fiduciary relationship is created by generating or reading this report.",
    "Hypothetical/backtested performance disclosure: results shown are simulated, not the "
    "record of any actual account or actual trading. Hypothetical performance has inherent "
    "limitations -- it is compiled with the benefit of hindsight, may not reflect the impact "
    "material economic/market factors would have had on real-time decisions, and does not "
    "guarantee similar future results. Actual results achieved by any real portfolio managed "
    "under a similar strategy could differ materially from what is shown here.",
    "Margin/Reg T disclosure: when shown, Reg T initial-margin and FINRA Rule 4210 "
    "maintenance-margin figures apply simplified, static regulatory percentages -- they are "
    "not real portfolio margining (the SEC/FINRA-approved standard is a scenario-based stress "
    "test, not a static per-leg formula) and not a margin-call/liquidation engine in the sense "
    "a real broker enforces one: forced-liquidation figures here are an end-of-day/daily-bar "
    "diagnostic, while a real broker (e.g. IBKR) margins in real time and can auto-liquidate "
    "intraday. Real broker house requirements are typically stricter than either the "
    "institutional or Reg T figures shown. Canadian CIRO margin rules are not modeled at all -- "
    "a Reg T-compliant book shown here is not represented as CIRO-compliant.",
    "Tax disclosure: all tax figures are estimates only, using simplified assumptions -- flat "
    "federal statutory rates (no state/local tax, AMT, or Net Investment Income Tax unless "
    "separately configured), FIFO-only tax-lot matching (no LIFO or specific-lot identification), "
    "no prior-year loss carryforward, gains/losses netted per calendar year with no carry across "
    "years, all dividends taxed at a flat rate (the ordinary-income rate by default -- qualified-"
    "dividend treatment, which would lower the tax, is not distinguished), and wash-sale losses "
    "prorated to replacement shares but then treated as permanently lost (no basis carry onto the "
    "replacement lot, no deferral). These estimates are not prepared by a CPA or tax attorney and "
    "are not a substitute for advice from a qualified tax professional before making any real "
    "decision.",
    f"{BRAND_NAME} — CONFIDENTIAL. For internal research use only. Not for redistribution.",
]

MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Row-level number formats for the ExPost_Analytics sheet: the Gross/Net columns mix ratios
# (0.00), return fractions (0.00%), and a day count (0) -- a single column-wide format can't
# express all three, which is why max_drawdown previously rendered "-0.19" instead of "-19.00%".
EXPOST_NUMBER_FORMATS: dict[str, str] = {
    "information_ratio": "0.00", "tracking_error": "0.00", "hit_rate": "0.00",
    "max_drawdown": "0.00%", "max_drawdown_duration_days": "0", "ulcer_index": "0.00",
    "sharpe": "0.00", "benchmark_sharpe": "0.00", "sortino": "0.00", "calmar": "0.00",
    "omega": "0.00", "skewness": "0.00", "kurtosis": "0.00",
    "historical_var_95": "0.00%", "historical_cvar_95": "0.00%",
    "jensens_alpha": "0.00%", "beta": "0.00", "up_capture": "0.00", "down_capture": "0.00",
    "appraisal_ratio": "0.00", "correlation": "0.00", "r_squared": "0.00%",
    "treynor_ratio": "0.00", "m2_absolute": "0.00%", "m2_alpha": "0.00%",
    "active_return_annualized": "0.00%",
}


@dataclass
class TearSheetData:
    name: str
    benchmark_label: str
    start: date
    end: date
    gross_returns: pd.Series
    net_returns: pd.Series
    benchmark_returns: pd.Series
    gross_metrics: dict
    net_metrics: dict
    cost_totals: dict | None
    weights_history: pd.DataFrame
    bars_by_symbol: dict[str, pd.DataFrame]
    sector_attribution: dict[str, dict] = field(default_factory=dict)
    liquidity: list[dict] = field(default_factory=list)
    factor_correlations: list[dict] = field(default_factory=list)
    # Populated only when the run used margin_mode="reg_t" -- see engine/margin_ledger.py.
    # `margin_ledger`: date-indexed DataFrame (long_mv, short_mv, short_collateral,
    # margin_debit_balance, revolver_balance, free_cash, interest_accrued, nav).
    # `margin_events`: day-by-day margin_call/forced_liquidation/revolver_draw/revolver_paydown log.
    margin_ledger: pd.DataFrame | None = None
    margin_events: list[dict] = field(default_factory=list)
    # The CostModel/leverage settings that actually produced this run -- AUM, commission,
    # slippage, MER, financing rate/spread, margin_mode, allow_revolver, short_borrow_bps,
    # max_gross_leverage, min_cash_pct. Surfaced in the "Fund Parameters" PDF section / enriched
    # Excel Run_Parameters sheet so a reader of the report knows what produced it.
    run_params: dict | None = None
    # Populated only when the run used a TaxModel with enabled=True (requires whole_shares=True)
    # -- see analytics/taxes.py and engine/tax_lots.py.
    tax_summary: dict | None = None
    realized_gains: list[dict] = field(default_factory=list)
    # Per-trade blotter -- only populated in whole_shares=True mode (engine/backtest.py::Fill;
    # the default continuous-weight engine never materializes discrete trades to log). Each
    # entry: date, symbol, side, reason (position-effect classification), quantity, price,
    # trade_value, commission, slippage.
    fills: list[dict] = field(default_factory=list)


def report_filename(name: str, extension: str) -> str:
    """Brand-prefixed, dated filename for a downloaded report -- e.g.
    `Heimdall_TearSheet_Portfolio_Blend_2026-08-02.pdf` -- instead of the generic
    `tear_sheet.pdf`/`tear_sheet.xlsx` every report used to share regardless of what produced
    it."""
    # ASCII-only (not just c.isalnum(), which is True for non-Latin-1 Unicode letters too) --
    # the result becomes a Content-Disposition header value, which Starlette encodes as
    # Latin-1 and raises on anything outside that range.
    safe_name = "".join(c if c.isascii() and c.isalnum() else "_" for c in name).strip("_") or "Report"
    return f"{BRAND_NAME}_TearSheet_{safe_name}_{date.today()}.{extension}"


def _pct(v) -> str:
    return "-" if v is None or v != v else f"{v * 100:.2f}%"


def _num(v, digits: int = 2) -> str:
    return "-" if v is None or v != v else f"{v:.{digits}f}"


def _liquidation_blotter_rows(margin_events: list[dict]) -> list[dict]:
    """Forced-liquidation events, reshaped into the same row shape `Fill`/`fills_to_dicts`
    produces, so the Excel Trade_Blotter sheet shows one interleaved chronological timeline of
    "everything that moved the book" instead of real trades and liquidations living in two
    separate, hard-to-cross-reference sheets.

    Deliberately a *portfolio-level* row, not a per-symbol one: `engine/margin_ledger.py`'s
    forced liquidation is a return-series haircut applied on top of `engine/backtest.py`'s
    aggregate long/short exposure, not an executed trade against real per-symbol share counts
    (see that module's docstring -- "an end-of-day/daily-bar diagnostic"). It genuinely does not
    know which symbols were trimmed, only the aggregate dollar amount and fraction -- so
    `symbol` here says so explicitly rather than implying a precision this data doesn't have.
    `quantity`/`price` are `None` for the same reason (no per-share fact exists to report)."""
    rows = []
    for e in margin_events:
        if e.get("type") != "forced_liquidation":
            continue
        event_date = e["date"]
        rows.append({
            "date": str(event_date.date()) if hasattr(event_date, "date") else str(event_date),
            "symbol": "PORTFOLIO (aggregate, not per-symbol)",
            "side": "Trim",
            "reason": f"Forced Liquidation (Reg T maintenance breach, -{e.get('reduced_fraction', 0.0) * 100:.2f}% exposure)",
            "quantity": None,
            "price": None,
            "trade_value": e.get("liquidated_dollars", 0.0),
            "commission": None,
            "slippage": None,
        })
    return rows


def _equity_curve_png(data: TearSheetData, net_equity: pd.Series) -> bytes:
    bench_equity = (1 + data.benchmark_returns.fillna(0)).cumprod()
    # figsize matches the rendered 3.65x1.45in size (aspect 2.517) so reportlab's Image
    # width/height scaling doesn't distort the chart.
    fig, ax = plt.subplots(figsize=(3.95, 1.41))  # aspect 2.80 ~ rendered 3.65x1.30in
    ax.plot(net_equity.index, net_equity.values, color=NAVY_HEX, linewidth=1.2, label=data.name)
    ax.plot(bench_equity.index, bench_equity.values, color=BENCHMARK_LINE_HEX, linewidth=0.9, linestyle="--", label=data.benchmark_label)
    ax.grid(True, linestyle="--", alpha=0.3, color="#CBD5E0")
    ax.tick_params(labelsize=6)
    ax.legend(loc="upper left", fontsize=5.5, frameon=False)
    fig.tight_layout()
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    return buf.getvalue()


def _drawdown_png(net_equity: pd.Series) -> bytes:
    running_max = net_equity.cummax()
    drawdown = net_equity / running_max - 1.0
    fig, ax = plt.subplots(figsize=(3.95, 1.41))  # aspect 2.80 ~ rendered 3.65x1.30in
    ax.fill_between(drawdown.index, drawdown.values * 100, 0, color=NAVY_HEX, alpha=0.35, linewidth=0)
    ax.plot(drawdown.index, drawdown.values * 100, color=NAVY_HEX, linewidth=0.7)
    ax.grid(True, linestyle="--", alpha=0.3, color="#CBD5E0")
    ax.tick_params(labelsize=6)
    ax.set_ylabel("Drawdown %", fontsize=6)
    fig.tight_layout()
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    return buf.getvalue()


def _draw_footer(canvas, doc) -> None:
    """Repeats on every page (`onFirstPage`/`onLaterPages`) -- brand + confidentiality legend on
    the left, page number on the right, in the bottom margin."""
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(colors.HexColor("#64748B"))
    canvas.drawString(0.5 * inch, 0.25 * inch, f"{BRAND_NAME} — CONFIDENTIAL")
    canvas.drawRightString(letter[0] - 0.5 * inch, 0.25 * inch, f"Page {canvas.getPageNumber()}")
    canvas.restoreState()


def _reg_t_verdict(cost_totals: dict | None) -> str:
    """Honest Reg T compliance label for the tear sheet, used identically by both renderers.

    'Yes' only when the run had **no initial-margin violations** AND **no unfunded maintenance
    breach** (a breach absorbed by a modeled revolver is account-level compliant per
    `analytics/costs.py`; an unfunded breach is exactly what forces a liquidation). This fixes
    the old verdict, which checked only maintenance call days -- a 3x-long book that tripped
    Reg T initial margin every day (3.0 x 0.50 > 1.0) but never breached maintenance was being
    labeled 'Compliant: Yes'."""
    if cost_totals is None or cost_totals.get("reg_t_maintenance_call_days") is None:
        return "N/A (institutional mode)"
    if (
        cost_totals.get("reg_t_initial_violation_days", 0) == 0
        and cost_totals.get("forced_liquidation_days", 0) == 0
    ):
        return "Yes"
    return "No"


def _table(
    rows: list[list],
    colWidths: list,
    font: float = 6.0,
    pad: float = 0.0,
    aligns: str = "right",
) -> Table:
    """Compact reportlab table -- navy-on-gray header, zebra rows, hairline grid -- tuned for
    the dense one-page layout: `font` pt size, `pad` pt cell padding (reportlab enforces a
    12pt minimum row height, so every pt of padding costs real vertical space), and
    right-aligned data cells (or centered when `aligns="center"`)."""
    cmds: list = [
        ("BACKGROUND", (0, 0), (-1, 0), HEADER_GRAY),
        ("FONTSIZE", (0, 0), (-1, -1), font),
        ("GRID", (0, 0), (-1, -1), 0.4, LIGHT_GRID),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA_GRAY]),
        ("TOPPADDING", (0, 0), (-1, -1), pad),
        ("BOTTOMPADDING", (0, 0), (-1, -1), pad),
    ]
    if aligns == "center":
        cmds.append(("ALIGN", (0, 0), (-1, -1), "CENTER"))
    else:
        cmds.append(("ALIGN", (1, 0), (-1, -1), "RIGHT"))
    table = Table(rows, colWidths=colWidths)
    table.setStyle(TableStyle(cmds))
    return table


def render_pdf(data: TearSheetData) -> bytes:
    """Dense one-page PDF fact sheet (JMTL-fact-sheet style, no sponsor branding).

    Layout is a stack of full-width bands so everything fits one letter page:

      A. Kicker + title + subtitle line
      B. Three-column stat band: Headline | Ex-Post (Net/Gross) | Fund Parameters
      C. Equity curve + drawdown charts side by side
      D. Monthly returns heatmap | Top 10 holdings
      E. Trailing performance horizons
      F. Cost strip (annualized expense ratios, one row)
      G. Margin & Financing (Reg T) | Tax Summary -- only when the run produced them
      H. Disclaimer line pointing at the companion Excel workbook

    The full compliance `DISCLOSURES_TEXT` lives in the Excel workbook (first tab); the PDF
    carries the confidentiality footer (`_draw_footer`) plus the pointer line below.
    """
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=letter, topMargin=0.35 * inch, bottomMargin=0.35 * inch,
        leftMargin=0.5 * inch, rightMargin=0.5 * inch,
    )
    styles = getSampleStyleSheet()
    kicker_style = ParagraphStyle(
        "TSKicker", parent=styles["Normal"], textColor=NAVY, fontSize=6,
        fontName="Helvetica-Bold", spaceAfter=1,
    )
    title_style = ParagraphStyle("TSTitle", parent=styles["Title"], textColor=NAVY, fontSize=13, leading=16)
    subtitle_style = ParagraphStyle(
        "TSSubtitle", parent=styles["Normal"], fontSize=6.5, leading=8,
        textColor=colors.HexColor("#475569"),
    )
    subhead_style = ParagraphStyle(
        "TSSubhead", parent=styles["Normal"], textColor=NAVY, fontSize=6,
        fontName="Helvetica-Bold", leading=8, spaceBefore=1, spaceAfter=1,
    )
    disclaimer_style = ParagraphStyle(
        "TSDisclaimer", parent=styles["Normal"], textColor=colors.HexColor("#64748B"),
        fontSize=5.5, leading=7,
    )

    def _subhead(text: str) -> Paragraph:
        return Paragraph(text, subhead_style)

    # Computed once, reused by the charts and the trailing-horizons table.
    net_equity = (1 + data.net_returns.fillna(0)).cumprod()

    n_days = len(data.net_returns)
    if n_days:
        years = max(n_days / 252, 1 / 252)
        net_ann = _pct(float(net_equity.iloc[-1]) ** (1 / years) - 1.0)
    else:
        net_ann = "-"
    reg_t_active = data.cost_totals is not None and data.cost_totals.get("reg_t_maintenance_call_days") is not None
    reg_t_compliant = _reg_t_verdict(data.cost_totals)

    # --- Band A: header ----------------------------------------------------------------
    elements: list = [
        Paragraph(BRAND_NAME.upper(), kicker_style),
        Paragraph(f"{data.name} — Tear Sheet", title_style),
        Paragraph(
            f"Benchmark: {data.benchmark_label} &nbsp;|&nbsp; Window: {data.start} to {data.end} "
            f"&nbsp;|&nbsp; Generated {date.today()}",
            subtitle_style,
        ),
        Spacer(1, 3),
    ]

    # --- Band B: three-column stat band ------------------------------------------------
    headline_rows = [
        ["Net Sharpe", _num(data.net_metrics.get("sharpe"))],
        ["Net Return (ann.)", net_ann],
        ["Max Drawdown (net)", _pct(data.net_metrics.get("max_drawdown"))],
        ["Margin Mode", str((data.run_params or {}).get("margin_mode", "-")).replace("_", " ").title()],
        ["Reg T / FINRA 4210 Compliant", reg_t_compliant],
        [
            "After-Tax Return (est.)",
            _pct(data.tax_summary.get("after_tax_return")) if data.tax_summary else "N/A (no tax model)",
        ],
    ]
    headline_table = _table([["Metric", "Value"]] + headline_rows, [1.75 * inch, 0.70 * inch])

    metric_rows = [
        ("Sharpe", data.net_metrics.get("sharpe"), data.gross_metrics.get("sharpe")),
        ("Sortino", data.net_metrics.get("sortino"), data.gross_metrics.get("sortino")),
        ("Calmar", data.net_metrics.get("calmar"), data.gross_metrics.get("calmar")),
        ("Treynor Ratio", data.net_metrics.get("treynor_ratio"), data.gross_metrics.get("treynor_ratio")),
        ("Information Ratio", data.net_metrics.get("information_ratio"), data.gross_metrics.get("information_ratio")),
        ("Max Drawdown", _pct(data.net_metrics.get("max_drawdown")), _pct(data.gross_metrics.get("max_drawdown"))),
        ("Max DD Duration (days)", _num(data.net_metrics.get("max_drawdown_duration_days"), 0), _num(data.gross_metrics.get("max_drawdown_duration_days"), 0)),
        ("Beta", data.net_metrics.get("beta"), data.gross_metrics.get("beta")),
        ("Jensen's Alpha (ann.)", _pct(data.net_metrics.get("jensens_alpha")), _pct(data.gross_metrics.get("jensens_alpha"))),
        ("M² Alpha", _pct(data.net_metrics.get("m2_alpha")), _pct(data.gross_metrics.get("m2_alpha"))),
    ]
    stats_rows = [["Metric", "Net", "Gross"]] + [
        [label, val if isinstance(val, str) else _num(val), gval if isinstance(gval, str) else _num(gval)]
        for label, val, gval in metric_rows
    ]
    stats_table = _table(stats_rows, [1.15 * inch, 0.725 * inch, 0.725 * inch])

    rp = data.run_params or {}
    param_rows = [
        ["AUM", f"${rp.get('aum', 0):,.0f}" if rp else "-"],
        ["Commission / Slippage (bps)", f"{rp.get('commission_bps', 0):.1f} / {rp.get('slippage_bps', 0):.1f}" if rp else "-"],
        ["MER (annual)", _pct(rp.get("mer_annual")) if rp else "-"],
        ["Financing rate (base + spread)", f"{_pct(rp.get('financing_base_rate'))} + {_pct(rp.get('financing_spread'))}" if rp else "-"],
        ["Short borrow fee (bps/yr)", _num(rp.get("short_borrow_bps"), 1) if rp else "-"],
        ["Margin mode", str(rp.get("margin_mode", "-")).replace("_", " ").title() if rp else "-"],
        ["Allow revolver (Reg T)", ("Yes" if rp.get("allow_revolver") else "No") if rp else "-"],
        ["Max gross leverage", _num(rp.get("max_gross_leverage"), 2) if rp.get("max_gross_leverage") is not None else "-"],
        ["Min cash floor", _pct(rp.get("min_cash_pct")) if rp else "-"],
    ]
    params_table = _table([["Fund Parameter", "Value"]] + param_rows, [1.55 * inch, 0.90 * inch])

    # Every inner colWidths sum must equal its outer cell width exactly, or reportlab silently
    # overflows the row (the bug that previously capped the holdings table at 1.95in).
    stat_band = Table(
        [[
            [_subhead("Headline"), headline_table],
            [_subhead("Ex-Post (Net / Gross)"), stats_table],
            [_subhead("Fund Parameters"), params_table],
        ]],
        colWidths=[2.45 * inch, 2.60 * inch, 2.45 * inch],
    )
    stat_band.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    elements += [KeepTogether([stat_band]), Spacer(1, 3)]

    # --- Band C: charts side by side ---------------------------------------------------
    exec_chart_png = _equity_curve_png(data, net_equity)
    drawdown_png_bytes = _drawdown_png(net_equity)
    chart_band = Table(
        [[
            Image(BytesIO(exec_chart_png), width=3.65 * inch, height=1.30 * inch),
            "",
            Image(BytesIO(drawdown_png_bytes), width=3.65 * inch, height=1.30 * inch),
        ]],
        colWidths=[3.65 * inch, 0.20 * inch, 3.65 * inch],
    )
    chart_band.setStyle(TableStyle([("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    elements += [KeepTogether([chart_band]), Spacer(1, 3)]

    # --- Band D: monthly heatmap | top holdings ----------------------------------------
    heatmap_table = None
    monthly = monthly_returns_table(data.net_returns)
    if monthly:
        # Last 12 years on the one-pager; the full history is in the Excel Monthly_Returns tab.
        years = sorted(monthly.keys())[-12:]
        heatmap_rows = [["Year", *MONTH_NAMES]]
        style_commands = [
            ("BACKGROUND", (0, 0), (-1, 0), HEADER_GRAY),
            ("FONTSIZE", (0, 0), (-1, -1), 5.5),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("GRID", (0, 0), (-1, -1), 0.4, LIGHT_GRID),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ]
        for row_i, year in enumerate(years, start=1):
            row = [year]
            for month_i in range(1, 13):
                value = monthly[year].get(str(month_i))
                row.append(_pct(value) if value is not None else "-")
                if value is not None:
                    bg = GREEN_BG if value > 0 else RED_BG
                    style_commands.append(("BACKGROUND", (month_i, row_i), (month_i, row_i), bg))
            heatmap_rows.append(row)
        heatmap_table = Table(heatmap_rows, colWidths=[0.40 * inch] + [0.33 * inch] * 12)
        heatmap_table.setStyle(TableStyle(style_commands))

    holdings_table = None
    holdings = top_holdings(data.weights_history, n=10)
    if holdings:
        holdings_rows = [["Symbol", "Weight"]] + [[h["symbol"], _pct(h["weight"])] for h in holdings]
        holdings_table = _table(holdings_rows, [1.65 * inch, 1.05 * inch])

    if heatmap_table is not None or holdings_table is not None:
        left = [_subhead("Monthly Returns")]
        if heatmap_table is not None:
            left.append(heatmap_table)
        right = [_subhead("Top 10 Holdings")]
        if holdings_table is not None:
            right.append(holdings_table)
        band_d = Table([[left, right]], colWidths=[4.65 * inch, 2.70 * inch])
        band_d.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
        elements += [KeepTogether([band_d]), Spacer(1, 3)]

    # --- Band E: trailing horizons -----------------------------------------------------
    horizons = trailing_horizon_returns(net_equity)
    horizon_order = ["1m", "3m", "6m", "ytd", "1y", "3y", "5y", "10y", "si"]
    horizon_labels = ["1M", "3M", "6M", "YTD", "1Y", "3Y (ann.)", "5Y (ann.)", "10Y (ann.)", "SI (ann.)"]
    horizon_table = _table(
        [horizon_labels, [_pct(horizons.get(k)) for k in horizon_order]],
        [0.83 * inch] * 9,
        aligns="center",
    )
    elements += [KeepTogether([_subhead("Trailing Performance Horizons"), horizon_table]), Spacer(1, 3)]

    # --- Band F: cost strip --------------------------------------------------------------
    if data.cost_totals:
        ct = data.cost_totals
        cost_band = _table(
            [
                ["", "Trading", "Financing", "Short borrow", "MER", "Total expense ratio"],
                [
                    "Annualized",
                    _pct(ct.get("trading_expense_ratio_annualized")),
                    _pct(ct.get("financing_expense_ratio_annualized")),
                    _pct(ct.get("short_borrow_expense_ratio_annualized")),
                    _pct(ct.get("mer_realized_annualized")),
                    _pct(ct.get("total_expense_ratio_annualized")),
                ],
            ],
            [2.30 * inch] + [1.04 * inch] * 5,
        )
        elements += [KeepTogether([_subhead("Cost & Financing (annualized)"), cost_band]), Spacer(1, 3)]

    # --- Band G: margin | tax (only when the run produced them) -----------------------------
    margin_box = None
    if reg_t_active and data.margin_ledger is not None and not data.margin_ledger.empty:
        ct = data.cost_totals
        last_ledger_row = data.margin_ledger.iloc[-1]
        margin_rows = [
            ["Initial margin violation days", str(int(ct.get("reg_t_initial_violation_days", 0)))],
            ["Margin call days", str(int(ct.get("margin_call_days", 0)))],
            ["Revolver-absorbed call days", str(max(int(ct.get("margin_call_days", 0)) - int(ct.get("forced_liquidation_days", 0)), 0))],
            ["Forced liquidation days", str(int(ct.get("forced_liquidation_days", 0)))],
            ["Total liquidated (forced)", f"${ct.get('total_liquidated_value', 0.0):,.0f}"],
            ["Revolver draws / paydowns", f"{int(ct.get('revolver_draw_events', 0))} / {int(ct.get('revolver_paydown_events', 0))}"],
            ["Total interest accrued", f"${ct.get('total_interest_accrued', 0.0):,.0f}"],
            ["Ending margin debit balance", f"${ct.get('ending_margin_debit_balance', 0.0):,.0f}"],
            ["Ending revolver balance", f"${ct.get('ending_revolver_balance', 0.0):,.0f}"],
            ["Ending escrowed short proceeds", f"${last_ledger_row.get('escrowed_short_proceeds', 0.0):,.0f}"],
            ["Ending initial margin required", f"${last_ledger_row.get('initial_margin_required', 0.0):,.0f}"],
            ["Ending maintenance margin required", f"${last_ledger_row.get('maintenance_margin_required', 0.0):,.0f}"],
            ["Ending buying power", f"${last_ledger_row.get('buying_power', 0.0):,.0f}"],
        ]
        margin_table = _table(
            [["Reg T Margin & Financing", ""]] + margin_rows,
            [2.30 * inch, 1.55 * inch],
            font=5.5,
        )
        margin_box = [_subhead("Margin & Financing (Reg T)"), margin_table]

    tax_box = None
    if data.tax_summary:
        ts = data.tax_summary
        n_short_lots = sum(1 for rg in data.realized_gains if rg.get("term") == "short")
        n_long_lots = sum(1 for rg in data.realized_gains if rg.get("term") == "long")
        n_wash_sale_lots = sum(1 for rg in data.realized_gains if rg.get("wash_sale_disallowed"))
        tax_rows = [
            ["Realized short-term gain", f"${ts.get('realized_short_term_gain', 0.0):,.0f}"],
            ["Short-term lots closed", str(n_short_lots)],
            ["Realized long-term gain", f"${ts.get('realized_long_term_gain', 0.0):,.0f}"],
            ["Long-term lots closed", str(n_long_lots)],
            ["Wash-sale disallowed losses", f"${ts.get('wash_sale_disallowed_total', 0.0):,.0f}"],
            ["Wash-sale-flagged lots", str(n_wash_sale_lots)],
            ["Dividend income", f"${ts.get('dividend_income', 0.0):,.0f}"],
            ["Estimated tax owed", f"${ts.get('tax_owed', 0.0):,.0f}"],
            ["After-tax return", _pct(ts.get("after_tax_return"))],
        ]
        tax_table = _table(
            [["Tax Summary (US federal, estimated)", ""]] + tax_rows,
            [1.95 * inch, 1.50 * inch],
            font=5.5,
        )
        tax_box = [_subhead("Tax Summary"), tax_table]

    if margin_box is not None or tax_box is not None:
        band_g = Table(
            [[margin_box if margin_box is not None else "", "", tax_box if tax_box is not None else ""]],
            colWidths=[3.85 * inch, 0.20 * inch, 3.45 * inch],
        )
        band_g.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
        elements += [KeepTogether([band_g]), Spacer(1, 3)]

    # --- Band H: disclaimer pointer ---------------------------------------------------------
    elements += [
        Spacer(1, 2),
        Paragraph(
            "This is a research/backtesting report, not investment, trading, or tax advice. "
            "Full disclosures and all detail data: see the companion Excel workbook.",
            disclaimer_style,
        ),
    ]

    doc.build(elements, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    return buf.getvalue()


def _write_wide_sheet(writer, name: str, df: pd.DataFrame) -> None:
    """Writes a wide, day-indexed DataFrame (Historical_Asset_Weights, Daily_Return_Contributions
    -- hundreds of symbol columns x thousands of days) directly via xlsxwriter's `write_column`
    instead of `df.to_excel(writer, ...)`. Measured ~2.6x faster: `to_excel` still goes through
    pandas' own per-cell Python dispatch (`pandas/io/formats/excel.py`) even with the xlsxwriter
    engine underneath it, so swapping the engine alone (what every other sheet in this workbook
    still does -- their row/column counts are small enough it isn't worth this) only captured
    part of the win. At the scale these two sheets actually reach (a 40yr/500-symbol run), they
    were the two costliest sheets in the whole workbook -- see docs/ENGINE_ISSUES.md §11.

    Only writes the data -- the header row, column widths/number formats, freeze panes, and
    everything else in `render_excel`'s `sheet_specs` loop is unchanged and still applies to a
    sheet created this way (it only needs `writer.sheets[name]` to exist, which this sets)."""
    sheet = writer.book.add_worksheet(name)
    writer.sheets[name] = sheet
    date_fmt = writer.book.add_format({"num_format": "yyyy-mm-dd"})
    sheet.write_column(1, 0, [d.to_pydatetime() for d in df.index], date_fmt)
    values = df.to_numpy()
    for col_i in range(values.shape[1]):
        col = values[:, col_i]
        # The common case (no NaN) writes the raw numpy column directly -- fast. A column with
        # any NaN falls back to a per-element Python list with NaN mapped to `None` (xlsxwriter
        # writes `None` as a blank cell, matching what `to_excel` does with a NaN cell -- `write`
        # would otherwise raise on a bare NaN/inf without an explicit `nan_inf_to_errors` option).
        if np.isnan(col).any():
            col = [None if np.isnan(v) else v for v in col]
        sheet.write_column(1, col_i + 1, col)


def render_excel(data: TearSheetData) -> bytes:
    buf = BytesIO()
    net_equity = (1 + data.net_returns.fillna(0)).cumprod()
    gross_equity = (1 + data.gross_returns.fillna(0)).cumprod()
    bench_equity = (1 + data.benchmark_returns.fillna(0)).cumprod()

    rp = data.run_params or {}
    run_params = pd.DataFrame(
        {
            "Parameter": [
                "Name", "Benchmark", "Start", "End", "Generated",
                "AUM", "Commission (bps)", "Slippage (bps)", "MER (annual)",
                "Financing base rate", "Financing spread", "Short borrow fee (bps/yr)",
                "Margin mode", "Allow revolver (Reg T)", "Max gross leverage", "Min cash floor",
            ],
            "Value": [
                data.name, data.benchmark_label, str(data.start), str(data.end), str(date.today()),
                rp.get("aum"), rp.get("commission_bps"), rp.get("slippage_bps"), rp.get("mer_annual"),
                rp.get("financing_base_rate"), rp.get("financing_spread"), rp.get("short_borrow_bps"),
                rp.get("margin_mode"),
                # Stringified rather than a native Python bool: a bool sitting in the same object
                # column as numeric values (e.g. `min_cash_pct=0.0` two rows down) round-trips
                # through openpyxl's Excel read/write as a collapsed bool -- 0.0 comes back as
                # "False" -- since Excel/pandas' type inference unifies 0/1-valued numeric cells
                # with real boolean cells in the same column. Confirmed via a minimal repro.
                "Yes" if rp.get("allow_revolver") else "No",
                rp.get("max_gross_leverage"), rp.get("min_cash_pct"),
            ],
        }
    )

    metric_keys = sorted(set(data.gross_metrics) | set(data.net_metrics))
    ex_post = pd.DataFrame(
        {
            "Metric": metric_keys,
            "Gross": [data.gross_metrics.get(k) for k in metric_keys],
            "Net": [data.net_metrics.get(k) for k in metric_keys],
        }
    )

    daily_series = pd.DataFrame(
        {
            "Gross_Cum_Return": gross_equity - 1.0,
            "Net_Cum_Return": net_equity - 1.0,
            "Benchmark_Cum_Return": bench_equity - 1.0,
            "Gross_Daily_Return": data.gross_returns,
            "Net_Daily_Return": data.net_returns,
            "Benchmark_Daily_Return": data.benchmark_returns,
        }
    )

    contributions = daily_contribution(data.weights_history, data.bars_by_symbol)
    monthly_attribution = contributions.resample("ME").sum() if not contributions.empty else contributions
    # Year x month matrix matching the PDF heatmap -- a different number from `monthly_attribution`
    # (per-symbol contribution sums vs. plain net-return months), so both belong in the workbook.
    monthly_returns_matrix = monthly_returns_table(data.net_returns)

    holdings_df = pd.DataFrame(top_holdings(data.weights_history, n=10))
    sector_df = (
        pd.DataFrame.from_dict(data.sector_attribution, orient="index")
        if data.sector_attribution
        else pd.DataFrame()
    )
    liquidity_df = pd.DataFrame(data.liquidity) if data.liquidity else pd.DataFrame()
    tax_summary_df = (
        pd.DataFrame({"Metric": list(data.tax_summary.keys()), "Value": list(data.tax_summary.values())})
        if data.tax_summary
        else pd.DataFrame()
    )
    realized_gains_df = pd.DataFrame(data.realized_gains) if data.realized_gains else pd.DataFrame()
    all_fills = list(data.fills) + _liquidation_blotter_rows(data.margin_events)
    all_fills.sort(key=lambda f: f["date"])
    fills_df = pd.DataFrame(all_fills) if all_fills else pd.DataFrame()
    factor_df = (
        pd.DataFrame(
            [
                {"symbol": f["symbol"], "factor_name": f["factor_name"], "correlation": f["correlation"]}
                for f in data.factor_correlations
            ]
        )
        if data.factor_correlations
        else pd.DataFrame()
    )

    # Disclosures first (Excel readers see sheet tabs in the order they're written -- unmissable
    # rather than trailing after a dozen other tabs) and an Executive Summary headline sheet
    # second, mirroring the PDF's page-1 layout.
    disclosures_df = pd.DataFrame({"Disclosures": DISCLOSURES_TEXT})
    n_days = len(data.net_returns)
    if n_days:
        years = max(n_days / 252, 1 / 252)
        net_ann = float(net_equity.iloc[-1]) ** (1 / years) - 1.0
    else:
        net_ann = None
    reg_t_compliant = _reg_t_verdict(data.cost_totals)
    executive_summary_df = pd.DataFrame(
        {
            "Metric": [
                "Net Sharpe", "Net Return (ann.)", "Max Drawdown (net)", "Margin Mode",
                "Reg T / FINRA 4210 Compliant (this run)", "After-Tax Return (est.)",
            ],
            "Value": [
                data.net_metrics.get("sharpe"),
                net_ann,
                data.net_metrics.get("max_drawdown"),
                str(rp.get("margin_mode", "-")).replace("_", " ").title(),
                reg_t_compliant,
                data.tax_summary.get("after_tax_return") if data.tax_summary else "N/A (no tax model)",
            ],
        }
    )

    with pd.ExcelWriter(buf, engine="xlsxwriter") as writer:
        disclosures_df.to_excel(writer, sheet_name="Disclosures", index=False)
        executive_summary_df.to_excel(writer, sheet_name="Executive_Summary", index=False)
        run_params.to_excel(writer, sheet_name="Run_Parameters", index=False)
        if data.cost_totals:
            # Everything the PDF cost strip and margin band show, as one Parameter/Value sheet
            # (annualized ratios, dollar totals, and the Reg T diagnostics).
            ct = data.cost_totals
            cost_summary_df = pd.DataFrame({
                "Cost": [
                    "Trading expense ratio (ann.)", "Financing expense ratio (ann.)",
                    "Short borrow expense ratio (ann.)", "MER realized (ann.)",
                    "Total expense ratio (ann.)",
                    "Total trading cost ($)", "Total financing ($)", "Total short borrow ($)",
                    "Total MER ($)",
                    "Reg T initial violation days", "Margin call days", "Forced liquidation days",
                    "Total liquidated value ($)", "Revolver draw events", "Revolver paydown events",
                    "Total interest accrued ($)", "Ending margin debit balance ($)",
                    "Ending revolver balance ($)",
                ],
                "Value": [
                    ct.get("trading_expense_ratio_annualized"),
                    ct.get("financing_expense_ratio_annualized"),
                    ct.get("short_borrow_expense_ratio_annualized"),
                    ct.get("mer_realized_annualized"),
                    ct.get("total_expense_ratio_annualized"),
                    (ct.get("total_commission", 0.0) or 0.0) + (ct.get("total_slippage", 0.0) or 0.0),
                    ct.get("total_financing"), ct.get("total_short_borrow"), ct.get("total_mer"),
                    ct.get("reg_t_initial_violation_days"), ct.get("margin_call_days"),
                    ct.get("forced_liquidation_days"), ct.get("total_liquidated_value"),
                    ct.get("revolver_draw_events"), ct.get("revolver_paydown_events"),
                    ct.get("total_interest_accrued"), ct.get("ending_margin_debit_balance"),
                    ct.get("ending_revolver_balance"),
                ],
            })
            cost_summary_df.to_excel(writer, sheet_name="Cost_Summary", index=False)
        ex_post.to_excel(writer, sheet_name="ExPost_Analytics", index=False)
        daily_series.to_excel(writer, sheet_name="Daily_Series")
        if not data.weights_history.empty:
            _write_wide_sheet(writer, "Historical_Asset_Weights", data.weights_history)
        if not contributions.empty:
            _write_wide_sheet(writer, "Daily_Return_Contributions", contributions)
            monthly_attribution.to_excel(writer, sheet_name="Monthly_Attribution")
        if monthly_returns_matrix:
            monthly_returns_df = pd.DataFrame(monthly_returns_matrix).T
            monthly_returns_df.columns = [MONTH_NAMES[int(c) - 1] for c in monthly_returns_df.columns]
            monthly_returns_df.index.name = "Year"
            monthly_returns_df.to_excel(writer, sheet_name="Monthly_Returns")
        if not holdings_df.empty:
            holdings_df.to_excel(writer, sheet_name="Top_Holdings", index=False)
        if not sector_df.empty:
            sector_df.to_excel(writer, sheet_name="Sector_Attribution")
        if not liquidity_df.empty:
            liquidity_df.to_excel(writer, sheet_name="Liquidity", index=False)
        if not factor_df.empty:
            factor_df.to_excel(writer, sheet_name="Factor_Correlations", index=False)
        if data.margin_ledger is not None and not data.margin_ledger.empty:
            data.margin_ledger.to_excel(writer, sheet_name="Margin_Ledger")
        if data.margin_events:
            events_df = pd.DataFrame(data.margin_events)
            events_df.to_excel(writer, sheet_name="Margin_Events", index=False)
        if not tax_summary_df.empty:
            tax_summary_df.to_excel(writer, sheet_name="Tax_Summary", index=False)
        if not realized_gains_df.empty:
            realized_gains_df.to_excel(writer, sheet_name="Realized_Gains", index=False)
        if not fills_df.empty:
            fills_df.to_excel(writer, sheet_name="Trade_Blotter", index=False)

        workbook = writer.book
        # xlsxwriter can't restyle an already-written cell the way openpyxl could post-hoc --
        # every format has to be attached at write time (or by rewriting the same cell with a
        # format, for the handful of per-row cases below). `get_fmt` memoizes `Format` objects
        # (xlsxwriter recommends reuse over creating a fresh one per cell) scoped to this single
        # `workbook` instance -- a cache shared across calls/workbooks would hand back a `Format`
        # tied to a *different* xlsxwriter Workbook, which silently corrupts the output.
        _format_cache: dict[tuple, object] = {}

        def get_fmt(**props):
            key = tuple(sorted(props.items()))
            if key not in _format_cache:
                _format_cache[key] = workbook.add_format(props)
            return _format_cache[key]

        header_fmt = get_fmt(bold=True, font_color="FFFFFF", bg_color=NAVY_HEX)
        # Column widths + a per-sheet number format both go through one `set_column` call per
        # column below (xlsxwriter's `set_column` fully overwrites a column's stored (width,
        # format) pair on every call -- setting them in two passes would let the second call
        # silently blank out the first's width). `has_index`: whether `to_excel` wrote this
        # sheet's DataFrame index as column A. `column_formats`: {column_name: number_format},
        # applied per-column -- `None`/omitted columns keep Excel's default "General" format.
        # Date-indexed sheets also freeze column A so the date stays visible scrolling right.
        date_indexed_sheets = {
            "Daily_Series", "Historical_Asset_Weights", "Daily_Return_Contributions",
            "Monthly_Attribution", "Monthly_Returns", "Sector_Attribution", "Margin_Ledger",
        }
        sheet_specs: dict[str, tuple[pd.DataFrame, bool, dict[str, str] | None]] = {
            "Disclosures": (disclosures_df, False, None),
            "Executive_Summary": (executive_summary_df, False, {
                "Net Sharpe": "0.00", "Net Return (ann.)": "0.00%", "Max Drawdown (net)": "0.00%",
            }),
            "Run_Parameters": (run_params, False, {
                "MER (annual)": "0.00%", "Financing base rate": "0.00%", "Financing spread": "0.00%",
                "Max gross leverage": "0.00", "Min cash floor": "0.00%", "AUM": "$#,##0",
            }),
            # ExPost_Analytics mixes ratios/return-fractions/a day-count within the same Gross/Net
            # columns -- a column-wide format can't express that; handled per-row below instead.
            "ExPost_Analytics": (ex_post, False, None),
            "Daily_Series": (daily_series, True, {c: "0.00%" for c in daily_series.columns}),
        }
        if data.cost_totals:
            sheet_specs["Cost_Summary"] = (cost_summary_df, False, {
                "Trading expense ratio (ann.)": "0.00%", "Financing expense ratio (ann.)": "0.00%",
                "Short borrow expense ratio (ann.)": "0.00%", "MER realized (ann.)": "0.00%",
                "Total expense ratio (ann.)": "0.00%",
                "Total trading cost ($)": "$#,##0", "Total financing ($)": "$#,##0",
                "Total short borrow ($)": "$#,##0", "Total MER ($)": "$#,##0",
                "Total liquidated value ($)": "$#,##0", "Total interest accrued ($)": "$#,##0",
                "Ending margin debit balance ($)": "$#,##0", "Ending revolver balance ($)": "$#,##0",
            })
        if not data.weights_history.empty:
            sheet_specs["Historical_Asset_Weights"] = (
                data.weights_history, True, {c: "0.00%" for c in data.weights_history.columns}
            )
        if not contributions.empty:
            sheet_specs["Daily_Return_Contributions"] = (
                contributions, True, {c: "0.00%" for c in contributions.columns}
            )
            sheet_specs["Monthly_Attribution"] = (
                monthly_attribution, True, {c: "0.00%" for c in monthly_attribution.columns}
            )
        if monthly_returns_matrix:
            sheet_specs["Monthly_Returns"] = (
                monthly_returns_df, True, {c: "0.00%" for c in monthly_returns_df.columns}
            )
        if not holdings_df.empty:
            sheet_specs["Top_Holdings"] = (holdings_df, False, {"weight": "0.00%"})
        if not sector_df.empty:
            # Sector_Attribution columns are all return-fraction splits (allocation/selection/
            # contribution) -- a weight-looking decimal like 0.0123 should read 1.23%.
            sheet_specs["Sector_Attribution"] = (sector_df, True, {c: "0.00%" for c in sector_df.columns})
        if not liquidity_df.empty:
            sheet_specs["Liquidity"] = (liquidity_df, False, {"weight": "0.00%", "days_to_liquidate": "0.0"})
        if not factor_df.empty:
            sheet_specs["Factor_Correlations"] = (factor_df, False, {"correlation": "0.00"})
        if data.margin_ledger is not None and not data.margin_ledger.empty:
            sheet_specs["Margin_Ledger"] = (
                data.margin_ledger, True, {c: "$#,##0" for c in data.margin_ledger.columns}
            )
        if data.margin_events:
            events_fmt = {}
            if "reduced_fraction" in events_df.columns:
                events_fmt["reduced_fraction"] = "0.0%"
            for col in ("liquidated_dollars", "amount"):
                if col in events_df.columns:
                    events_fmt[col] = "$#,##0"
            sheet_specs["Margin_Events"] = (events_df, False, events_fmt or None)
        if not tax_summary_df.empty:
            sheet_specs["Tax_Summary"] = (tax_summary_df, False, {
                "realized_short_term_gain": "$#,##0", "realized_long_term_gain": "$#,##0",
                "wash_sale_disallowed_total": "$#,##0", "dividend_income": "$#,##0",
                "tax_owed": "$#,##0", "after_tax_nav": "$#,##0", "after_tax_return": "0.00%",
            })
        if not realized_gains_df.empty:
            sheet_specs["Realized_Gains"] = (realized_gains_df, False, {
                "proceeds": "$#,##0.00", "cost_basis": "$#,##0.00", "gain": "$#,##0.00",
            })
        if not fills_df.empty:
            sheet_specs["Trade_Blotter"] = (fills_df, False, {
                "quantity": "#,##0", "price": "$#,##0.00", "trade_value": "$#,##0.00",
                "commission": "$#,##0.00", "slippage": "$#,##0.00",
            })

        # Reasonable column widths (scan at most the header + first ~25 data rows, vectorized --
        # wide frames like Historical_Asset_Weights run to hundreds of thousands of cells, and a
        # full scan touched every one of them purely to estimate a width the early rows already
        # pin down), the format from `sheet_specs` per column, a bold navy header row, and a
        # frozen header/index (row 2, so the header stays visible scrolling down).
        for name, (df, has_index, col_formats) in sheet_specs.items():
            sheet = writer.sheets[name]
            headers = ([df.index.name or ""] if has_index else []) + [str(c) for c in df.columns]
            sample = (df.reset_index() if has_index else df).head(25).astype(str)
            for col_i, header in enumerate(headers):
                width = len(header)
                if col_i < sample.shape[1] and len(sample):
                    col_max = sample.iloc[:, col_i].str.len().max()
                    if pd.notna(col_max):
                        width = max(width, int(col_max))
                width = min(max(width + 2, 10), 40)
                fmt_str = col_formats.get(header) if col_formats else None
                cell_fmt = get_fmt(num_format=fmt_str) if fmt_str else None
                sheet.set_column(col_i, col_i, width, cell_fmt)
                sheet.write(0, col_i, header, header_fmt)
            sheet.freeze_panes(1, 1 if name in date_indexed_sheets else 0)
            sheet.set_tab_color(NAVY_HEX)

        # ExPost_Analytics: per-row format, keyed by the row's Metric label (see `sheet_specs`
        # comment above) -- xlsxwriter can't restyle an already-written cell, so this rewrites
        # each Gross/Net cell with its own value plus a format, same value `to_excel` already
        # wrote. Cheap: ExPost_Analytics has ~25 rows regardless of backtest length.
        ep_sheet = writer.sheets["ExPost_Analytics"]
        ep_col_idx = {c: i for i, c in enumerate(ex_post.columns)}
        for row_i, key in enumerate(ex_post["Metric"], start=1):
            fmt = get_fmt(num_format=EXPOST_NUMBER_FORMATS.get(key, "0.00"))
            for col_name in ("Gross", "Net"):
                value = ex_post.iloc[row_i - 1][col_name]
                ep_sheet.write(row_i, ep_col_idx[col_name], None if pd.isna(value) else float(value), fmt)

        # Row-oriented (Parameter/Value-shaped) sheets: same "rewrite the cell with its own value
        # plus a format" pattern as ExPost_Analytics above, keyed by each row's label column.
        def apply_row_formats(sheet_name: str, df: pd.DataFrame, formats: dict[str, str], key_column: str, value_column: str = "Value") -> None:
            sheet = writer.sheets[sheet_name]
            value_idx = list(df.columns).index(value_column)
            for row_i, (key, value) in enumerate(zip(df[key_column], df[value_column]), start=1):
                fmt_str = formats.get(key)
                if fmt_str is None:
                    continue
                fmt = get_fmt(num_format=fmt_str)
                if isinstance(value, str):
                    sheet.write(row_i, value_idx, value, fmt)
                else:
                    sheet.write(row_i, value_idx, None if pd.isna(value) else float(value), fmt)

        apply_row_formats("Run_Parameters", run_params, {
            "MER (annual)": "0.00%", "Financing base rate": "0.00%", "Financing spread": "0.00%",
            "Max gross leverage": "0.00", "Min cash floor": "0.00%", "AUM": "$#,##0",
        }, key_column="Parameter")
        if data.cost_totals:
            apply_row_formats("Cost_Summary", cost_summary_df, {
                "Trading expense ratio (ann.)": "0.00%", "Financing expense ratio (ann.)": "0.00%",
                "Short borrow expense ratio (ann.)": "0.00%", "MER realized (ann.)": "0.00%",
                "Total expense ratio (ann.)": "0.00%",
                "Total trading cost ($)": "$#,##0", "Total financing ($)": "$#,##0",
                "Total short borrow ($)": "$#,##0", "Total MER ($)": "$#,##0",
                "Total liquidated value ($)": "$#,##0", "Total interest accrued ($)": "$#,##0",
                "Ending margin debit balance ($)": "$#,##0", "Ending revolver balance ($)": "$#,##0",
            }, key_column="Cost")
        apply_row_formats("Executive_Summary", executive_summary_df, {
            "Net Sharpe": "0.00", "Net Return (ann.)": "0.00%", "Max Drawdown (net)": "0.00%",
        }, key_column="Metric")
        if not tax_summary_df.empty:
            apply_row_formats("Tax_Summary", tax_summary_df, {
                "realized_short_term_gain": "$#,##0", "realized_long_term_gain": "$#,##0",
                "wash_sale_disallowed_total": "$#,##0", "dividend_income": "$#,##0",
                "tax_owed": "$#,##0", "after_tax_nav": "$#,##0", "after_tax_return": "0.00%",
            }, key_column="Metric")

        # Disclosures sheet: wide, word-wrapped column instead of the generic 40-char-capped
        # width every other sheet gets above -- these are full paragraphs, not short labels.
        disclosures_sheet = writer.sheets["Disclosures"]
        wrap_fmt = get_fmt(text_wrap=True, valign="top")
        disclosures_sheet.set_column(0, 0, 110)
        for row_i, text in enumerate(disclosures_df["Disclosures"], start=1):
            disclosures_sheet.write(row_i, 0, text, wrap_fmt)
            disclosures_sheet.set_row(row_i, 60)

        # Autofilters on every row-data sheet so long detail tables are filterable.
        for name in (
            "Daily_Series", "Historical_Asset_Weights", "Daily_Return_Contributions",
            "Monthly_Attribution", "Monthly_Returns", "Top_Holdings", "Sector_Attribution",
            "Liquidity", "Factor_Correlations", "Margin_Ledger", "Margin_Events",
            "Realized_Gains", "Trade_Blotter",
        ):
            if name in sheet_specs:
                df, has_index, _ = sheet_specs[name]
                n_cols = len(df.columns) + (1 if has_index else 0)
                writer.sheets[name].autofilter(0, 0, len(df), n_cols - 1)

        # Native embedded line chart for the equity curve, mirroring the PDF's chart instead of
        # leaving Excel with numbers only.
        daily_sheet = writer.sheets["Daily_Series"]
        n_rows = len(daily_series)  # last 0-indexed data row (data starts at row 1)
        chart = workbook.add_chart({"type": "line"})
        chart.set_title({"name": "Growth of $1 (Cumulative Return)"})
        chart.set_x_axis({"name": "Date"})
        chart.set_y_axis({"name": "Cumulative Return"})
        # openpyxl's `height, width = 8, 18` were centimeters; xlsxwriter takes pixels (96 DPI).
        chart.set_size({"width": round(18 * 37.795), "height": round(8 * 37.795)})
        for col_name in ("Net_Cum_Return", "Benchmark_Cum_Return"):
            col_idx = list(daily_series.columns).index(col_name) + 1  # +1 for the index column
            chart.add_series({
                "name": ["Daily_Series", 0, col_idx],
                "categories": ["Daily_Series", 1, 0, n_rows, 0],
                "values": ["Daily_Series", 1, col_idx, n_rows, col_idx],
            })
        daily_sheet.insert_chart("K2", chart)

        # Color-scale conditional formatting on Monthly_Attribution/Monthly_Returns, mirroring
        # the PDF heatmap's green/red logic.
        color_scale = {
            "type": "3_color_scale",
            "min_color": "FDE8E8", "mid_color": "FFFFFF", "max_color": "DEF7EC",
            "min_type": "min", "mid_type": "num", "mid_value": 0, "max_type": "max",
        }
        if not monthly_attribution.empty:
            n_data_rows = len(monthly_attribution)
            n_data_cols = len(monthly_attribution.columns)
            if n_data_rows > 0 and n_data_cols > 0:
                writer.sheets["Monthly_Attribution"].conditional_format(
                    1, 1, n_data_rows, n_data_cols, color_scale
                )
        if monthly_returns_matrix:
            n_data_rows = len(monthly_returns_df)
            n_data_cols = len(monthly_returns_df.columns)
            if n_data_rows > 0:
                writer.sheets["Monthly_Returns"].conditional_format(1, 1, n_data_rows, n_data_cols, color_scale)

    return buf.getvalue()
