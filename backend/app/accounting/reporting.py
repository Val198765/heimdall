"""Exports for accounting backtest runs: CSV zip, Excel workbook and institutional PDF fact sheet."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone
from xml.sax.saxutils import escape as _xml_escape

import matplotlib
import numpy as np
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.accounting import run_store
from app.accounting.performance import monthly_returns_frame, ytd_from_monthly

matplotlib.use("Agg")

NAVY = colors.HexColor("#0B2545")
BLUE = colors.HexColor("#3987e5")
BENCH = colors.HexColor("#d95926")
GREEN = colors.HexColor("#18794e")
RED = colors.HexColor("#b42318")
GRAY = colors.HexColor("#555555")
LIGHT_GRAY = colors.HexColor("#eef1f5")
GRID = colors.HexColor("#d8dde5")
PALE_GREEN = colors.HexColor("#eaf6ef")
PALE_RED = colors.HexColor("#fdecea")
PALE_AMBER = colors.HexColor("#fff4e5")

MARGIN = 1.35 * cm
PAGE_W, PAGE_H = A4
CONTENT_W = PAGE_W - 2 * MARGIN
MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

COST_LABELS = {
    "commissions": "Commissions",
    "slippage": "Spread / slippage / impact",
    "trading_costs": "Trading costs",
    "interest_income": "Cash & parked-cash interest income",
    "interest_expense": "Margin / financing interest expense",
    "fx_pnl": "FX translation & conversion P&L",
    "fx_gain": "FX gain",
    "fx_loss": "FX loss",
    "dividends": "Dividend income (long)",
    "dividend_expense": "Short dividend expense",
    "short_borrow_expense": "Short borrow fees",
    "realized_gain": "Realized gain / loss",
    "unrealized_gain": "Unrealized gain / loss",
    "futures_mtm": "Futures variation margin (MTM)",
    "mer": "Management expense ratio (MER)",
}


def export_csv_zip(run_id: str) -> bytes:
    frames = run_store.export_frames(run_id)
    if not frames:
        raise KeyError(f"unknown run {run_id!r}")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, df in frames.items():
            csv = df.to_csv(index=False) if df is not None and not df.empty else ""
            zf.writestr(f"{run_id}_{name}.csv", csv)
    return buf.getvalue()


def export_excel(run_id: str) -> bytes:
    frames = run_store.export_frames(run_id)
    if not frames:
        raise KeyError(f"unknown run {run_id!r}")
    buf = io.BytesIO()
    sheet_names = {
        "summary": "Summary", "nav": "NAV", "returns": "Returns", "exposure": "Exposure",
        "holdings": "Daily Holdings", "cash_history": "Cash & Margin", "events": "Events",
        "fills": "Fills", "rejected": "Rejected", "ledger": "Ledger",
        "trial_balance": "Trial Balance", "benchmark": "Benchmark",
    }
    with pd.ExcelWriter(buf, engine="xlsxwriter") as writer:
        for name, df in frames.items():
            sheet = sheet_names.get(name, name[:31])
            out = df if df is not None and not df.empty else pd.DataFrame({"empty": []})
            out.to_excel(writer, sheet_name=sheet, index=False)
            ws = writer.sheets[sheet]
            ws.freeze_panes(1, 0)
            if len(out.columns) <= 40:
                for idx, col in enumerate(out.columns):
                    try:
                        width = min(36, max(12, len(str(col)) + 2))
                        ws.set_column(idx, idx, width)
                    except Exception:
                        pass
    return buf.getvalue()


# ---------------------------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------------------------
def _esc(value) -> str:
    return _xml_escape(str(value))


def _fmt(v, pct: bool = False, digits: int = 2, dash: str = "-") -> str:
    if v is None:
        return dash
    if isinstance(v, (float, np.floating)):
        if np.isnan(v) or np.isinf(v):
            return dash
    if isinstance(v, (int, float, np.integer, np.floating)):
        if pct:
            return f"{float(v) * 100:.{digits}f}%"
        return f"{float(v):,.{digits}f}"
    return str(v)


def _label(key: str) -> str:
    return COST_LABELS.get(key, key.replace("_", " ").capitalize())


# ---------------------------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------------------------
def _new_figure(width: float = 7.4, height: float = 2.7):
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 7.5,
        "axes.edgecolor": "#aab2bd",
        "axes.linewidth": 0.6,
        "axes.labelcolor": "#333333",
        "xtick.color": "#555555",
        "ytick.color": "#555555",
        "grid.color": "#dde2e8",
        "grid.linewidth": 0.5,
    })
    fig, ax = plt.subplots(figsize=(width, height), dpi=150)
    fig.patch.set_facecolor("white")
    return fig, ax


def _save_fig(fig) -> io.BytesIO:
    import matplotlib.pyplot as plt

    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor="white")
    plt.close(fig)
    buf.seek(0)
    return buf


def _nav_drawdown_chart(
    nav_rows: list[dict], benchmark_nav_rows: list[dict] | None = None
) -> io.BytesIO | None:
    if not nav_rows:
        return None
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    dates = pd.to_datetime([r["date"] for r in nav_rows])
    values = pd.Series([float(r["nav"]) for r in nav_rows], index=dates)
    fig, (ax, ax2) = plt.subplots(
        2, 1, figsize=(7.4, 3.55), dpi=150, gridspec_kw={"height_ratios": [2.35, 1.0]},
        sharex=True,
    )
    fig.patch.set_facecolor("white")
    ax.plot(dates, values, color="#3987e5", linewidth=1.5, label="Portfolio NAV")
    if benchmark_nav_rows:
        b_dates = pd.to_datetime([r["date"] for r in benchmark_nav_rows])
        b_vals = pd.Series([float(r["nav"]) for r in benchmark_nav_rows], index=b_dates)
        b_vals = b_vals.reindex(b_dates).sort_index()
        # Align to portfolio dates for a clean comparison line.
        aligned = b_vals.reindex(b_vals.index.union(dates)).ffill().reindex(dates)
        ax.plot(dates, aligned, color="#d95926", linewidth=1.2, linestyle="--", label="Benchmark (index)")
    ax.set_title("Growth of capital (base currency)", fontsize=8.5, loc="left", color="#1f2937")
    ax.grid(True, axis="y")
    ax.legend(loc="upper left", frameon=False, fontsize=7)
    ax.tick_params(labelsize=7)
    ax.tick_params(axis="x", labelbottom=False)

    cum_max = values.cummax()
    drawdown = values / cum_max - 1.0
    ax2.fill_between(dates, drawdown * 100.0, 0.0, color="#d9534f", alpha=0.35, linewidth=0)
    ax2.plot(dates, drawdown * 100.0, color="#b42318", linewidth=0.9)
    ax2.set_title("Drawdown (%)", fontsize=7.5, loc="left", color="#1f2937")
    ax2.grid(True, axis="y")
    ax2.tick_params(labelsize=6.5)
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    fig.tight_layout()
    return _save_fig(fig)


def _monthly_bar_chart(monthly: pd.DataFrame) -> io.BytesIO | None:
    if monthly.empty:
        return None
    rows = []
    for year in monthly.index:
        for month in range(1, 13):
            val = monthly.loc[year, month] if month in monthly.columns else np.nan
            if pd.notna(val):
                rows.append((f"{int(year)}-{month:02d}", float(val)))
    if not rows:
        return None
    labels = [r[0] for r in rows]
    vals = [r[1] * 100.0 for r in rows]
    fig, ax = _new_figure(7.4, 1.9)
    colors_bar = ["#3987e5" if v >= 0 else "#b42318" for v in vals]
    ax.bar(range(len(vals)), vals, color=colors_bar, width=0.72)
    ax.axhline(0.0, color="#6b7280", linewidth=0.6)
    step = max(1, len(labels) // 12)
    ax.set_xticks(range(0, len(labels), step))
    ax.set_xticklabels([labels[i] for i in range(0, len(labels), step)], rotation=45, ha="right", fontsize=6.5)
    ax.set_title("Monthly returns (%)", fontsize=8, loc="left", color="#1f2937")
    ax.grid(True, axis="y")
    fig.tight_layout()
    return _save_fig(fig)


def _exposure_chart(exposure_rows: list[dict]) -> io.BytesIO | None:
    if not exposure_rows:
        return None
    import matplotlib.dates as mdates

    df = pd.DataFrame(exposure_rows)
    if df.empty or "nav" not in df.columns:
        return None
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date")
    nav = pd.to_numeric(df["nav"], errors="coerce").replace(0, np.nan)
    fig, ax = _new_figure(7.4, 2.25)
    series = [
        ("Long securities", pd.to_numeric(df.get("securities", 0), errors="coerce") / nav * 100.0, "#3987e5", "-"),
        ("Short securities", pd.to_numeric(df.get("short_securities", 0), errors="coerce") / nav * 100.0, "#b42318", "-"),
        ("Futures notional", pd.to_numeric(df.get("futures_notional", 0), errors="coerce") / nav * 100.0, "#199e70", "-"),
        ("Cash (total incl. parked)", pd.to_numeric(df.get("cash", 0), errors="coerce") / nav * 100.0, "#9a6700", "-"),
    ]
    for label, values, color, style in series:
        if values.notna().any() and float(values.abs().max()) > 0:
            ax.plot(df["date"], values, color=color, linewidth=1.25, linestyle=style, label=label)
    ax.axhline(0.0, color="#9ca3af", linewidth=0.5)
    ax.set_title("Exposure & cash as % of NAV", fontsize=8, loc="left", color="#1f2937")
    ax.grid(True, axis="y")
    ax.legend(loc="upper left", frameon=False, fontsize=6.5, ncol=2)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax.tick_params(labelsize=6.5)
    fig.tight_layout()
    return _save_fig(fig)


# ---------------------------------------------------------------------------------------------
# PDF building blocks
# ---------------------------------------------------------------------------------------------
def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    small = ParagraphStyle(
        "HeimdallSmall", parent=base["BodyText"], fontName="Helvetica", fontSize=7.6,
        leading=9.6, textColor=colors.HexColor("#374151"),
    )
    tiny = ParagraphStyle(
        "HeimdallTiny", parent=small, fontSize=6.9, leading=8.5, textColor=GRAY,
    )
    body = ParagraphStyle(
        "HeimdallBody", parent=base["BodyText"], fontName="Helvetica", fontSize=8.4,
        leading=11.0, textColor=colors.HexColor("#111827"),
    )
    h1 = ParagraphStyle(
        "HeimdallH1", parent=base["Title"], fontName="Helvetica-Bold", fontSize=20,
        leading=23, textColor=NAVY, alignment=TA_LEFT, spaceAfter=1,
    )
    h2 = ParagraphStyle(
        "HeimdallH2", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=10.5,
        leading=13, textColor=NAVY, spaceBefore=8, spaceAfter=4,
    )
    brand = ParagraphStyle(
        "HeimdallBrand", parent=small, fontName="Helvetica-Bold", fontSize=7.5,
        leading=9, textColor=colors.HexColor("#64748b"), spaceAfter=2,
    )
    sub = ParagraphStyle(
        "HeimdallSub", parent=body, fontSize=9, leading=11.5, textColor=colors.HexColor("#374151"),
    )
    cell = ParagraphStyle("HeimdallCell", parent=small, fontSize=7.0, leading=8.4)
    cell_bold = ParagraphStyle("HeimdallCellBold", parent=cell, fontName="Helvetica-Bold")
    warn = ParagraphStyle(
        "HeimdallWarn", parent=small, fontName="Helvetica-Bold", fontSize=7.6,
        leading=9.5, textColor=colors.HexColor("#7c2d12"),
    )
    return {
        "small": small, "tiny": tiny, "body": body, "h1": h1, "h2": h2,
        "brand": brand, "sub": sub, "cell": cell, "cell_bold": cell_bold, "warn": warn,
    }


def _p(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(text, style)


def _cell_table(
    data: list[list],
    *,
    col_widths: list[float],
    header_rows: int = 1,
    right_cols: set[int] | None = None,
    font_size: float = 7.2,
    cell_colors: dict[tuple[int, int], colors.Color] | None = None,
) -> Table:
    t = Table(data, colWidths=col_widths, repeatRows=header_rows)
    style = [
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), font_size),
        ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#111827")),
        ("BACKGROUND", (0, 0), (-1, header_rows - 1), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, header_rows - 1), colors.white),
        ("FONTNAME", (0, 0), (-1, header_rows - 1), "Helvetica-Bold"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.6),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("LINEBELOW", (0, header_rows), (-1, -1), 0.25, GRID),
    ]
    for c in (right_cols or set()):
        style.append(("ALIGN", (c, header_rows), (c, -1), "RIGHT"))
    for (r, c), col in (cell_colors or {}).items():
        style.append(("BACKGROUND", (c, r), (c, r), col))
    t.setStyle(TableStyle(style))
    return t


def _kv_table(rows: list[tuple[str, str, str, str]], styles: dict) -> Table:
    """Two key/value pairs per row: (k1, v1, k2, v2), long values wrapped via Paragraph."""
    data = []
    for k1, v1, k2, v2 in rows:
        data.append([
            Paragraph(_esc(k1), styles["cell_bold"]),
            Paragraph(_esc(v1), styles["cell"]),
            Paragraph(_esc(k2), styles["cell_bold"]),
            Paragraph(_esc(v2), styles["cell"]),
        ])
    widths = [2.7 * cm, 6.0 * cm, 2.7 * cm, CONTENT_W - 2.7 * cm * 2 - 6.0 * cm]
    t = Table(data, colWidths=widths)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), LIGHT_GRAY),
        ("BACKGROUND", (2, 0), (2, -1), LIGHT_GRAY),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.8),
        ("LEFTPADDING", (0, 0), (-1, -1), 3.5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3.5),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, GRID),
        ("BOX", (0, 0), (-1, -1), 0.4, GRID),
    ]))
    return t


def _monthly_table(
    monthly: pd.DataFrame,
    styles: dict,
    *,
    title_prefix: str = "Monthly returns",
) -> list | None:
    if monthly.empty:
        return None
    years = [int(y) for y in monthly.index]
    ytd = ytd_from_monthly(monthly)
    header = [Paragraph(_esc("Month"), styles["cell_bold"])] + [
        Paragraph(_esc(str(y)), styles["cell_bold"]) for y in years
    ]
    rows = [header]
    colors_map: dict[tuple[int, int], colors.Color] = {}
    for month_idx, month_name in enumerate(MONTH_NAMES, start=1):
        row = [Paragraph(_esc(month_name), styles["cell"])]
        for y_i, year in enumerate(years):
            val = monthly.loc[year, month_idx] if month_idx in monthly.columns else np.nan
            if pd.isna(val):
                row.append(Paragraph("-", styles["cell"]))
            else:
                row.append(Paragraph(f"{float(val) * 100:+.2f}%", styles["cell"]))
                colors_map[(len(rows), y_i + 1)] = PALE_GREEN if float(val) >= 0 else PALE_RED
        rows.append(row)
    ytd_row = [Paragraph(_esc("YTD"), styles["cell_bold"])]
    for y_i, year in enumerate(years):
        val = ytd.get(year, np.nan)
        if pd.isna(val):
            ytd_row.append(Paragraph("-", styles["cell"]))
        else:
            ytd_row.append(Paragraph(f"{float(val) * 100:+.2f}%", styles["cell"]))
            colors_map[(len(rows), y_i + 1)] = PALE_GREEN if float(val) >= 0 else PALE_RED
    rows.append(ytd_row)
    ncols = len(years) + 1
    first_w = 1.55 * cm
    rest_w = (CONTENT_W - first_w) / max(1, ncols - 1)
    t = _cell_table(
        rows,
        col_widths=[first_w] + [rest_w] * (ncols - 1),
        right_cols=set(range(1, ncols)),
        font_size=7.0,
        cell_colors=colors_map,
    )
    t.setStyle(TableStyle([("FONTNAME", (0, len(rows) - 1), (-1, len(rows) - 1), "Helvetica-Bold")]))
    return [Paragraph(_esc(f"{title_prefix} (%)"), styles["h2"]), t]


def _footer(canvas, doc, run_id: str) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 6.6)
    canvas.setFillColor(colors.HexColor("#6b7280"))
    y = 0.58 * cm
    canvas.drawString(MARGIN, y, "Heimdall Portfolio Terminal  |  Strategy Fact Sheet  |  SIMULATED BACKTEST - NOT INVESTMENT ADVICE")
    canvas.drawRightString(PAGE_W - MARGIN, y, f"Run {run_id}  |  Page {doc.page}")
    canvas.setStrokeColor(GRID)
    canvas.setLineWidth(0.4)
    canvas.line(MARGIN, y + 0.32 * cm, PAGE_W - MARGIN, y + 0.32 * cm)
    canvas.restoreState()


def _returns_series(rows: list[dict]) -> pd.Series:
    if not rows:
        return pd.Series(dtype=float)
    dates = pd.to_datetime([r["date"] for r in rows])
    return pd.Series([float(r.get("return", 0.0)) for r in rows], index=dates, dtype=float)


def export_pdf_factsheet(run_id: str) -> bytes:
    run = run_store.get_run(run_id)
    if run is None:
        raise KeyError(f"unknown run {run_id!r}")
    frames = run_store.export_frames(run_id)
    summary = run.get("summary", {})
    result = run.get("result", {})
    req = run.get("request", {})
    settings = run.get("settings", {})
    diagnostics = result.get("diagnostics", {})
    benchmark = result.get("benchmark") or None
    styles = _styles()
    small, h2, h1 = styles["small"], styles["h2"], styles["h1"]

    nav_rows = result.get("nav", [])
    period = f"{nav_rows[0]['date']} to {nav_rows[-1]['date']}" if nav_rows else "-"
    universe = req.get("universe_index") or ", ".join(req.get("symbols") or []) or "-"
    if len(str(universe)) > 95:
        universe = str(universe)[:92] + "..."
    initial_capital = summary.get("initial_capital")
    if initial_capital is None and nav_rows:
        initial_capital = nav_rows[0].get("nav")
    bm_label = (
        f"{benchmark.get('name', '')} ({benchmark.get('symbol', '')})"
        if benchmark else "None (universe is not a point-in-time index)"
    )
    overrides = diagnostics.get("strategy_settings_overrides") or {}
    overrides_text = ", ".join(f"{k}={v}" for k, v in overrides.items()) if isinstance(overrides, dict) and overrides else "None"
    override_freq = (
        diagnostics.get("strategy_settings_overrides") or {}
    ).get("rebalance_frequency")
    rebalance_freq = (
        req.get("rebalance_frequency") or override_freq or settings.get("rebalance_frequency") or "-"
    )
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
        topMargin=1.15 * cm, bottomMargin=1.25 * cm,
        title=f"Heimdall Fact Sheet - {run.get('name', 'Strategy')}",
        author="Heimdall Portfolio Terminal",
        subject="Simulated strategy fact sheet",
    )
    story: list = []

    # ---- Cover / identification header ------------------------------------------------------
    story.append(_p("HEIMDALL PORTFOLIO TERMINAL", styles["brand"]))
    story.append(_p("Strategy Fact Sheet", h1))
    story.append(_p(_esc(run.get("name", "Unnamed Strategy")), styles["sub"]))
    story.append(Spacer(1, 4))
    banner = Table(
        [[Paragraph(
            "<b>SIMULATED BACKTEST - HYPOTHETICAL PERFORMANCE.</b> This report is generated from a "
            "historical simulation/backtest using modelled execution costs and accounting rules, "
            "not from actual trading. Simulated results are not indicative of future performance "
            "and are not investment, tax, legal or accounting advice.",
            styles["warn"],
        )]],
        colWidths=[CONTENT_W],
    )
    banner.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PALE_AMBER),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#e5a23a")),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(banner)
    story.append(Spacer(1, 7))
    story.append(_kv_table([
        ("Strategy / book", run.get("name", "-"), "Report kind", str(run.get("kind", "-")).title()),
        ("Run ID", run_id, "Generated", generated),
        ("Backtest period", period, "Base currency", run.get("base_currency") or "-"),
        ("Initial capital", _fmt(initial_capital), "Final NAV", _fmt(summary.get("final_nav"))),
        ("Universe", universe, "Rebalance frequency", str(rebalance_freq)),
        ("Benchmark", bm_label, "Settings overrides", overrides_text),
        ("Data source", "Norgate live (in-memory per run)", "Accounting basis", "Double-entry ledger, whole shares"),
    ], styles))
    story.append(Spacer(1, 4))
    story.append(_p(
        "All figures are in the base currency unless stated otherwise. Returns are net of modelled "
        "commissions, spread/slippage/impact, financing and other ledger costs; risk-free rate = 0% "
        "for Sharpe/Sortino and CAPM comparison metrics.",
        styles["tiny"],
    ))

    # ---- Performance summary ----------------------------------------------------------------
    story.append(_p("Performance summary", h2))
    bm_metrics = (benchmark or {}).get("metrics", {}) or {}
    comp = (benchmark or {}).get("comparison", {}) or {}
    perf_rows: list[list] = []
    if benchmark:
        perf_rows.append(["Metric", "Portfolio", "Benchmark", "Active"])
    else:
        perf_rows.append(["Metric", "Portfolio"])
    metric_defs = [
        ("Total return", "total_return", True, None),
        ("Annualized return", "annualized_return", True, comp.get("active_return_annualized")),
        ("Annualized volatility", "annualized_vol", True, None),
        ("Sharpe ratio", "sharpe", False, None),
        ("Sortino ratio", "sortino", False, None),
        ("Calmar ratio", "calmar", False, None),
        ("Omega ratio", "omega", False, None),
        ("Max drawdown", "max_drawdown", True, None),
        ("Max drawdown duration (days)", "max_drawdown_duration_days", False, None),
        ("Ulcer index", "ulcer_index", True, None),
        ("Historical VaR 95% (daily)", "historical_var_95", True, None),
        ("Historical CVaR 95% (daily)", "historical_cvar_95", True, None),
        ("Skewness (daily)", "skewness", False, None),
        ("Excess kurtosis (daily)", "kurtosis", False, None),
        ("Positive day rate", "positive_day_rate", True, None),
        ("Best day / worst day", None, None, None),
    ]
    for label, key, is_pct, active in metric_defs:
        if key is None:
            p_val = f"{_fmt(summary.get('best_day'), True)} / {_fmt(summary.get('worst_day'), True)}"
            if benchmark:
                b_val = f"{_fmt(bm_metrics.get('best_day'), True)} / {_fmt(bm_metrics.get('worst_day'), True)}"
                perf_rows.append([label, p_val, b_val, "-"])
            else:
                perf_rows.append([label, p_val])
            continue
        p_val = _fmt(summary.get(key), pct=is_pct)
        if benchmark:
            perf_rows.append([
                label, p_val, _fmt(bm_metrics.get(key), pct=is_pct),
                "-" if active is None else _fmt(active, pct=is_pct),
            ])
        else:
            perf_rows.append([label, p_val])
    if benchmark:
        pt = _cell_table(perf_rows, col_widths=[5.6 * cm, 3.8 * cm, 3.8 * cm, CONTENT_W - 13.2 * cm],
                         right_cols={1, 2, 3})
    else:
        pt = _cell_table(perf_rows, col_widths=[6.4 * cm, CONTENT_W - 6.4 * cm], right_cols={1})
    story.append(pt)

    if benchmark:
        story.append(Spacer(1, 5))
        story.append(_p("Portfolio vs benchmark - ex-post relative statistics", styles["h2"]))
        rel_rows = [
            ["Metric", "Value", "Metric", "Value"],
            ["Information ratio (IR)", _fmt(comp.get("information_ratio")),
             "Tracking error (ann.)", _fmt(comp.get("tracking_error"), True)],
            ["Active return (ann.)", _fmt(comp.get("active_return_annualized"), True),
             "Hit rate (active days)", _fmt(comp.get("hit_rate"), True)],
            ["Beta", _fmt(comp.get("beta")), "Jensen's alpha (ann.)", _fmt(comp.get("jensens_alpha"), True)],
            ["Appraisal ratio", _fmt(comp.get("appraisal_ratio")),
             "Treynor ratio", _fmt(comp.get("treynor_ratio"))],
            ["Up capture", _fmt(comp.get("up_capture")), "Down capture", _fmt(comp.get("down_capture"))],
            ["Correlation", _fmt(comp.get("correlation")), "R-squared", _fmt(comp.get("r_squared"))],
            ["M2 absolute", _fmt(comp.get("m2_absolute"), True), "M2 alpha", _fmt(comp.get("m2_alpha"), True)],
            ["Ulcer index", _fmt(comp.get("ulcer_index"), True), "Omega ratio", _fmt(comp.get("omega"))],
        ]
        story.append(_cell_table(rel_rows, col_widths=[4.7 * cm, 4.4 * cm, 4.7 * cm, CONTENT_W - 13.8 * cm],
                                 right_cols={1, 3}))

    # ---- Charts -----------------------------------------------------------------------------
    chart = _nav_drawdown_chart(nav_rows, (benchmark or {}).get("nav") if benchmark else None)
    if chart is not None:
        story.append(Spacer(1, 6))
        story.append(Image(chart, width=CONTENT_W, height=7.75 * cm))

    portfolio_returns = _returns_series(result.get("returns", []))
    monthly = monthly_returns_frame(portfolio_returns)
    bm_returns = _returns_series((benchmark or {}).get("returns", [])) if benchmark else pd.Series(dtype=float)
    bm_monthly = monthly_returns_frame(bm_returns) if benchmark else pd.DataFrame()
    monthly_chart = _monthly_bar_chart(monthly)
    if monthly_chart is not None:
        story.append(Spacer(1, 2))
        story.append(Image(monthly_chart, width=CONTENT_W, height=4.15 * cm))

    # ---- Monthly results --------------------------------------------------------------------
    monthly_tables: list = []
    monthly_story = _monthly_table(monthly, styles, title_prefix="Monthly portfolio returns")
    if monthly_story:
        monthly_tables.extend(monthly_story)
    if benchmark and not bm_monthly.empty:
        bm_monthly_story = _monthly_table(
            bm_monthly, styles, title_prefix="Monthly benchmark returns"
        )
        if bm_monthly_story:
            monthly_tables.extend([Spacer(1, 4), *bm_monthly_story])
    if monthly_tables:
        story.append(Spacer(1, 2))
        story.append(KeepTogether(monthly_tables))

    # ---- Exposure chart ---------------------------------------------------------------------
    exp_chart = _exposure_chart(result.get("exposure", []))
    if exp_chart is not None:
        story.append(Spacer(1, 4))
        story.append(Image(exp_chart, width=CONTENT_W, height=5.5 * cm))

    # ---- Composition as of final date -------------------------------------------------------
    holdings = frames.get("holdings")
    cash_df = frames.get("cash_history")
    if isinstance(holdings, pd.DataFrame) and not holdings.empty:
        last_date = holdings["date"].max()
        last = holdings[holdings["date"] == last_date].copy()
        last["abs_value"] = last["market_value_base"].abs()
        last = last.sort_values("abs_value", ascending=False)
        story.append(_p(f"Portfolio composition as of {last_date}", h2))
        # Composition summary by asset class / side
        comp_rows = [["Composition bucket", "Market value (base)", "Weight (% NAV)"]]
        final_nav = float(summary.get("final_nav") or 0.0)
        grouped = last.groupby(["asset_class", "side"])["market_value_base"].sum().reset_index()
        for r in grouped.to_dict("records"):
            mv = float(r["market_value_base"])
            signed_note = "short" if str(r["side"]).lower() == "short" else ""
            bucket = f"{str(r['asset_class']).title()} {signed_note}".strip()
            comp_rows.append([bucket, _fmt(mv), _fmt(mv / final_nav if final_nav else None, True)])
        if isinstance(cash_df, pd.DataFrame) and not cash_df.empty:
            last_cash = cash_df[cash_df["date"] == cash_df["date"].max()]
            cash_total = float(last_cash["operating_cash"].sum() + last_cash["parked_cash"].sum())
            cash_base = float(last_cash["total_base"].sum()) if "total_base" in last_cash else cash_total
            comp_rows.append(["Cash - total (incl. restricted)", _fmt(cash_base),
                              _fmt(cash_base / final_nav if final_nav else None, True)])
        story.append(_cell_table(comp_rows, col_widths=[7.5 * cm, 4.7 * cm, CONTENT_W - 12.2 * cm],
                                 right_cols={1, 2}))
        story.append(Spacer(1, 5))
        story.append(_p(f"Top holdings ({last_date})", styles["h2"]))
        top = last.head(15)
        rows = [["Symbol", "Asset", "Side", "Quantity", "CCY", "Price", "Weight", "Value (base)"]]
        for r in top.to_dict("records"):
            rows.append([
                _esc(r.get("symbol")), _esc(str(r.get("asset_class", "")).title()),
                _esc(str(r.get("side", "")).title()), _fmt(r.get("quantity"), digits=2),
                _esc(r.get("currency")), _fmt(r.get("price_local"), digits=2),
                _fmt(r.get("weight"), pct=True), _fmt(r.get("market_value_base")),
            ])
        story.append(_cell_table(
            rows, col_widths=[2.5 * cm, 1.7 * cm, 1.5 * cm, 2.2 * cm, 1.2 * cm, 2.0 * cm, 2.0 * cm, CONTENT_W - 13.1 * cm],
            right_cols={3, 5, 6, 7}, font_size=6.8,
        ))
        if len(last) > 15:
            story.append(_p(
                f"Showing top 15 of {len(last)} positions by absolute market value; the full daily "
                "holdings history is available in the accompanying CSV/Excel export.",
                styles["tiny"],
            ))

    # ---- Cash composition & definitions -----------------------------------------------------
    if isinstance(cash_df, pd.DataFrame) and not cash_df.empty:
        last_date = cash_df["date"].max()
        last_cash = cash_df[cash_df["date"] == last_date]
        story.append(Spacer(1, 4))
        story.append(_p(f"Cash composition by currency ({last_date})", h2))
        rows = [[
            "CCY", "Operating (total)", "Restricted collateral", "Unrestricted operating",
            "Parked (swept)", "Free / available", "Total cash", "Base value",
        ]]
        for r in last_cash.to_dict("records"):
            op = float(r.get("operating_cash", 0.0))
            parked = float(r.get("parked_cash", 0.0))
            restricted = float(r.get("restricted_cash", 0.0))
            rows.append([
                _esc(r.get("currency")), _fmt(op), _fmt(restricted), _fmt(op - restricted),
                _fmt(parked), _fmt(op - restricted + parked), _fmt(op + parked),
                _fmt(r.get("total_base")),
            ])
        available = CONTENT_W - 1.0 * cm
        widths = [1.0 * cm] + [available / 7] * 7
        story.append(_cell_table(rows, col_widths=widths, right_cols=set(range(1, 8)), font_size=6.4))
        story.append(_p(
            "<b>Definitions.</b> Operating (total) is the full <i>asset:cash</i> balance including "
            "the restricted short-collateral ring-fence; restricted collateral is set at "
            "short_collateral_ratio (default 102%) x short market value and is not spendable; "
            "unrestricted operating = operating - restricted; parked (swept) is free cash moved "
            "daily to <i>asset:parked_cash</i> earning policy rate minus spread (still liquid and "
            "disinvested before borrowing/converting); free / available = unrestricted operating + "
            "parked; total cash = operating + parked (includes restricted).",
            styles["tiny"],
        ))

    # ---- Costs & P&L attribution ------------------------------------------------------------
    costs = result.get("cost_totals", {}) or {}
    if costs:
        story.append(_p("Costs & P&L attribution", h2))
        cost_rows = [["Item", "Amount (base)"]]
        for k, v in costs.items():
            cost_rows.append([_label(str(k)), _fmt(v)])
        story.append(_cell_table(
            cost_rows, col_widths=[CONTENT_W - 4.6 * cm, 4.6 * cm], right_cols={1}
        ))

    # ---- Events summary ---------------------------------------------------------------------
    events = result.get("events", []) or []
    if events:
        counts: dict[str, int] = {}
        for e in events:
            key = str(e.get("event", "event"))
            counts[key] = counts.get(key, 0) + 1
        story.append(_p("Events, corporate actions & forced exits", h2))
        ev_rows = [["Event type", "Count"]] + [
            [k.replace("_", " "), str(v)] for k, v in sorted(counts.items())
        ]
        story.append(_cell_table(
            ev_rows, col_widths=[CONTENT_W - 3.0 * cm, 3.0 * cm], right_cols={1}, font_size=6.8
        ))

    # ---- Methodology, assumptions and disclaimer -------------------------------------------
    story.append(_p("Methodology & assumptions", h2))
    methodology = [
        "<b>Signal & data.</b> Strategy code runs on CAPITAL-adjusted OHLC history with point-in-time "
        "index membership; execution and accounting use raw prices, inferred split factors and "
        "entitlement-dated dividends from live Norgate data fetched in memory per run. No vendor "
        "market-data history is stored in the application or embedded in this report.",
        "<b>Execution & costs.</b> Whole-share equities / integer futures contracts at end-of-day "
        "auction proxy with modelled spread, slippage and market impact, commissions, ADV "
        "participation cap and residual-order handling; cash funding via FX conversion or margin "
        "borrowing where applicable.",
        "<b>Accounting.</b> Every fill, dividend, split, financing accrual, FX revaluation, "
        "variation margin, short collateral movement and corporate action is posted to a "
        "double-entry ledger in base currency. Shorts carry restricted collateral "
        "(short_collateral_ratio, default 102% of short market value), borrow fees and short "
        "dividends. Free operating cash is swept daily to parked cash unless disabled.",
        "<b>Index benchmark.</b> When the universe is a point-in-time index with a Norgate index "
        "series, the report compares against that index's price/total-return level aligned to the "
        "portfolio's NAV dates. Norgate provides index membership flags but not daily constituent "
        "weights, so benchmark comparison is index-level rather than weighted attribution.",
    ]
    for item in methodology:
        story.append(_p(item, small))
        story.append(Spacer(1, 2))
    disclaimer_box = Table(
        [[Paragraph(
            "<b>Important disclaimer.</b> This fact sheet is a simulated/hypothetical backtest prepared "
            "for research and evaluation purposes only. It does not represent the results of actual "
            "trading, does not constitute an offer, solicitation, investment, tax, legal or accounting "
            "advice, and does not reflect the impact of taxes or fees that may apply in a live account. "
            "Backtested performance is prepared with the benefit of hindsight, relies on modelled "
            "assumptions (including execution, liquidity, financing, FX, borrow, data and corporate-action "
            "assumptions) and may not be achievable in practice. Past or simulated performance is not "
            "indicative of future results. Norgate Data is a third-party data vendor; Norgate and its "
            "data are not affiliated with or endorsed by this application.",
            styles["tiny"],
        )]],
        colWidths=[CONTENT_W],
    )
    disclaimer_box.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
        ("BOX", (0, 0), (-1, -1), 0.5, GRID),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(Spacer(1, 4))
    story.append(KeepTogether([disclaimer_box]))

    doc.build(
        story,
        onFirstPage=lambda canvas, doc_: _footer(canvas, doc_, run_id),
        onLaterPages=lambda canvas, doc_: _footer(canvas, doc_, run_id),
    )
    return buf.getvalue()
