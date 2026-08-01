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

from app.analytics.costs import CostModel
from app.analytics.tear_sheet_extras import (
    daily_contribution,
    monthly_returns_table,
    top_holdings,
    trailing_horizon_returns,
    ttm_dividend_yield,
)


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
    stats_table = Table(table_data, colWidths=[1.7 * inch, 0.75 * inch, 0.75 * inch])
    stats_table.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), NAVY),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 7.5),
            ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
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
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
            ("FONTSIZE", (0, 0), (-1, -1), 7.5),
            ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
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

    # Monthly returns heatmap and top holdings, side by side (65/35 split) rather than stacked
    # full-width one after another -- keeps a one-page fact sheet from running long/disjointed.
    heatmap_table = None
    monthly = monthly_returns_table(data.net_returns)
    if monthly:
        years = sorted(monthly.keys())
        heatmap_rows = [["Year", *MONTH_NAMES]]
        style_commands = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
            ("FONTSIZE", (0, 0), (-1, -1), 6.5),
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
        heatmap_table = Table(heatmap_rows, colWidths=[0.35 * inch] + [0.365 * inch] * 12)
        heatmap_table.setStyle(TableStyle(style_commands))

    holdings_table = None
    holdings = top_holdings(data.weights_history, n=10)
    if holdings:
        holdings_rows = [["Symbol", "Weight"]] + [[h["symbol"], _pct(h["weight"])] for h in holdings]
        holdings_table = Table(holdings_rows, colWidths=[1.2 * inch, 0.9 * inch])
        holdings_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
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

    if data.cost_totals and data.cost_totals.get("reg_t_maintenance_call_days") is not None and (
        data.margin_ledger is not None and not data.margin_ledger.empty
    ):
        ct = data.cost_totals
        margin_rows = [
            ["Total interest accrued", f"${ct.get('total_interest_accrued', 0.0):,.0f}"],
            ["Ending margin debit balance", f"${ct.get('ending_margin_debit_balance', 0.0):,.0f}"],
            ["Ending revolver balance", f"${ct.get('ending_revolver_balance', 0.0):,.0f}"],
            ["Margin call days", str(int(ct.get("margin_call_days", 0)))],
            ["Forced liquidation days", str(int(ct.get("forced_liquidation_days", 0)))],
            ["Total liquidated (forced)", f"${ct.get('total_liquidated_value', 0.0):,.0f}"],
            ["Revolver draws / paydowns", f"{int(ct.get('revolver_draw_events', 0))} / {int(ct.get('revolver_paydown_events', 0))}"],
        ]
        margin_table = Table([["Reg T Margin & Financing", ""]] + margin_rows, colWidths=[2.6 * inch, 1.4 * inch])
        margin_table.setStyle(
            TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
            ])
        )
        elements += [Spacer(1, 8), Paragraph("Margin & Financing (Reg T)", section_style), margin_table]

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
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
                    ("FONTSIZE", (0, 0), (-1, -1), 7),
                    ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_GRID),
                ])
            )
            note = "(most recent 15 shown)" if len(
                [e for e in data.margin_events if e.get("type") == "forced_liquidation"]
            ) > 15 else ""
            elements += [
                Spacer(1, 6),
                Paragraph(f"Forced Liquidation Events {note}", section_style),
                event_table,
            ]

    doc.build(elements)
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
        if data.margin_ledger is not None and not data.margin_ledger.empty:
            data.margin_ledger.to_excel(writer, sheet_name="Margin_Ledger")
        if data.margin_events:
            events_df = pd.DataFrame(data.margin_events)
            events_df.to_excel(writer, sheet_name="Margin_Events", index=False)

        # Reasonable column widths instead of openpyxl's cramped default.
        for sheet in writer.sheets.values():
            for col_cells in sheet.columns:
                length = max((len(str(c.value)) for c in col_cells if c.value is not None), default=10)
                sheet.column_dimensions[get_column_letter(col_cells[0].column)].width = min(max(length + 2, 10), 40)

    return buf.getvalue()
