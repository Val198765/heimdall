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
import pandas as pd
from openpyxl.chart import LineChart, Reference
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    Image,
    KeepTogether,
    PageBreak,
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
    "no prior-year loss carryforward, and no qualified-vs-non-qualified dividend distinction. "
    "These estimates are not prepared by a CPA or tax attorney and are not a substitute for "
    "advice from a qualified tax professional before making any real decision.",
    f"{BRAND_NAME} — CONFIDENTIAL. For internal research use only. Not for redistribution.",
]

MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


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
    fig, ax = plt.subplots(figsize=(7.2, 2.3))
    ax.plot(net_equity.index, net_equity.values, color=NAVY_HEX, linewidth=1.5, label=data.name)
    ax.plot(bench_equity.index, bench_equity.values, color=BENCHMARK_LINE_HEX, linewidth=1.1, linestyle="--", label=data.benchmark_label)
    ax.grid(True, linestyle="--", alpha=0.3, color="#CBD5E0")
    ax.tick_params(labelsize=7)
    ax.legend(loc="upper left", fontsize=7, frameon=False)
    fig.tight_layout()
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    return buf.getvalue()


def _drawdown_png(net_equity: pd.Series) -> bytes:
    running_max = net_equity.cummax()
    drawdown = net_equity / running_max - 1.0
    fig, ax = plt.subplots(figsize=(7.2, 1.7))
    ax.fill_between(drawdown.index, drawdown.values * 100, 0, color=NAVY_HEX, alpha=0.35, linewidth=0)
    ax.plot(drawdown.index, drawdown.values * 100, color=NAVY_HEX, linewidth=0.8)
    ax.grid(True, linestyle="--", alpha=0.3, color="#CBD5E0")
    ax.tick_params(labelsize=7)
    ax.set_ylabel("Drawdown %", fontsize=7)
    fig.tight_layout()
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    return buf.getvalue()


def _monthly_bar_png(monthly: dict) -> bytes | None:
    """Bar chart over the same monthly-return data the heatmap table already renders as bare
    numbers -- a visual complement, not a replacement."""
    points = []
    for year in sorted(monthly.keys()):
        for month_i in range(1, 13):
            value = monthly[year].get(str(month_i))
            if value is not None:
                points.append((f"{str(year)[2:]}-{month_i:02d}", value))
    if not points:
        return None
    labels = [p[0] for p in points]
    values = [p[1] * 100 for p in points]
    fig, ax = plt.subplots(figsize=(7.2, 1.7))
    bar_colors = [NAVY_HEX if v >= 0 else "#B91C1C" for v in values]
    ax.bar(range(len(values)), values, color=bar_colors, width=0.8)
    step = max(1, len(labels) // 12)
    ax.set_xticks(range(0, len(labels), step))
    ax.set_xticklabels(labels[::step], fontsize=6, rotation=45, ha="right")
    ax.axhline(0, color="#94A3B8", linewidth=0.6)
    ax.grid(True, axis="y", linestyle="--", alpha=0.3, color="#CBD5E0")
    ax.tick_params(labelsize=7)
    ax.set_ylabel("Monthly Return %", fontsize=7)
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


def render_pdf(data: TearSheetData) -> bytes:
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=letter, topMargin=0.4 * inch, bottomMargin=0.4 * inch,
        leftMargin=0.5 * inch, rightMargin=0.5 * inch,
    )
    styles = getSampleStyleSheet()
    kicker_style = ParagraphStyle(
        "TSKicker", parent=styles["Normal"], textColor=NAVY, fontSize=9,
        fontName="Helvetica-Bold", spaceAfter=2,
    )
    title_style = ParagraphStyle("TSTitle", parent=styles["Title"], textColor=NAVY, fontSize=20, leading=24)
    section_style = ParagraphStyle(
        "TSSection", parent=styles["Heading2"], textColor=colors.white, backColor=NAVY,
        fontSize=9.5, leading=15, spaceBefore=8, spaceAfter=5, borderPadding=4,
    )
    small = styles["Normal"]
    disclaimer_style = ParagraphStyle(
        "TSDisclaimer", parent=styles["Normal"], textColor=colors.HexColor("#64748B"), fontSize=6.5,
    )
    disclosure_style = ParagraphStyle(
        "TSDisclosure", parent=styles["Normal"], textColor=colors.HexColor("#334155"), fontSize=7.5,
        leading=10, spaceAfter=6,
    )
    disclosure_heading_style = ParagraphStyle(
        "TSDisclosureHeading", parent=styles["Heading1"], textColor=NAVY, fontSize=13, spaceAfter=8,
    )

    # Computed once, reused by the executive-summary chart, the detail-section equity/drawdown
    # charts, and the trailing-horizons table.
    net_equity = (1 + data.net_returns.fillna(0)).cumprod()

    # --- Page 1: Executive Summary --------------------------------------------------------
    n_days = len(data.net_returns)
    if n_days:
        years = max(n_days / 252, 1 / 252)
        net_ann = _pct(float(net_equity.iloc[-1]) ** (1 / years) - 1.0)
    else:
        net_ann = "-"
    reg_t_active = data.cost_totals is not None and data.cost_totals.get("reg_t_maintenance_call_days") is not None
    reg_t_compliant = (
        "Yes" if reg_t_active and data.cost_totals.get("reg_t_maintenance_call_days", 0) == 0
        else ("No" if reg_t_active else "N/A (institutional mode)")
    )
    headline_rows = [
        ["Net Sharpe", _num(data.net_metrics.get("sharpe"))],
        ["Net Return (ann.)", net_ann],
        ["Max Drawdown (net)", _pct(data.net_metrics.get("max_drawdown"))],
        ["Margin Mode", str((data.run_params or {}).get("margin_mode", "-")).replace("_", " ").title()],
        ["Reg T / FINRA 4210 Compliant (this run)", reg_t_compliant],
        [
            "After-Tax Return (est.)",
            _pct(data.tax_summary.get("after_tax_return")) if data.tax_summary else "N/A (no tax model)",
        ],
    ]
    headline_table = Table(headline_rows, colWidths=[2.6 * inch, 2.0 * inch])
    headline_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (0, -1), HEADER_GRAY),
            ("FONTSIZE", (0, 0), (-1, -1), 9.5),
            ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
            ("ROWBACKGROUNDS", (1, 0), (1, -1), [colors.white, ZEBRA_GRAY]),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (1, 0), (1, -1), 8),
        ])
    )
    exec_chart_png = _equity_curve_png(data, net_equity)
    elements: list = [
        Paragraph(BRAND_NAME.upper(), kicker_style),
        Paragraph(f"{data.name} — Tear Sheet", title_style),
        Paragraph(
            f"Benchmark: {data.benchmark_label} &nbsp;|&nbsp; Window: {data.start} to {data.end} "
            f"&nbsp;|&nbsp; Generated {date.today()}",
            small,
        ),
        Spacer(1, 10),
        Paragraph("Executive Summary", section_style),
        headline_table,
        Spacer(1, 8),
        Paragraph("Growth of $1 vs Benchmark", section_style),
        Image(BytesIO(exec_chart_png), width=7.0 * inch, height=2.2 * inch),
        Spacer(1, 10),
        Paragraph(
            "This is a research/backtesting report, not investment, trading, or tax advice -- "
            "see full Disclosures on the final page.",
            disclaimer_style,
        ),
        PageBreak(),
    ]

    # Ex-post stats (net) side by side with gross for a quick cost-drag comparison.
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
    table_data = [["Metric", "Net", "Gross"]] + [
        [label, val if isinstance(val, str) else _num(val), gval if isinstance(gval, str) else _num(gval)]
        for label, val, gval in metric_rows
    ]
    stats_table = Table(table_data, colWidths=[1.7 * inch, 0.75 * inch, 0.75 * inch])
    stats_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), NAVY),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 7.5),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA_GRAY]),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (1, 0), (-1, -1), 8),
        ])
    )

    # Fund parameters -- what settings actually produced this run (AUM, cost/financing model,
    # margin mode, leverage caps). Side by side with Ex-Post Analytics, JMTL-fact-sheet style,
    # rather than leaving a reader to guess what a PDF represents.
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
    params_table = Table([["Fund Parameter", "Value"]] + param_rows, colWidths=[1.9 * inch, 1.3 * inch])
    params_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), HEADER_GRAY),
            ("FONTSIZE", (0, 0), (-1, -1), 7.5),
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA_GRAY]),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (1, 0), (1, -1), 8),
        ])
    )

    fund_row_table = Table(
        [[params_table, stats_table]], colWidths=[3.35 * inch, 3.35 * inch]
    )
    fund_row_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    elements += [
        Paragraph("Fund Parameters", section_style),
        fund_row_table,
        Spacer(1, 8),
    ]

    # Drawdown chart -- the Growth-of-$1 chart already appeared once on the Executive Summary
    # page above, no need to repeat it here.
    drawdown_png_bytes = _drawdown_png(net_equity)
    elements += [
        Paragraph("Drawdown", section_style),
        Image(BytesIO(drawdown_png_bytes), width=7.0 * inch, height=1.65 * inch),
        Spacer(1, 8),
    ]

    # Trailing horizons.
    horizons = trailing_horizon_returns(net_equity)
    horizon_order = ["1m", "3m", "6m", "ytd", "1y", "3y", "5y", "10y", "si"]
    horizon_labels = ["1M", "3M", "6M", "YTD", "1Y", "3Y (ann.)", "5Y (ann.)", "10Y (ann.)", "SI (ann.)"]
    horizon_table = Table(
        [horizon_labels, [_pct(horizons.get(k)) for k in horizon_order]],
        colWidths=[0.77 * inch] * 9,
    )
    horizon_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), HEADER_GRAY),
            ("FONTSIZE", (0, 0), (-1, -1), 7.5),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA_GRAY]),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ])
    )
    elements += [Paragraph("Trailing Performance Horizons", section_style), horizon_table, Spacer(1, 8)]

    # Monthly returns heatmap and top holdings, side by side (65/35 split) rather than stacked
    # full-width one after another -- keeps a one-page fact sheet from running long/disjointed.
    heatmap_table = None
    monthly = monthly_returns_table(data.net_returns)
    if monthly:
        years = sorted(monthly.keys())
        heatmap_rows = [["Year", *MONTH_NAMES]]
        style_commands = [
            ("BACKGROUND", (0, 0), (-1, 0), HEADER_GRAY),
            ("FONTSIZE", (0, 0), (-1, -1), 6.5),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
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
        heatmap_table = Table(heatmap_rows, colWidths=[0.35 * inch] + [0.365 * inch] * 12)
        heatmap_table.setStyle(TableStyle(style_commands))

    holdings_table = None
    holdings = top_holdings(data.weights_history, n=10)
    if holdings:
        holdings_rows = [["Symbol", "Weight"]] + [[h["symbol"], _pct(h["weight"])] for h in holdings]
        # Must sum to <= the 1.95in cell `two_up` (below) allots this table's column, or the
        # table silently overflows its cell and drifts out of alignment with everything beside
        # it -- confirmed via inspection, this was previously 2.1in (1.2 + 0.9) inside a 1.95in
        # cell.
        holdings_table = Table(holdings_rows, colWidths=[1.15 * inch, 0.80 * inch])
        holdings_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), HEADER_GRAY),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA_GRAY]),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (1, 0), (1, -1), 6),
            ])
        )

    if heatmap_table is not None or holdings_table is not None:
        left = [Paragraph("Monthly Returns", section_style)]
        if heatmap_table is not None:
            left.append(heatmap_table)
        right = [Paragraph("Top 10 Holdings", section_style)]
        if holdings_table is not None:
            right.append(holdings_table)
        two_up = Table([[left, right]], colWidths=[4.75 * inch, 1.95 * inch])
        two_up.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
        elements += [two_up, Spacer(1, 8)]

    monthly_bar_png_bytes = _monthly_bar_png(monthly) if monthly else None
    if monthly_bar_png_bytes is not None:
        elements += [
            Paragraph("Monthly Returns (Chart)", section_style),
            Image(BytesIO(monthly_bar_png_bytes), width=7.0 * inch, height=1.65 * inch),
            Spacer(1, 8),
        ]

    if data.cost_totals:
        ct = data.cost_totals
        cost_rows = [
            ["Trading (comm. + slippage)", _pct(ct.get("trading_expense_ratio_annualized"))],
            ["Financing", _pct(ct.get("financing_expense_ratio_annualized"))],
            ["Short borrow", _pct(ct.get("short_borrow_expense_ratio_annualized"))],
            ["MER", _pct(ct.get("mer_realized_annualized"))],
            ["Total expense ratio (ann.)", _pct(ct.get("total_expense_ratio_annualized"))],
        ]
        cost_table = Table([["Cost Component", "Annualized"]] + cost_rows, colWidths=[2.6 * inch, 1.4 * inch])
        cost_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), HEADER_GRAY),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA_GRAY]),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (1, 0), (1, -1), 8),
            ])
        )
        elements += [KeepTogether([Paragraph("Cost Waterfall", section_style), cost_table]), Spacer(1, 8)]

    if data.cost_totals and data.cost_totals.get("reg_t_maintenance_call_days") is not None and (
        data.margin_ledger is not None and not data.margin_ledger.empty
    ):
        ct = data.cost_totals
        last_ledger_row = data.margin_ledger.iloc[-1]
        margin_rows = [
            ["Initial margin violation days", str(int(ct.get("reg_t_initial_violation_days", 0)))],
            ["Margin call days", str(int(ct.get("margin_call_days", 0)))],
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
        margin_table = Table([["Reg T Margin & Financing", ""]] + margin_rows, colWidths=[2.6 * inch, 1.4 * inch])
        margin_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), HEADER_GRAY),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA_GRAY]),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (1, 0), (1, -1), 8),
            ])
        )
        elements += [
            KeepTogether([Paragraph("Margin & Financing (Reg T)", section_style), margin_table]),
            Spacer(1, 8),
        ]

        liquidation_events = [e for e in data.margin_events if e.get("type") == "forced_liquidation"][:15]
        if liquidation_events:
            event_rows = [
                [str(e["date"].date()) if hasattr(e["date"], "date") else str(e["date"]),
                 f"{e.get('reduced_fraction', 0.0) * 100:.1f}%",
                 f"${e.get('liquidated_dollars', 0.0):,.0f}"]
                for e in liquidation_events
            ]
            event_table = Table(
                [["Date", "Reduced by", "Liquidated"]] + event_rows,
                colWidths=[1.3 * inch, 1.0 * inch, 1.3 * inch],
            )
            event_table.setStyle(
                TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), HEADER_GRAY),
                    ("FONTSIZE", (0, 0), (-1, -1), 7),
                    ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                    ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA_GRAY]),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (1, 0), (-1, -1), 8),
                ])
            )
            note = "(most recent 15 shown)" if len(
                [e for e in data.margin_events if e.get("type") == "forced_liquidation"]
            ) > 15 else ""
            elements += [
                KeepTogether([Paragraph(f"Forced Liquidation Events {note}", section_style), event_table]),
                Spacer(1, 8),
            ]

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
        tax_table = Table([["Tax Summary (US federal, estimated)", ""]] + tax_rows, colWidths=[2.6 * inch, 1.4 * inch])
        tax_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), HEADER_GRAY),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ZEBRA_GRAY]),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (1, 0), (1, -1), 8),
            ])
        )
        elements += [KeepTogether([Paragraph("Tax Summary", section_style), tax_table]), Spacer(1, 8)]

    # --- Final page: Disclosures ----------------------------------------------------------
    elements += [PageBreak(), Paragraph("Disclosures", disclosure_heading_style)]
    elements += [Paragraph(p, disclosure_style) for p in DISCLOSURES_TEXT]

    doc.build(elements, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    return buf.getvalue()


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
    reg_t_active = data.cost_totals is not None and data.cost_totals.get("reg_t_maintenance_call_days") is not None
    reg_t_compliant = (
        "Yes" if reg_t_active and data.cost_totals.get("reg_t_maintenance_call_days", 0) == 0
        else ("No" if reg_t_active else "N/A (institutional mode)")
    )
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

    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        disclosures_df.to_excel(writer, sheet_name="Disclosures", index=False)
        executive_summary_df.to_excel(writer, sheet_name="Executive_Summary", index=False)
        run_params.to_excel(writer, sheet_name="Run_Parameters", index=False)
        ex_post.to_excel(writer, sheet_name="ExPost_Analytics", index=False)
        daily_series.to_excel(writer, sheet_name="Daily_Series")
        if not data.weights_history.empty:
            data.weights_history.to_excel(writer, sheet_name="Historical_Asset_Weights")
        if not contributions.empty:
            contributions.to_excel(writer, sheet_name="Daily_Return_Contributions")
            monthly_attribution.to_excel(writer, sheet_name="Monthly_Attribution")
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

        # Reasonable column widths, bold navy header row, and a frozen header/index (row 2, so
        # the header stays visible when scrolling a long sheet; date-indexed sheets also freeze
        # column A so the date column stays visible when scrolling right).
        header_fill = PatternFill(start_color=NAVY_HEX.lstrip("#"), end_color=NAVY_HEX.lstrip("#"), fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        date_indexed_sheets = {
            "Daily_Series", "Historical_Asset_Weights", "Daily_Return_Contributions",
            "Monthly_Attribution", "Sector_Attribution", "Margin_Ledger",
        }
        for name, sheet in writer.sheets.items():
            for col_cells in sheet.columns:
                length = max((len(str(c.value)) for c in col_cells if c.value is not None), default=10)
                sheet.column_dimensions[get_column_letter(col_cells[0].column)].width = min(max(length + 2, 10), 40)
            for cell in sheet[1]:
                cell.fill = header_fill
                cell.font = header_font
            sheet.freeze_panes = "B2" if name in date_indexed_sheets else "A2"
            sheet.sheet_properties.tabColor = NAVY_HEX.lstrip("#")

        # Disclosures sheet: wide, word-wrapped column instead of the generic 40-char-capped
        # width every other sheet gets above -- these are full paragraphs, not short labels.
        disclosures_sheet = writer.sheets["Disclosures"]
        disclosures_sheet.column_dimensions["A"].width = 110
        for row in disclosures_sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
            disclosures_sheet.row_dimensions[row[0].row].height = 60

        # Percent/dollar number formats -- targeted at the known rate/dollar columns per sheet
        # rather than guessing generically across every numeric column.
        _apply_number_format(writer.sheets["Run_Parameters"], run_params, {
            "MER (annual)": "0.00%", "Financing base rate": "0.00%", "Financing spread": "0.00%",
            "Max gross leverage": "0.00", "Min cash floor": "0.00%", "AUM": "$#,##0",
        }, value_column="Value", key_column="Parameter")
        _apply_column_number_format(writer.sheets["ExPost_Analytics"], ex_post, {"Gross": "0.00", "Net": "0.00"})
        _apply_number_format(writer.sheets["Executive_Summary"], executive_summary_df, {
            "Net Sharpe": "0.00", "Net Return (ann.)": "0.00%", "Max Drawdown (net)": "0.00%",
        }, value_column="Value", key_column="Metric")
        _apply_column_number_format(
            writer.sheets["Daily_Series"], daily_series,
            {c: "0.00%" for c in daily_series.columns}, has_index=True,
        )
        if not tax_summary_df.empty:
            _apply_number_format(writer.sheets["Tax_Summary"], tax_summary_df, {
                "realized_short_term_gain": "$#,##0", "realized_long_term_gain": "$#,##0",
                "wash_sale_disallowed_total": "$#,##0", "dividend_income": "$#,##0",
                "tax_owed": "$#,##0", "after_tax_nav": "$#,##0", "after_tax_return": "0.00%",
            }, value_column="Value", key_column="Metric")
        if not realized_gains_df.empty:
            _apply_column_number_format(writer.sheets["Realized_Gains"], realized_gains_df, {
                "proceeds": "$#,##0.00", "cost_basis": "$#,##0.00", "gain": "$#,##0.00",
            })
        if not fills_df.empty:
            _apply_column_number_format(writer.sheets["Trade_Blotter"], fills_df, {
                "quantity": "#,##0", "price": "$#,##0.00", "trade_value": "$#,##0.00",
                "commission": "$#,##0.00", "slippage": "$#,##0.00",
            })

        # The rest of the workbook was shipping as raw unformatted floats (Excel's default
        # "General" format) -- a portfolio weight literally reading `0.01016676242579706`
        # instead of `1.02%`. Every remaining sheet gets the same targeted treatment as above.
        if not data.weights_history.empty:
            _apply_column_number_format(
                writer.sheets["Historical_Asset_Weights"], data.weights_history,
                {c: "0.00%" for c in data.weights_history.columns}, has_index=True,
            )
        if not contributions.empty:
            _apply_column_number_format(
                writer.sheets["Daily_Return_Contributions"], contributions,
                {c: "0.00%" for c in contributions.columns}, has_index=True,
            )
            _apply_column_number_format(
                writer.sheets["Monthly_Attribution"], monthly_attribution,
                {c: "0.00%" for c in monthly_attribution.columns}, has_index=True,
            )
        if not holdings_df.empty:
            _apply_column_number_format(writer.sheets["Top_Holdings"], holdings_df, {"weight": "0.00%"})
        if not factor_df.empty:
            _apply_column_number_format(writer.sheets["Factor_Correlations"], factor_df, {"correlation": "0.00"})
        if not liquidity_df.empty:
            _apply_column_number_format(
                writer.sheets["Liquidity"], liquidity_df,
                {"weight": "0.00%", "days_to_liquidate": "0.0"},
            )
        if data.margin_ledger is not None and not data.margin_ledger.empty:
            # Every Margin_Ledger column is a dollar amount.
            _apply_column_number_format(
                writer.sheets["Margin_Ledger"], data.margin_ledger,
                {c: "$#,##0" for c in data.margin_ledger.columns}, has_index=True,
            )

        # Native embedded line chart for the equity curve, mirroring the PDF's chart instead of
        # leaving Excel with numbers only.
        daily_sheet = writer.sheets["Daily_Series"]
        n_rows = len(daily_series) + 1
        chart = LineChart()
        chart.title = "Growth of $1 (Cumulative Return)"
        chart.style = 2
        chart.y_axis.title = "Cumulative Return"
        chart.x_axis.title = "Date"
        chart.height, chart.width = 8, 18
        cats = Reference(daily_sheet, min_col=1, min_row=2, max_row=n_rows)
        for col_name in ("Net_Cum_Return", "Benchmark_Cum_Return"):
            col_idx = list(daily_series.columns).index(col_name) + 2  # +1 for index col, +1 for 1-based
            data_ref = Reference(daily_sheet, min_col=col_idx, min_row=1, max_row=n_rows)
            chart.add_data(data_ref, titles_from_data=True)
        chart.set_categories(cats)
        daily_sheet.add_chart(chart, "I2")

        # Color-scale conditional formatting on Monthly_Attribution, mirroring the PDF heatmap's
        # green/red logic (unstyled in Excel before this).
        if not monthly_attribution.empty:
            attr_sheet = writer.sheets["Monthly_Attribution"]
            n_data_rows = len(monthly_attribution)
            n_data_cols = len(monthly_attribution.columns)
            if n_data_rows > 0 and n_data_cols > 0:
                last_col_letter = get_column_letter(n_data_cols + 1)
                rule = ColorScaleRule(
                    start_type="min", start_color="FDE8E8",
                    mid_type="num", mid_value=0, mid_color="FFFFFF",
                    end_type="max", end_color="DEF7EC",
                )
                attr_sheet.conditional_formatting.add(f"B2:{last_col_letter}{n_data_rows + 1}", rule)

    return buf.getvalue()


def _apply_number_format(sheet, df: pd.DataFrame, formats: dict[str, str], value_column: str, key_column: str) -> None:
    """Row-oriented (Parameter/Value) sheet: applies a per-row number format keyed by the row's
    `key_column` label -- used for Run_Parameters, where every row shares one Value column."""
    value_idx = list(df.columns).index(value_column) + 1
    for row_i, key in enumerate(df[key_column], start=2):
        if key in formats:
            sheet.cell(row=row_i, column=value_idx).number_format = formats[key]


def _apply_column_number_format(sheet, df: pd.DataFrame, formats: dict[str, str], has_index: bool = False) -> None:
    """Column-oriented sheet: applies a number format to every cell in named columns."""
    offset = 2 if has_index else 1  # +1 for the index column openpyxl writes, +1 for 1-based
    for col_name, fmt in formats.items():
        if col_name not in df.columns:
            continue
        col_idx = list(df.columns).index(col_name) + offset
        for row_i in range(2, len(df) + 2):
            sheet.cell(row=row_i, column=col_idx).number_format = fmt
