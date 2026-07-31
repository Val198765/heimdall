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
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.analytics.tear_sheet_extras import (
    daily_contribution,
    monthly_returns_table,
    top_holdings,
    trailing_horizon_returns,
    ttm_dividend_yield,
)

NAVY_HEX = "#0A192F"
NAVY = colors.HexColor(NAVY_HEX)
LIGHT_GRID = colors.HexColor("#CBD5E0")
GREEN_BG = colors.HexColor("#DEF7EC")
RED_BG = colors.HexColor("#FDE8E8")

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


def _pct(v) -> str:
    return "-" if v is None or v != v else f"{v * 100:.2f}%"


def _num(v, digits: int = 2) -> str:
    return "-" if v is None or v != v else f"{v:.{digits}f}"


def _equity_curve_png(data: TearSheetData) -> bytes:
    net_equity = (1 + data.net_returns.fillna(0)).cumprod()
    bench_equity = (1 + data.benchmark_returns.fillna(0)).cumprod()
    fig, ax = plt.subplots(figsize=(7.2, 1.8))
    ax.plot(net_equity.index, net_equity.values, color=NAVY_HEX, linewidth=1.5, label=data.name)
    ax.plot(bench_equity.index, bench_equity.values, color="#7A8B99", linewidth=1.1, linestyle="--", label=data.benchmark_label)
    ax.grid(True, linestyle="--", alpha=0.3, color="#CBD5E0")
    ax.tick_params(labelsize=7)
    ax.legend(loc="upper left", fontsize=7, frameon=False)
    fig.tight_layout()
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    return buf.getvalue()


def render_pdf(data: TearSheetData) -> bytes:
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=letter, topMargin=0.4 * inch, bottomMargin=0.4 * inch,
        leftMargin=0.5 * inch, rightMargin=0.5 * inch,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("TSTitle", parent=styles["Title"], textColor=NAVY, fontSize=16)
    section_style = ParagraphStyle(
        "TSSection", parent=styles["Heading2"], textColor=colors.white, backColor=NAVY,
        fontSize=9, leading=14, spaceBefore=6, spaceAfter=4, borderPadding=3,
    )
    small = styles["Normal"]

    elements: list = [
        Paragraph(f"{data.name} — Tear Sheet", title_style),
        Paragraph(
            f"Benchmark: {data.benchmark_label} &nbsp;|&nbsp; Window: {data.start} to {data.end} "
            f"&nbsp;|&nbsp; Generated {date.today()}",
            small,
        ),
        Spacer(1, 8),
    ]

    # Ex-post stats (net) side by side with gross for a quick cost-drag comparison.
    metric_rows = [
        ("Sharpe", data.net_metrics.get("sharpe"), data.gross_metrics.get("sharpe")),
        ("Sortino", data.net_metrics.get("sortino"), data.gross_metrics.get("sortino")),
        ("Calmar", data.net_metrics.get("calmar"), data.gross_metrics.get("calmar")),
        ("Treynor Ratio", data.net_metrics.get("treynor_ratio"), data.gross_metrics.get("treynor_ratio")),
        ("Information Ratio", data.net_metrics.get("information_ratio"), data.gross_metrics.get("information_ratio")),
        ("Max Drawdown", _pct(data.net_metrics.get("max_drawdown")), _pct(data.gross_metrics.get("max_drawdown"))),
        ("Max DD Duration (days)", data.net_metrics.get("max_drawdown_duration_days"), data.gross_metrics.get("max_drawdown_duration_days")),
        ("Beta", data.net_metrics.get("beta"), data.gross_metrics.get("beta")),
        ("Jensen's Alpha (ann.)", _pct(data.net_metrics.get("jensens_alpha")), _pct(data.gross_metrics.get("jensens_alpha"))),
        ("M² Alpha", _pct(data.net_metrics.get("m2_alpha")), _pct(data.gross_metrics.get("m2_alpha"))),
    ]
    table_data = [["Metric", "Net", "Gross"]] + [
        [label, val if isinstance(val, str) else _num(val), gval if isinstance(gval, str) else _num(gval)]
        for label, val, gval in metric_rows
    ]
    stats_table = Table(table_data, colWidths=[2.6 * inch, 1.1 * inch, 1.1 * inch])
    stats_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), NAVY),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ])
    )
    elements += [Paragraph("Ex-Post Analytics", section_style), stats_table, Spacer(1, 8)]

    # Equity curve.
    png_bytes = _equity_curve_png(data)
    elements += [
        Paragraph("Growth of $1 vs Benchmark", section_style),
        Image(BytesIO(png_bytes), width=7.0 * inch, height=1.75 * inch),
        Spacer(1, 8),
    ]

    # Trailing horizons.
    net_equity = (1 + data.net_returns.fillna(0)).cumprod()
    horizons = trailing_horizon_returns(net_equity)
    horizon_order = ["1m", "3m", "6m", "ytd", "1y", "3y", "5y", "10y", "si"]
    horizon_labels = ["1M", "3M", "6M", "YTD", "1Y", "3Y (ann.)", "5Y (ann.)", "10Y (ann.)", "SI (ann.)"]
    horizon_table = Table(
        [horizon_labels, [_pct(horizons.get(k)) for k in horizon_order]],
        colWidths=[0.77 * inch] * 9,
    )
    horizon_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
            ("FONTSIZE", (0, 0), (-1, -1), 7.5),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
        ])
    )
    elements += [Paragraph("Trailing Performance Horizons", section_style), horizon_table, Spacer(1, 8)]

    # Monthly returns heatmap.
    monthly = monthly_returns_table(data.net_returns)
    if monthly:
        years = sorted(monthly.keys())
        heatmap_rows = [["Year", *MONTH_NAMES]]
        style_commands = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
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
        heatmap_table = Table(heatmap_rows, colWidths=[0.5 * inch] + [0.56 * inch] * 12)
        heatmap_table.setStyle(TableStyle(style_commands))
        elements += [Paragraph("Monthly Returns", section_style), heatmap_table, Spacer(1, 8)]

    # Top holdings.
    holdings = top_holdings(data.weights_history, n=10)
    if holdings:
        holdings_rows = [["Symbol", "Weight"]] + [[h["symbol"], _pct(h["weight"])] for h in holdings]
        holdings_table = Table(holdings_rows, colWidths=[1.5 * inch, 1.2 * inch])
        holdings_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
            ])
        )
        elements += [Paragraph("Top 10 Holdings (final weights)", section_style), holdings_table, Spacer(1, 8)]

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
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
            ])
        )
        elements += [Paragraph("Cost Waterfall", section_style), cost_table]

    doc.build(elements)
    return buf.getvalue()


def render_excel(data: TearSheetData) -> bytes:
    buf = BytesIO()
    net_equity = (1 + data.net_returns.fillna(0)).cumprod()
    gross_equity = (1 + data.gross_returns.fillna(0)).cumprod()
    bench_equity = (1 + data.benchmark_returns.fillna(0)).cumprod()

    run_params = pd.DataFrame(
        {
            "Parameter": ["Name", "Benchmark", "Start", "End", "Generated"],
            "Value": [data.name, data.benchmark_label, str(data.start), str(data.end), str(date.today())],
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

    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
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

        # Reasonable column widths instead of openpyxl's cramped default.
        for sheet in writer.sheets.values():
            for col_cells in sheet.columns:
                length = max((len(str(c.value)) for c in col_cells if c.value is not None), default=10)
                sheet.column_dimensions[get_column_letter(col_cells[0].column)].width = min(max(length + 2, 10), 40)

    return buf.getvalue()
