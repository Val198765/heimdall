"""Exports for accounting backtests: CSV zip, Excel workbook and institutional board report.

The PDF is structured as a formal strategy review document: executive summary, performance,
risk, calendar returns, portfolio composition, cash/collateral operations, costs and attribution,
methodology, key risks and disclosures.
"""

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
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.accounting import run_store
from app.accounting.performance import (
    compute_benchmark_comparison,
    compute_return_metrics,
    monthly_returns_frame,
    ytd_from_monthly,
)

matplotlib.use("Agg")

# Restrained institutional palette ---------------------------------------------------------
NAVY = colors.HexColor("#12304A")
NAVY_DARK = colors.HexColor("#0B2033")
SLATE = colors.HexColor("#3F5363")
MUTED = colors.HexColor("#6B7885")
RULE = colors.HexColor("#C9D2DB")
LIGHT_RULE = colors.HexColor("#E3E8EE")
BAND = colors.HexColor("#F4F6F8")
PALE = colors.HexColor("#FAFBFC")
ACCENT = colors.HexColor("#A68952")
WHITE = colors.white
BODY_TEXT = colors.HexColor("#1B2733")
POS_TEXT = colors.HexColor("#1D6B57")
NEG_TEXT = colors.HexColor("#9E3D3D")
POS_FILL = colors.HexColor("#EEF6F3")
NEG_FILL = colors.HexColor("#FBF0F0")
WARN_BG = colors.HexColor("#FBF7EE")
WARN_BORDER = colors.HexColor("#C8B27E")

# Matplotlib cannot consume reportlab Color objects; matching hex strings:
M_NAVY = "#12304A"
M_BLUE = "#2F6488"
M_GOLD = "#A68952"
M_RED = "#9E3D3D"
M_GREEN = "#1D6B57"
M_SLATE = "#5E7182"

MARGIN = 1.45 * cm
PAGE_W, PAGE_H = A4
CONTENT_W = PAGE_W - 2 * MARGIN
MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

COST_LABELS = {
    "commissions": "Commissions",
    "slippage": "Spread / slippage / market impact",
    "trading_costs": "Trading costs",
    "interest_income": "Cash and parked-cash interest income",
    "interest_expense": "Margin / financing interest expense",
    "fx_pnl": "FX translation and conversion P&L",
    "fx_gain": "FX gain",
    "fx_loss": "FX loss",
    "dividends": "Dividend income",
    "dividend_expense": "Short dividend expense",
    "short_borrow_expense": "Short borrow fees",
    "realized_gain": "Realized gain / loss",
    "unrealized_gain": "Unrealized gain / loss",
    "futures_mtm": "Futures variation margin (MTM)",
    "mer": "Management expense ratio (MER)",
}


# ---------------------------------------------------------------------------------------------
# CSV / Excel
# ---------------------------------------------------------------------------------------------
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
    import xlsxwriter

    buf = io.BytesIO()
    sheet_names = {
        "summary": "Summary", "nav": "NAV", "returns": "Returns", "exposure": "Exposure",
        "holdings": "Daily Holdings", "cash_history": "Cash & Margin", "events": "Events",
        "fills": "Fills", "rejected": "Rejected", "ledger": "Ledger",
        "trial_balance": "Trial Balance", "benchmark": "Benchmark",
    }
    workbook = xlsxwriter.Workbook(buf, {"in_memory": True, "constant_memory": False})
    header_fmt = workbook.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": "#12304A"})
    try:
        for name, df in frames.items():
            sheet = sheet_names.get(name, name[:31])
            ws = workbook.add_worksheet(sheet)
            ws.freeze_panes(1, 0)
            if df is None or df.empty:
                ws.write(0, 0, "empty", header_fmt)
                continue
            columns = [str(c) for c in df.columns]
            ws.write_row(0, 0, columns, header_fmt)
            for r_idx, row in enumerate(df.itertuples(index=False, name=None), start=1):
                values = []
                for v in row:
                    if v is None:
                        values.append(None)
                    elif isinstance(v, float) and np.isnan(v):
                        values.append(None)
                    elif isinstance(v, pd.Timestamp):
                        values.append(v.to_pydatetime().replace(tzinfo=None))
                    elif isinstance(v, (np.integer, np.floating, np.bool_)):
                        item = v.item()
                        values.append(None if isinstance(item, float) and np.isnan(item) else item)
                    else:
                        values.append(v)
                ws.write_row(r_idx, 0, values)
            if len(df.columns) <= 40:
                for idx, col in enumerate(columns):
                    width = min(36, max(12, len(col) + 2))
                    ws.set_column(idx, idx, width)
    finally:
        workbook.close()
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
            return f"{float(v) * 100:,.{digits}f}%"
        return f"{float(v):,.{digits}f}"
    return str(v)


def _ratio(v, digits: int = 2, dash: str = "-") -> str:
    if v is None:
        return dash
    try:
        f = float(v)
        if np.isnan(f) or np.isinf(f):
            return dash
        return f"{f:,.{digits}f}"
    except (TypeError, ValueError):
        return dash


def _signed_pct(v, digits: int = 2, dash: str = "-") -> str:
    if v is None:
        return dash
    try:
        f = float(v)
        if np.isnan(f) or np.isinf(f):
            return dash
        return f"{f * 100:+,.{digits}f}%"
    except (TypeError, ValueError):
        return dash


def _label(key: str) -> str:
    return COST_LABELS.get(key, key.replace("_", " ").capitalize())


def _returns_series(rows: list[dict]) -> pd.Series:
    if not rows:
        return pd.Series(dtype=float)
    dates = pd.to_datetime([r["date"] for r in rows])
    return pd.Series([float(r.get("return", 0.0)) for r in rows], index=dates, dtype=float)


# ---------------------------------------------------------------------------------------------
# Charts (matplotlib, muted institutional styling)
# ---------------------------------------------------------------------------------------------
def _apply_chart_style() -> None:
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 7.4,
        "axes.edgecolor": "#B8C2CC",
        "axes.linewidth": 0.6,
        "axes.labelcolor": "#34414D",
        "axes.titlecolor": "#12304A",
        "xtick.color": "#5B6875",
        "ytick.color": "#5B6875",
        "grid.color": "#E1E6EB",
        "grid.linewidth": 0.55,
        "legend.frameon": False,
    })


def _new_figure(width: float = 7.2, height: float = 2.6):
    import matplotlib.pyplot as plt

    _apply_chart_style()
    fig, ax = plt.subplots(figsize=(width, height), dpi=160)
    fig.patch.set_facecolor("white")
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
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
    _apply_chart_style()
    fig, (ax, ax2) = plt.subplots(
        2, 1, figsize=(7.2, 3.45), dpi=160,
        gridspec_kw={"height_ratios": [2.35, 1.0]}, sharex=True,
    )
    fig.patch.set_facecolor("white")
    for axis in (ax, ax2):
        for spine in ("top", "right"):
            axis.spines[spine].set_visible(False)
    ax.plot(dates, values, color=M_NAVY, linewidth=1.45, label="Strategy (net of modelled costs)")
    if benchmark_nav_rows:
        b_dates = pd.to_datetime([r["date"] for r in benchmark_nav_rows])
        b_vals = pd.Series([float(r["nav"]) for r in benchmark_nav_rows], index=b_dates).sort_index()
        aligned = b_vals.reindex(b_vals.index.union(dates)).ffill().reindex(dates)
        ax.plot(dates, aligned, color=M_GOLD, linewidth=1.15, linestyle="--", label="Benchmark")
    ax.set_title("Growth of Capital and Drawdown", fontsize=9, loc="left", color="#12304A")
    ax.grid(True, axis="y")
    ax.legend(loc="upper left", fontsize=6.9)
    ax.tick_params(labelsize=7)
    ax.tick_params(axis="x", labelbottom=False)

    cum_max = values.cummax()
    drawdown = values / cum_max - 1.0
    ax2.fill_between(dates, drawdown * 100.0, 0.0, color="#D7E1E9", linewidth=0)
    ax2.plot(dates, drawdown * 100.0, color=M_RED, linewidth=0.9)
    ax2.set_title("Drawdown (%)", fontsize=7.4, loc="left", color="#12304A")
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
    fig, ax = _new_figure(7.2, 1.85)
    bar_colors = [M_NAVY if v >= 0 else M_RED for v in vals]
    ax.bar(range(len(vals)), vals, color=bar_colors, width=0.68)
    ax.axhline(0.0, color="#66727F", linewidth=0.6)
    step = max(1, len(labels) // 12)
    ax.set_xticks(range(0, len(labels), step))
    ax.set_xticklabels([labels[i] for i in range(0, len(labels), step)], rotation=45, ha="right", fontsize=6.5)
    ax.set_title("Monthly Net Returns (%)", fontsize=8.2, loc="left")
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
    fig, ax = _new_figure(7.2, 2.15)
    series = [
        ("Long securities", pd.to_numeric(df.get("securities", 0), errors="coerce") / nav * 100.0, M_NAVY),
        ("Short securities", pd.to_numeric(df.get("short_securities", 0), errors="coerce") / nav * 100.0, M_RED),
        ("Futures notional", pd.to_numeric(df.get("futures_notional", 0), errors="coerce") / nav * 100.0, M_GREEN),
        ("Cash and margin", pd.to_numeric(df.get("cash", 0), errors="coerce") / nav * 100.0, M_GOLD),
    ]
    for label, values, color in series:
        if values.notna().any() and float(values.abs().max()) > 0:
            ax.plot(df["date"], values, color=color, linewidth=1.15, label=label)
    ax.axhline(0.0, color="#8B97A3", linewidth=0.5)
    ax.set_title("Exposure and Cash as Percentage of NAV", fontsize=8.2, loc="left")
    ax.grid(True, axis="y")
    ax.legend(loc="upper left", fontsize=6.4, ncol=2)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax.tick_params(labelsize=6.5)
    fig.tight_layout()
    return _save_fig(fig)


def _allocation_chart(allocation_rows: list[tuple[str, float]]) -> io.BytesIO | None:
    rows = [(label, value) for label, value in allocation_rows if abs(value) > 1e-9]
    if not rows:
        return None
    labels = [r[0] for r in rows][::-1]
    values = [r[1] for r in rows][::-1]
    fig, ax = _new_figure(7.2, max(1.5, 0.38 * len(rows) + 0.8))
    bar_colors = [M_RED if v < 0 else (M_GOLD if "Cash" in lab else M_NAVY) for lab, v in zip(labels, values)]
    ax.barh(range(len(values)), values, color=bar_colors, height=0.55)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels, fontsize=7)
    ax.axvline(0.0, color="#7A8794", linewidth=0.6)
    ax.set_xlabel("% of NAV", fontsize=7)
    ax.set_title("Allocation as Percentage of NAV", fontsize=8.2, loc="left")
    ax.grid(True, axis="x")
    ax.tick_params(labelsize=6.8)
    fig.tight_layout()
    return _save_fig(fig)


# ---------------------------------------------------------------------------------------------
# PDF building blocks
# ---------------------------------------------------------------------------------------------
def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    body = ParagraphStyle(
        "HBody", parent=base["BodyText"], fontName="Helvetica", fontSize=8.6,
        leading=11.4, textColor=BODY_TEXT, spaceAfter=4,
    )
    small = ParagraphStyle(
        "HSmall", parent=body, fontSize=7.6, leading=9.7, textColor=SLATE, spaceAfter=2,
    )
    tiny = ParagraphStyle(
        "HTiny", parent=small, fontSize=6.9, leading=8.6, textColor=MUTED, spaceAfter=1,
    )
    title = ParagraphStyle(
        "HTitle", parent=base["Title"], fontName="Times-Bold", fontSize=23,
        leading=27, textColor=NAVY_DARK, alignment=TA_LEFT, spaceAfter=2,
    )
    subtitle = ParagraphStyle(
        "HSubtitle", parent=base["BodyText"], fontName="Helvetica", fontSize=10.2,
        leading=13, textColor=SLATE, spaceAfter=6,
    )
    h2 = ParagraphStyle(
        "HH2", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=11.2,
        leading=14, textColor=NAVY_DARK, spaceBefore=9, spaceAfter=5,
    )
    h3 = ParagraphStyle(
        "HH3", parent=base["Heading3"], fontName="Helvetica-Bold", fontSize=8.9,
        leading=11.2, textColor=NAVY, spaceBefore=5, spaceAfter=2.5,
    )
    brand = ParagraphStyle(
        "HBrand", parent=small, fontName="Helvetica-Bold", fontSize=7.1,
        leading=8.8, textColor=NAVY, spaceAfter=1,
    )
    kicker = ParagraphStyle(
        "HKicker", parent=small, fontName="Helvetica-Bold", fontSize=7.3,
        leading=9.3, textColor=ACCENT, spaceAfter=2,
    )
    cell = ParagraphStyle("HCell", parent=small, fontSize=7.1, leading=8.7, spaceAfter=0)
    cell_bold = ParagraphStyle("HCellBold", parent=cell, fontName="Helvetica-Bold")
    cell_white = ParagraphStyle("HCellWhite", parent=cell, fontName="Helvetica-Bold", textColor=WHITE)
    note = ParagraphStyle(
        "HNote", parent=small, fontSize=7.6, leading=10.0, textColor=SLATE,
        leftIndent=7, borderPadding=6, backColor=WARN_BG, borderColor=WARN_BORDER,
        borderWidth=0.5, spaceBefore=4, spaceAfter=4,
    )
    return {
        "body": body, "small": small, "tiny": tiny, "title": title, "subtitle": subtitle,
        "h2": h2, "h3": h3, "brand": brand, "kicker": kicker, "cell": cell,
        "cell_bold": cell_bold, "cell_white": cell_white, "note": note,
    }


def _p(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(text, style)


def _section_heading(number: str, title: str, styles: dict) -> Table:
    """Numbered section heading with a thin navy rule underneath (institutional style)."""
    label = f"{number} &nbsp;&nbsp; {_esc(title)}"
    t = Table(
        [[Paragraph(label, styles["h2"])]],
        colWidths=[CONTENT_W],
    )
    t.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("LINEBELOW", (0, 0), (-1, -1), 0.8, NAVY),
    ]))
    return t


def _data_table(
    rows: list[list],
    *,
    col_widths: list[float],
    right_cols: set[int] | None = None,
    header_rows: int = 1,
    font_size: float = 7.15,
    row_fills: dict[int, colors.Color] | None = None,
    bold_rows: set[int] | None = None,
    header_fill: colors.Color = NAVY,
) -> Table:
    t = Table(rows, colWidths=col_widths, repeatRows=header_rows)
    style = [
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), font_size),
        ("TEXTCOLOR", (0, 0), (-1, -1), BODY_TEXT),
        ("BACKGROUND", (0, 0), (-1, header_rows - 1), header_fill),
        ("TEXTCOLOR", (0, 0), (-1, header_rows - 1), WHITE),
        ("FONTNAME", (0, 0), (-1, header_rows - 1), "Helvetica-Bold"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.4),
        ("LEFTPADDING", (0, 0), (-1, -1), 3.6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3.6),
        ("LINEBELOW", (0, header_rows), (-1, -1), 0.3, LIGHT_RULE),
    ]
    for c in (right_cols or set()):
        style.append(("ALIGN", (c, header_rows), (c, -1), "RIGHT"))
    for r_idx, fill in (row_fills or {}).items():
        style.append(("BACKGROUND", (0, r_idx), (-1, r_idx), fill))
    for r_idx in (bold_rows or set()):
        style.append(("FONTNAME", (0, r_idx), (-1, r_idx), "Helvetica-Bold"))
    t.setStyle(TableStyle(style))
    return t


def _kv_table(rows: list[tuple[str, str, str, str]], styles: dict) -> Table:
    """Four-column key/value block: (label, value, label, value)."""
    data = []
    for k1, v1, k2, v2 in rows:
        data.append([
            Paragraph(_esc(k1), styles["cell_bold"]),
            Paragraph(_esc(v1), styles["cell"]),
            Paragraph(_esc(k2), styles["cell_bold"]),
            Paragraph(_esc(v2), styles["cell"]),
        ])
    widths = [2.55 * cm, 6.25 * cm, 2.55 * cm, CONTENT_W - 2.55 * cm * 2 - 6.25 * cm]
    t = Table(data, colWidths=widths)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), BAND),
        ("BACKGROUND", (2, 0), (2, -1), BAND),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.8),
        ("LEFTPADDING", (0, 0), (-1, -1), 3.6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3.6),
        ("LINEBELOW", (0, 0), (-1, -1), 0.3, LIGHT_RULE),
        ("BOX", (0, 0), (-1, -1), 0.35, RULE),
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
    header = [Paragraph(_esc("Month"), styles["cell_white"])] + [
        Paragraph(_esc(str(y)), styles["cell_white"]) for y in years
    ]
    rows = [header]
    row_fills: dict[int, colors.Color] = {}
    for month_idx, month_name in enumerate(MONTH_NAMES, start=1):
        row: list = [Paragraph(_esc(month_name), styles["cell"])]
        for year in years:
            val = monthly.loc[year, month_idx] if month_idx in monthly.columns else np.nan
            if pd.isna(val):
                row.append(Paragraph("-", styles["cell"]))
            else:
                text = f"{float(val) * 100:+.2f}%"
                row.append(Paragraph(text, styles["cell"]))
        rows.append(row)
    ytd_row: list = [Paragraph(_esc("YTD"), styles["cell_bold"])]
    for year in years:
        val = ytd.get(year, np.nan)
        if pd.isna(val):
            ytd_row.append(Paragraph("-", styles["cell_bold"]))
        else:
            ytd_row.append(Paragraph(f"{float(val) * 100:+.2f}%", styles["cell_bold"]))
    rows.append(ytd_row)
    row_fills[len(rows) - 1] = BAND
    ncols = len(years) + 1
    first_w = 1.55 * cm
    rest_w = (CONTENT_W - first_w) / max(1, ncols - 1)
    t = _data_table(
        rows,
        col_widths=[first_w] + [rest_w] * (ncols - 1),
        right_cols=set(range(1, ncols)),
        font_size=7.0,
        row_fills=row_fills,
        bold_rows={len(rows) - 1},
    )
    return [Paragraph(_esc(f"{title_prefix} (%)"), styles["h3"]), t]


# ---------------------------------------------------------------------------------------------
# Analytics helpers for report sections
# ---------------------------------------------------------------------------------------------
def _period_returns(
    portfolio_returns: pd.Series, benchmark_returns: pd.Series | None
) -> list[tuple[str, float | None, float | None, float | None]]:
    def cum(r: pd.Series, n: int | None = None, ytd: bool = False) -> float | None:
        s = r.dropna()
        if s.empty:
            return None
        if ytd:
            if not isinstance(s.index, pd.DatetimeIndex):
                return None
            year = s.index.max().year
            s = s[s.index.year == year]
            if s.empty:
                return None
        elif n is not None:
            if len(s) < n:
                return None
            s = s.tail(n)
        return float((1.0 + s).prod() - 1.0)

    periods = [
        ("1 Month", 21, False),
        ("3 Months", 63, False),
        ("6 Months", 126, False),
        ("1 Year", 252, False),
        ("Year to Date", None, True),
        ("Since Inception", None, False),
    ]
    out = []
    bm = benchmark_returns if benchmark_returns is not None else pd.Series(dtype=float)
    for label, n, ytd_flag in periods:
        p = cum(portfolio_returns, n, ytd_flag)
        b = cum(bm, n, ytd_flag) if not bm.empty else None
        active = (p - b) if p is not None and b is not None else None
        out.append((label, p, b, active))
    return out


def _annual_returns(monthly: pd.DataFrame) -> list[tuple[int, float]]:
    if monthly.empty:
        return []
    ytd = ytd_from_monthly(monthly)
    return [(int(y), float(ytd.loc[y])) for y in monthly.index if pd.notna(ytd.loc[y])]


def _concentration_stats(
    last_holdings: pd.DataFrame | None, final_nav: float
) -> dict[str, float | int | None]:
    if last_holdings is None or last_holdings.empty or final_nav <= 0:
        return {}
    frame = last_holdings.copy()
    frame["abs_value"] = frame["market_value_base"].abs()
    total_abs = float(frame["abs_value"].sum())
    top10 = float(frame.sort_values("abs_value", ascending=False).head(10)["abs_value"].sum())
    return {
        "positions": int(len(frame)),
        "long_positions": int((frame["side"].astype(str).str.lower() == "long").sum()),
        "short_positions": int((frame["side"].astype(str).str.lower() == "short").sum()),
        "top10_pct_gross": top10 / total_abs if total_abs > 0 else None,
        "largest_position_pct_nav": float(frame["abs_value"].max() / final_nav) if final_nav else None,
    }


# ---------------------------------------------------------------------------------------------
# Page furniture
# ---------------------------------------------------------------------------------------------
def _draw_header_footer(canvas, doc, special: str, run_id: str) -> None:
    canvas.saveState()
    page = doc.page
    if page > 1:
        canvas.setFillColor(NAVY)
        canvas.setFont("Helvetica-Bold", 7.2)
        canvas.drawString(MARGIN, PAGE_H - 0.92 * cm, "HEIMDALL PORTFOLIO TERMINAL")
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 7.0)
        canvas.drawRightString(PAGE_W - MARGIN, PAGE_H - 0.92 * cm, special[:72])
        canvas.setStrokeColor(NAVY)
        canvas.setLineWidth(0.5)
        canvas.line(MARGIN, PAGE_H - 1.08 * cm, PAGE_W - MARGIN, PAGE_H - 1.08 * cm)
    y = 0.62 * cm
    canvas.setStrokeColor(RULE)
    canvas.setLineWidth(0.35)
    canvas.line(MARGIN, y + 0.33 * cm, PAGE_W - MARGIN, y + 0.33 * cm)
    canvas.setFont("Helvetica", 6.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(MARGIN, y, "Confidential - for discussion purposes only. Simulated / hypothetical performance - not actual results.")
    canvas.drawRightString(PAGE_W - MARGIN, y, f"Run {run_id}  |  Page {page}")
    canvas.restoreState()


# ---------------------------------------------------------------------------------------------
# PDF report
# ---------------------------------------------------------------------------------------------
def export_pdf_factsheet(run_id: str) -> bytes:
    run = run_store.get_run(run_id)
    if run is None:
        raise KeyError(f"unknown run {run_id!r}")
    frames = run_store.export_frames(run_id)
    summary = run.get("summary", {}) or {}
    result = run.get("result", {}) or {}
    req = run.get("request", {}) or {}
    settings = run.get("settings", {}) or {}
    diagnostics = result.get("diagnostics", {}) or {}
    benchmark = result.get("benchmark") or None
    styles = _styles()

    # ---- Core inputs ---------------------------------------------------------------------
    nav_rows = result.get("nav", []) or []
    portfolio_returns = _returns_series(result.get("returns", []) or [])
    bm_returns = _returns_series((benchmark or {}).get("returns", []) or []) if benchmark else pd.Series(dtype=float)
    if benchmark and not bm_returns.empty:
        bm_metrics = benchmark.get("metrics") or compute_return_metrics(bm_returns)
        if benchmark.get("comparison"):
            comp = benchmark.get("comparison") or {}
        else:
            comp = compute_benchmark_comparison(portfolio_returns, bm_returns)
    else:
        bm_metrics = {}
        comp = {}
    monthly = monthly_returns_frame(portfolio_returns)
    bm_monthly = monthly_returns_frame(bm_returns) if not bm_returns.empty else pd.DataFrame()

    period = f"{nav_rows[0]['date']} to {nav_rows[-1]['date']}" if nav_rows else "-"
    universe = req.get("universe_index") or ", ".join(req.get("symbols") or []) or "-"
    if len(str(universe)) > 130:
        universe = str(universe)[:127] + "..."
    bm_label = (
        f"{benchmark.get('name', 'Benchmark')} ({benchmark.get('symbol', '')})"
        if benchmark else "None (fixed-symbol universe)"
    )
    override_freq = (diagnostics.get("strategy_settings_overrides") or {}).get("rebalance_frequency")
    rebalance_freq = str(
        req.get("rebalance_frequency") or override_freq or settings.get("rebalance_frequency") or "-"
    ).title()
    overrides = diagnostics.get("strategy_settings_overrides") or {}
    overrides_text = (
        ", ".join(f"{k}={v}" for k, v in overrides.items())
        if isinstance(overrides, dict) and overrides else "None"
    )
    generated = datetime.now(timezone.utc).strftime("%d %B %Y, %H:%M UTC")
    initial_capital = settings.get("aum") or summary.get("initial_capital")
    final_nav = summary.get("final_nav")
    base_ccy = run.get("base_currency") or settings.get("base_currency") or "-"
    strategy_name = run.get("name", "Unnamed Strategy")
    kind = str(run.get("kind", "backtest")).title()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
        topMargin=1.5 * cm, bottomMargin=1.35 * cm,
        title=f"Heimdall Strategy Review - {strategy_name}",
        author="Heimdall Portfolio Terminal",
        subject="Simulated strategy review - institutional format",
    )
    story: list = []

    # =====================================================================================
    # PAGE 1 - COVER + EXECUTIVE SUMMARY
    # =====================================================================================
    story.append(_p("HEIMDALL PORTFOLIO TERMINAL", styles["brand"]))
    story.append(Spacer(1, 5))
    story.append(_p("INSTITUTIONAL STRATEGY REVIEW", styles["kicker"]))
    story.append(_p(_esc(strategy_name), styles["title"]))
    story.append(_p("Proposed Strategy - Investment Committee / Board of Directors Review", styles["subtitle"]))
    story.append(_data_table(
        [[Paragraph("<b>SIMULATED / HYPOTHETICAL PERFORMANCE</b>", styles["cell_white"]),
          Paragraph(
              "This document is a simulated backtest prepared for discussion purposes only. It does not represent "
              "actual trading results and is not an offer or solicitation. See Important Information on the final page.",
              styles["cell_white"])]],
        col_widths=[4.2 * cm, CONTENT_W - 4.2 * cm],
        header_rows=0,
        font_size=7.0,
    ))
    # Style the disclaimer table manually after creation.
    story[-1].setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, -1), WHITE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(Spacer(1, 9))
    story.append(_section_heading("1", "Executive Summary", styles))
    story.append(Spacer(1, 3))
    story.append(_kv_table([
        ("Prepared for", "Board of Directors / Investment Committee", "Prepared by", "Heimdall Portfolio Terminal - Strategy Research"),
        ("Report date", generated, "Document type", f"Strategy review ({kind}, simulated)"),
        ("Run identifier", run_id, "Backtest period", period),
        ("Universe / mandate", str(universe), "Reference benchmark", bm_label),
        ("Base currency", str(base_ccy), "Rebalance frequency", rebalance_freq),
        ("Initial capital / AUM", _fmt(initial_capital), "Final NAV", _fmt(final_nav)),
        ("Data source", "Norgate Data (live per run, in memory)", "Accounting basis", "Double-entry ledger; whole shares / integer futures"),
        ("Strategy settings overrides", overrides_text, "Report status", "Simulated / hypothetical"),
    ], styles))
    story.append(Spacer(1, 7))

    # Executive narrative - factual, measured, institutional tone.
    ccy = str(base_ccy)
    total_ret = summary.get("total_return")
    ann_ret = summary.get("annualized_return")
    ann_vol = summary.get("annualized_vol")
    sharpe = summary.get("sharpe")
    max_dd = summary.get("max_drawdown")
    bm_total = bm_metrics.get("total_return")
    bm_ann = bm_metrics.get("annualized_return")
    bm_vol = bm_metrics.get("annualized_vol")
    bm_dd = bm_metrics.get("max_drawdown")
    ir = comp.get("information_ratio")
    te = comp.get("tracking_error")
    active_ann = comp.get("active_return_annualized")
    beta = comp.get("beta")
    alpha = comp.get("jensens_alpha")

    objective_text = (
        f"This paper proposes the <b>{_esc(strategy_name)}</b> strategy for review by the Board of Directors and "
        f"Investment Committee. The mandate is evaluated over the backtest period {period} on the "
        f"<b>{_esc(str(universe))}</b> universe, with {_esc(bm_label)} as the reference benchmark where applicable. "
        "Performance, risk, portfolio composition and accounting results in this report are generated by a "
        "rules-based simulation using Heimdall Portfolio Terminal's double-entry accounting engine and Norgate Data. "
        "They are hypothetical, are net of modelled trading, financing and operating costs, and do not represent "
        "the results of an actual account."
    )
    story.append(_p(objective_text, styles["body"]))
    if benchmark:
        performance_text = (
            f"Over the review period the strategy produced a cumulative return of <b>{_fmt(total_ret, pct=True)}</b> "
            f"(annualized {_fmt(ann_ret, pct=True)}; annualized volatility {_fmt(ann_vol, pct=True)}), compared with "
            f"<b>{_fmt(bm_total, pct=True)}</b> cumulative (annualized {_fmt(bm_ann, pct=True)}; volatility "
            f"{_fmt(bm_vol, pct=True)}) for the benchmark. Active return was {_fmt(active_ann, pct=True)} annualized "
            f"with tracking error of {_fmt(te, pct=True)} and an information ratio of {_ratio(ir)}. Beta was "
            f"{_ratio(beta)} and annualized Jensen's alpha was {_fmt(alpha, pct=True)}. The strategy's maximum "
            f"drawdown was {_fmt(max_dd, pct=True)} versus {_fmt(bm_dd, pct=True)} for the benchmark."
        )
    else:
        performance_text = (
            f"Over the review period the strategy produced a cumulative return of <b>{_fmt(total_ret, pct=True)}</b> "
            f"(annualized {_fmt(ann_ret, pct=True)}; annualized volatility {_fmt(ann_vol, pct=True)}) with a Sharpe "
            f"ratio of {_ratio(sharpe)} and maximum drawdown of {_fmt(max_dd, pct=True)}. No point-in-time index "
            "benchmark was attached because the run did not use an index universe; the performance comparison section "
            "therefore reports absolute strategy statistics only."
        )
    story.append(_p(performance_text, styles["body"]))
    story.append(_p(
        "The remainder of this document sets out detailed performance and risk statistics, calendar-period returns, "
        "portfolio composition and exposure, cash and collateral operations, cost attribution, methodology, key risks "
        "and governance disclosures. The Board is invited to consider the proposal in light of those limitations.",
        styles["body"],
    ))
    story.append(Spacer(1, 4))

    # Key metrics snapshot table on cover
    story.append(_p("Key Performance and Risk Indicators", styles["h3"]))
    if benchmark:
        kpi_rows = [["Indicator", "Strategy", "Benchmark", "Active"]]
        kpi_defs = [
            ("Cumulative return", total_ret, bm_total, None, True),
            ("Annualized return", ann_ret, bm_ann, active_ann, True),
            ("Annualized volatility", ann_vol, bm_vol, None, True),
            ("Sharpe ratio", sharpe, bm_metrics.get("sharpe"), None, False),
            ("Information ratio", ir, None, None, False),
            ("Maximum drawdown", max_dd, bm_dd, None, True),
        ]
        for label, p_val, b_val, a_val, is_pct in kpi_defs:
            if label == "Information ratio":
                kpi_rows.append([label, _ratio(p_val), "-", "-"])
            else:
                kpi_rows.append([
                    label,
                    _fmt(p_val, pct=is_pct) if is_pct else _ratio(p_val),
                    _fmt(b_val, pct=is_pct) if is_pct else _ratio(b_val),
                    ("-" if a_val is None else (_fmt(a_val, pct=is_pct) if is_pct else _ratio(a_val))),
                ])
        story.append(_data_table(
            kpi_rows, col_widths=[5.4 * cm, 4.0 * cm, 4.0 * cm, CONTENT_W - 13.4 * cm],
            right_cols={1, 2, 3}, bold_rows={1, 2, 6},
        ))
    else:
        kpi_rows = [["Indicator", "Strategy"]]
        for label, val, is_pct in [
            ("Cumulative return", total_ret, True), ("Annualized return", ann_ret, True),
            ("Annualized volatility", ann_vol, True), ("Sharpe ratio", sharpe, False),
            ("Maximum drawdown", max_dd, True),
        ]:
            kpi_rows.append([label, _fmt(val, pct=is_pct) if is_pct else _ratio(val)])
        story.append(_data_table(
            kpi_rows, col_widths=[7.0 * cm, CONTENT_W - 7.0 * cm], right_cols={1},
        ))
    story.append(Spacer(1, 6))
    story.append(_p(
        "<b>Contents:</b> 1 Executive Summary &nbsp;|&nbsp; 2 Performance Review &nbsp;|&nbsp; "
        "3 Calendar and Monthly Returns &nbsp;|&nbsp; 4 Portfolio Composition and Exposure &nbsp;|&nbsp; "
        "5 Cash, Collateral and Operations &nbsp;|&nbsp; 6 Costs and Attribution &nbsp;|&nbsp; "
        "7 Methodology, Risks and Governance &nbsp;|&nbsp; 8 Important Information",
        styles["tiny"],
    ))
    story.append(_p(
        "All figures are stated in the base currency unless otherwise indicated. Returns are net of modelled "
        "commissions, bid/offer spread, slippage and market impact, financing costs, management fees where applied, "
        "and other ledger expenses. Risk-free rate is set to 0% for Sharpe/Sortino and CAPM comparison metrics.",
        styles["tiny"],
    ))

    # =====================================================================================
    # PAGE 2+ - PERFORMANCE REVIEW
    # =====================================================================================
    story.append(PageBreak())
    story.append(_section_heading("2", "Performance Review", styles))
    story.append(_p(
        "The following tables present cumulative and annualized performance over standard periods, "
        "followed by detailed risk and relative performance statistics. Period returns use available daily "
        "observations within the simulated backtest; periods longer than the backtest history are shown as dashes.",
        styles["small"],
    ))

    # Period returns table
    story.append(_p("Period Returns", styles["h3"]))
    period_rows = _period_returns(portfolio_returns, bm_returns if benchmark else None)
    if benchmark:
        rows = [["Period", "Strategy", "Benchmark", "Active"]]
        for label, p_val, b_val, a_val in period_rows:
            rows.append([label, _signed_pct(p_val), _signed_pct(b_val), _signed_pct(a_val)])
        story.append(_data_table(
            rows, col_widths=[4.5 * cm, 4.2 * cm, 4.2 * cm, CONTENT_W - 12.9 * cm],
            right_cols={1, 2, 3}, bold_rows={len(rows) - 1},
        ))
    else:
        rows = [["Period", "Strategy"]]
        for label, p_val, _b, _a in period_rows:
            rows.append([label, _signed_pct(p_val)])
        story.append(_data_table(
            rows, col_widths=[6.0 * cm, CONTENT_W - 6.0 * cm], right_cols={1},
            bold_rows={len(rows) - 1},
        ))

    # Detailed statistics table
    story.append(_p("Detailed Performance and Risk Statistics", styles["h3"]))
    if benchmark:
        stat_rows = [
            ["Statistic", "Strategy", "Benchmark"],
            ["Total return (cumulative)", _fmt(total_ret, pct=True), _fmt(bm_total, pct=True)],
            ["Annualized return", _fmt(ann_ret, pct=True), _fmt(bm_ann, pct=True)],
            ["Annualized volatility", _fmt(ann_vol, pct=True), _fmt(bm_metrics.get("annualized_vol"), pct=True)],
            ["Sharpe ratio", _ratio(summary.get("sharpe")), _ratio(bm_metrics.get("sharpe"))],
            ["Sortino ratio", _ratio(summary.get("sortino")), _ratio(bm_metrics.get("sortino"))],
            ["Calmar ratio", _ratio(summary.get("calmar")), _ratio(bm_metrics.get("calmar"))],
            ["Omega ratio", _ratio(summary.get("omega")), _ratio(bm_metrics.get("omega"))],
            ["Maximum drawdown", _fmt(summary.get("max_drawdown"), pct=True), _fmt(bm_metrics.get("max_drawdown"), pct=True)],
            ["Maximum drawdown duration (days)", _ratio(summary.get("max_drawdown_duration_days"), 0), _ratio(bm_metrics.get("max_drawdown_duration_days"), 0)],
            ["Ulcer index", _fmt(summary.get("ulcer_index"), pct=True), _fmt(bm_metrics.get("ulcer_index"), pct=True)],
            ["Historical VaR 95% (daily)", _fmt(summary.get("historical_var_95"), pct=True), _fmt(bm_metrics.get("historical_var_95"), pct=True)],
            ["Historical CVaR 95% (daily)", _fmt(summary.get("historical_cvar_95"), pct=True), _fmt(bm_metrics.get("historical_cvar_95"), pct=True)],
            ["Skewness (daily)", _ratio(summary.get("skewness")), _ratio(bm_metrics.get("skewness"))],
            ["Excess kurtosis (daily)", _ratio(summary.get("kurtosis")), _ratio(bm_metrics.get("kurtosis"))],
            ["Positive day rate", _fmt(summary.get("positive_day_rate"), pct=True), _fmt(bm_metrics.get("positive_day_rate"), pct=True)],
            ["Best day / worst day", f"{_signed_pct(summary.get('best_day'))} / {_signed_pct(summary.get('worst_day'))}",
             f"{_signed_pct(bm_metrics.get('best_day'))} / {_signed_pct(bm_metrics.get('worst_day'))}"],
        ]
        story.append(_data_table(
            stat_rows, col_widths=[7.4 * cm, 5.3 * cm, CONTENT_W - 12.7 * cm],
            right_cols={1, 2}, header_fill=SLATE,
        ))
        story.append(_p("Relative and Ex-Post Attribution Statistics", styles["h3"]))
        rel_rows = [
            ["Statistic", "Value", "Statistic", "Value"],
            ["Information ratio", _ratio(comp.get("information_ratio")), "Tracking error (annualized)", _fmt(comp.get("tracking_error"), pct=True)],
            ["Active return (annualized)", _fmt(comp.get("active_return_annualized"), pct=True), "Hit rate (active days)", _fmt(comp.get("hit_rate"), pct=True)],
            ["Beta", _ratio(comp.get("beta")), "Jensen's alpha (annualized)", _fmt(comp.get("jensens_alpha"), pct=True)],
            ["Appraisal ratio", _ratio(comp.get("appraisal_ratio")), "Treynor ratio", _ratio(comp.get("treynor_ratio"))],
            ["Up capture", _ratio(comp.get("up_capture")), "Down capture", _ratio(comp.get("down_capture"))],
            ["Correlation", _ratio(comp.get("correlation")), "R-squared", _ratio(comp.get("r_squared"))],
            ["M2 absolute", _fmt(comp.get("m2_absolute"), pct=True), "M2 alpha", _fmt(comp.get("m2_alpha"), pct=True)],
            ["Ulcer index", _fmt(comp.get("ulcer_index"), pct=True), "Omega ratio", _ratio(comp.get("omega"))],
        ]
        story.append(_data_table(
            rel_rows, col_widths=[4.6 * cm, 4.35 * cm, 4.6 * cm, CONTENT_W - 13.55 * cm],
            right_cols={1, 3}, header_fill=SLATE,
        ))
    else:
        stat_rows = [["Statistic", "Strategy"]]
        for label, val, is_pct in [
            ("Total return (cumulative)", total_ret, True),
            ("Annualized return", ann_ret, True),
            ("Annualized volatility", ann_vol, True),
            ("Sharpe ratio", sharpe, False),
            ("Sortino ratio", summary.get("sortino"), False),
            ("Calmar ratio", summary.get("calmar"), False),
            ("Omega ratio", summary.get("omega"), False),
            ("Maximum drawdown", max_dd, True),
            ("Maximum drawdown duration (days)", summary.get("max_drawdown_duration_days"), False),
            ("Ulcer index", summary.get("ulcer_index"), True),
            ("Historical VaR 95% (daily)", summary.get("historical_var_95"), True),
            ("Historical CVaR 95% (daily)", summary.get("historical_cvar_95"), True),
            ("Skewness (daily)", summary.get("skewness"), False),
            ("Excess kurtosis (daily)", summary.get("kurtosis"), False),
            ("Positive day rate", summary.get("positive_day_rate"), True),
        ]:
            stat_rows.append([label, _fmt(val, pct=is_pct) if is_pct else _ratio(val)])
        story.append(_data_table(
            stat_rows, col_widths=[7.4 * cm, CONTENT_W - 7.4 * cm],
            right_cols={1}, header_fill=SLATE,
        ))

    chart = _nav_drawdown_chart(nav_rows, (benchmark or {}).get("nav") if benchmark else None)
    if chart is not None:
        story.append(Spacer(1, 5))
        story.append(Image(chart, width=CONTENT_W, height=7.6 * cm))
        story.append(_p(
            "Chart: Growth of capital (strategy NAV versus benchmark where available) and drawdown from peak. "
            "Source: Heimdall Portfolio Terminal; Norgate Data. Simulated results.",
            styles["tiny"],
        ))

    # =====================================================================================
    # CALENDAR AND MONTHLY RETURNS
    # =====================================================================================
    story.append(PageBreak())
    story.append(_section_heading("3", "Calendar and Monthly Returns", styles))
    story.append(_p(
        "Calendar-period returns are derived from daily net returns and compounded within each month. "
        "YTD is the compounded return for the final calendar year in the backtest period.",
        styles["small"],
    ))
    monthly_chart = _monthly_bar_chart(monthly)
    if monthly_chart is not None:
        story.append(Image(monthly_chart, width=CONTENT_W, height=4.05 * cm))
        story.append(_p("Chart: Monthly net returns (%). Source: Heimdall Portfolio Terminal.", styles["tiny"]))

    monthly_tables: list = []
    portfolio_monthly = _monthly_table(monthly, styles, title_prefix="Monthly portfolio returns")
    if portfolio_monthly:
        monthly_tables.extend(portfolio_monthly)
    if benchmark and not bm_monthly.empty:
        bm_monthly_table = _monthly_table(bm_monthly, styles, title_prefix="Monthly benchmark returns")
        if bm_monthly_table:
            monthly_tables.extend([Spacer(1, 5), *bm_monthly_table])
    if monthly_tables:
        story.append(Spacer(1, 3))
        story.append(KeepTogether(monthly_tables))

    annual_rows = [["Calendar Year", "Strategy Return", "Benchmark Return"]]
    annual_p = _annual_returns(monthly)
    annual_b = _annual_returns(bm_monthly) if not bm_monthly.empty else []
    b_map = dict(annual_b)
    for year, val in annual_p:
        annual_rows.append([str(year), _signed_pct(val), _signed_pct(b_map.get(year)) if benchmark else "-"])
    if len(annual_rows) > 1:
        story.append(_p("Calendar-Year Returns", styles["h3"]))
        story.append(_data_table(
            annual_rows, col_widths=[4.5 * cm, 5.5 * cm, CONTENT_W - 10.0 * cm],
            right_cols={1, 2}, header_fill=SLATE,
        ))
    story.append(_p(
        "Note: Monthly returns are net of modelled transaction costs, financing and fees; past or simulated "
        "performance is not a reliable indicator of future results.",
        styles["tiny"],
    ))

    # =====================================================================================
    # PORTFOLIO COMPOSITION AND EXPOSURE
    # =====================================================================================
    story.append(PageBreak())
    story.append(_section_heading("4", "Portfolio Composition and Exposure", styles))
    holdings = frames.get("holdings")
    cash_df = frames.get("cash_history")
    last_holdings = None
    last_holdings_date = None
    if isinstance(holdings, pd.DataFrame) and not holdings.empty:
        last_holdings_date = holdings["date"].max()
        last_holdings = holdings[holdings["date"] == last_holdings_date].copy()
        last_holdings["abs_value"] = last_holdings["market_value_base"].abs()
        last_holdings = last_holdings.sort_values("abs_value", ascending=False)

    final_nav_f = float(final_nav or 0.0)
    allocation_rows: list[tuple[str, float]] = []
    if last_holdings is not None and not last_holdings.empty and final_nav_f > 0:
        grouped = last_holdings.groupby(["asset_class", "side"])["market_value_base"].sum()
        for (asset_class, side), mv in grouped.items():
            bucket = f"{str(asset_class).title()} - {str(side).title()}"
            allocation_rows.append((bucket, float(mv) / final_nav_f * 100.0))
        if isinstance(cash_df, pd.DataFrame) and not cash_df.empty:
            last_cash = cash_df[cash_df["date"] == cash_df["date"].max()]
            cash_total = float(last_cash["total_base"].sum()) if "total_base" in last_cash else 0.0
            allocation_rows.append(("Cash and equivalents (incl. restricted)", cash_total / final_nav_f * 100.0))

    if allocation_rows:
        alloc_chart = _allocation_chart(allocation_rows)
        if alloc_chart is not None:
            story.append(Image(alloc_chart, width=CONTENT_W, height=max(3.0 * cm, 0.35 * len(allocation_rows) * cm + 1.0 * cm)))
            story.append(_p(
                f"Chart: Allocation as percentage of NAV as of {last_holdings_date}. Source: Heimdall Portfolio Terminal.",
                styles["tiny"],
            ))
        alloc_table = [["Composition Bucket", "Market Value (base)", "Weight (% NAV)"]]
        for bucket, pct_val in allocation_rows:
            mv = pct_val / 100.0 * final_nav_f
            alloc_table.append([bucket, _fmt(mv), _fmt(pct_val / 100.0, pct=True)])
        story.append(_p("Portfolio Allocation", styles["h3"]))
        story.append(_data_table(
            alloc_table, col_widths=[8.0 * cm, 4.8 * cm, CONTENT_W - 12.8 * cm],
            right_cols={1, 2}, header_fill=SLATE,
        ))

    conc = _concentration_stats(last_holdings, final_nav_f)
    if conc:
        story.append(_p("Concentration and Position Statistics", styles["h3"]))
        conc_rows = [["Measure", "Value"]]
        conc_rows.extend([
            ["Number of positions", str(conc.get("positions", 0))],
            ["Long / short positions", f"{conc.get('long_positions', 0)} / {conc.get('short_positions', 0)}"],
            ["Top 10 concentration (% of gross exposure)", _fmt(conc.get("top10_pct_gross"), pct=True)],
            ["Largest single position (% of NAV)", _fmt(conc.get("largest_position_pct_nav"), pct=True)],
        ])
        if result.get("exposure"):
            last_exp = result["exposure"][-1]
            conc_rows.append(["Gross exposure (% of NAV)", _fmt((last_exp.get("gross_exposure") or 0) / final_nav_f if final_nav_f else None, pct=True)])
            conc_rows.append(["Net cash and equivalents (% of NAV)", _fmt((last_exp.get("cash") or 0) / final_nav_f if final_nav_f else None, pct=True)])
        story.append(_data_table(
            conc_rows, col_widths=[8.8 * cm, CONTENT_W - 8.8 * cm], right_cols={1}, header_fill=SLATE,
        ))

    if last_holdings is not None and not last_holdings.empty:
        story.append(_p(f"Top Holdings as of {last_holdings_date}", styles["h3"]))
        top = last_holdings.head(15)
        rows = [["Symbol", "Asset", "Side", "Quantity", "Currency", "Price", "Weight", "Value (base)"]]
        for r in top.to_dict("records"):
            rows.append([
                str(r.get("symbol")), str(r.get("asset_class", "")).title(), str(r.get("side", "")).title(),
                _fmt(r.get("quantity"), digits=2), str(r.get("currency")), _fmt(r.get("price_local"), digits=2),
                _fmt(r.get("weight"), pct=True), _fmt(r.get("market_value_base")),
            ])
        story.append(_data_table(
            rows, col_widths=[2.45 * cm, 1.55 * cm, 1.45 * cm, 2.1 * cm, 1.15 * cm, 1.95 * cm, 1.95 * cm, CONTENT_W - 12.6 * cm],
            right_cols={3, 5, 6, 7}, font_size=6.75, header_fill=SLATE,
        ))
        if len(last_holdings) > 15:
            story.append(_p(
                f"Showing the 15 largest positions by absolute market value of {len(last_holdings)} positions; "
                "complete daily holdings are provided in the accompanying data export.",
                styles["tiny"],
            ))

    exp_chart = _exposure_chart(result.get("exposure", []) or [])
    if exp_chart is not None:
        story.append(Spacer(1, 4))
        story.append(Image(exp_chart, width=CONTENT_W, height=5.4 * cm))
        story.append(_p(
            "Chart: Long and short securities, futures notional and cash as percentage of NAV over the backtest period.",
            styles["tiny"],
        ))

    # =====================================================================================
    # CASH, COLLATERAL AND OPERATIONS
    # =====================================================================================
    story.append(PageBreak())
    story.append(_section_heading("5", "Cash, Collateral and Operations", styles))
    if isinstance(cash_df, pd.DataFrame) and not cash_df.empty:
        last_cash_date = cash_df["date"].max()
        last_cash = cash_df[cash_df["date"] == last_cash_date]
        story.append(_p(f"Cash and Collateral Composition by Currency ({last_cash_date})", styles["h3"]))
        rows = [[
            "Currency", "Operating", "Restricted collateral", "Parked (swept)",
            "Futures margin", "Free / available", "Total cash", "Base value",
        ]]
        for r in last_cash.to_dict("records"):
            op = float(r.get("operating_cash", 0.0))
            parked = float(r.get("parked_cash", 0.0))
            restricted = float(r.get("restricted_cash", 0.0))
            margin_cash = float(r.get("futures_margin_cash", 0.0) or 0.0)
            rows.append([
                str(r.get("currency")), _fmt(op), _fmt(restricted), _fmt(parked),
                _fmt(margin_cash), _fmt(op + parked), _fmt(op + parked + restricted), _fmt(r.get("total_base")),
            ])
        available = CONTENT_W - 1.1 * cm
        story.append(_data_table(
            rows, col_widths=[1.1 * cm] + [available / 7] * 7,
            right_cols=set(range(1, 8)), font_size=6.5, header_fill=SLATE,
        ))
        story.append(_p(
            "<b>Cash definitions.</b> Operating is the unrestricted <i>asset:cash</i> balance outside subaccounts. "
            "Restricted collateral is held in per-short ledger subaccounts (<i>asset:short_collateral:&lt;SYMBOL&gt;</i>) "
            "at short_collateral_ratio (default 102%) multiplied by short market value, marked daily and auto-funded "
            "from cash, parked cash or the revolver/margin facility when shorts move against the book. Parked (swept) "
            "is <i>asset:parked_cash</i>, swept daily from free operating cash and counted as liquid before borrowing or FX. "
            "Futures margin is held in per-contract ledger subaccounts (<i>asset:futures_margin:&lt;SYMBOL&gt;</i>) for initial "
            "margin, with old-to-new contract transfers on roll. Free / available equals operating plus parked cash; total "
            "cash equals operating plus parked plus restricted collateral, with futures margin shown separately.",
            styles["small"],
        ))
    else:
        story.append(_p("No cash history was captured for this run.", styles["small"]))

    if result.get("exposure"):
        last_exp = result["exposure"][-1]
        story.append(_p("Financing and Margin Position (final date)", styles["h3"]))
        margin_rows = [["Balance sheet item", "Value (base)"]]
        for label, key in [
            ("NAV", "nav"), ("Total cash (operating + parked)", "cash"),
            ("Securities - long", "securities"), ("Securities - short", "short_securities"),
            ("Futures notional", "futures_notional"), ("Futures margin deposit", "futures_margin_deposit"),
            ("Margin loan / debt", "margin_loan"), ("Short borrow payable", "short_borrow_payable"),
        ]:
            margin_rows.append([label, _fmt(last_exp.get(key))])
        story.append(_data_table(
            margin_rows, col_widths=[8.8 * cm, CONTENT_W - 8.8 * cm], right_cols={1}, header_fill=SLATE,
        ))
        story.append(_p(
            "Margin loans and short-sale collateral are settled daily in the ledger; interest on margin debt accrues "
            "at the policy rate plus the financing spread and is capitalised unless repaid from free cash.",
            styles["tiny"],
        ))

    # Trading and operational activity
    story.append(_p("Trading and Operational Activity", styles["h3"]))
    activity_rows = [["Activity measure", "Value"]]
    activity_rows.extend([
        ["Fills", str(summary.get("fills", 0))],
        ["Rejected orders", str(summary.get("rejected", 0))],
        ["Residual orders outstanding", str(summary.get("residuals", 0))],
        ["Trading days in period", str(summary.get("trading_days", len(nav_rows)))],
        ["Ledger trial balance balanced", "Yes" if result.get("trial_balance", {}).get("balanced") else "No"],
        ["Accounting identity error", _fmt(result.get("accounting_identity", {}).get("accounting_identity_error"))],
    ])
    story.append(_data_table(
        activity_rows, col_widths=[8.8 * cm, CONTENT_W - 8.8 * cm], right_cols={1}, header_fill=SLATE,
    ))

    events = result.get("events", []) or []
    if events:
        counts: dict[str, int] = {}
        for e in events:
            key = str(e.get("event", "event"))
            counts[key] = counts.get(key, 0) + 1
        story.append(_p("Events, Corporate Actions and Forced Exits", styles["h3"]))
        ev_rows = [["Event type", "Count"]] + [
            [k.replace("_", " ").capitalize(), str(v)] for k, v in sorted(counts.items())
        ]
        story.append(_data_table(
            ev_rows, col_widths=[8.8 * cm, CONTENT_W - 8.8 * cm], right_cols={1}, font_size=6.8, header_fill=SLATE,
        ))
    story.append(_p(
        "Trading activity reflects simulated end-of-day auction fills subject to point-in-time eligibility filters, "
        "ADV participation limits and residual-order handling. Rejected orders are retained in the ledger audit trail.",
        styles["tiny"],
    ))

    # =====================================================================================
    # COSTS AND ATTRIBUTION
    # =====================================================================================
    story.append(PageBreak())
    story.append(_section_heading("6", "Costs and Attribution", styles))
    costs = result.get("cost_totals", {}) or {}
    if costs:
        avg_nav = float(np.mean([float(r["nav"]) for r in nav_rows])) if nav_rows else 0.0
        cost_rows = [["P&L / cost component", "Amount (base)", "% average NAV"]]
        for k, v in costs.items():
            val = float(v) if isinstance(v, (int, float)) else None
            pct_avg = (val / avg_nav) if (val is not None and avg_nav > 0) else None
            cost_rows.append([_label(str(k)), _fmt(val), _fmt(pct_avg, pct=True)])
        story.append(_data_table(
            cost_rows, col_widths=[8.2 * cm, 4.1 * cm, CONTENT_W - 12.3 * cm],
            right_cols={1, 2}, header_fill=SLATE,
        ))
        story.append(_p(
            f"Average NAV over the period was {_fmt(avg_nav)} {ccy}. Trading costs include modelled spread, slippage "
            "and market impact; commission, financing, borrow, dividend, FX, futures variation margin and management "
            "fee items are recorded through the double-entry ledger.",
            styles["small"],
        ))

    story.append(_p("Cost and Return Commentary", styles["h3"]))
    commentary = (
        f"The simulated strategy generated {summary.get('fills', 0)} fills across {summary.get('trading_days', len(nav_rows))} "
        f"trading days with {summary.get('rejected', 0)} rejected orders. Total commissions were "
        f"{_fmt(costs.get('commissions'))} {ccy}; net interest income was "
        f"{_fmt((costs.get('interest_income') or 0) - (costs.get('interest_expense') or 0))} {ccy}. "
        "All returns shown are after the modelled costs and fees recorded in the table above."
    )
    story.append(_p(commentary, styles["body"]))

    # =====================================================================================
    # METHODOLOGY, RISKS AND GOVERNANCE
    # =====================================================================================
    story.append(PageBreak())
    story.append(_section_heading("7", "Methodology, Risks and Governance", styles))
    story.append(_p("Methodology and Accounting Assumptions", styles["h3"]))
    methodology = [
        "<b>Signal construction and data.</b> Strategy code is evaluated on capital-adjusted OHLC history with "
        "point-in-time index membership (where applicable). Execution and accounting use raw prices, inferred "
        "split factors and entitlement-dated dividends from Norgate Data fetched into memory for each run. No "
        "vendor market-data history is stored in the application or embedded in this report.",
        "<b>Execution and transaction costs.</b> Whole-share equities and integer futures contracts are transacted "
        "at an end-of-day auction proxy with modelled spread, slippage and market impact, commissions, ADV "
        "participation caps and residual-order handling. Cash funding uses parked-cash disinvestment first, then "
        "FX conversion or margin borrowing where permitted.",
        "<b>Accounting and collateral.</b> Every fill, dividend, split, financing accrual, FX revaluation, futures "
        "variation margin and short-collateral movement is posted to a double-entry ledger in base currency. Short "
        "positions require restricted collateral (default 102% of short market value), accrue borrow fees and pay "
        "short dividends. Free operating cash is swept daily into parked cash unless disabled.",
        "<b>Benchmark.</b> Where the universe is a point-in-time index with a Norgate index series, the strategy is "
        "compared with that index's price or total-return series aligned to the portfolio's NAV dates. Norgate "
        "provides index membership flags but not daily constituent weights, so the comparison is index-level rather "
        "than a weighted attribution.",
    ]
    for item in methodology:
        story.append(_p(item, styles["small"]))
        story.append(Spacer(1, 2))

    story.append(_p("Key Risks and Limitations", styles["h3"]))
    risks = [
        "<b>Simulated performance.</b> Results are hypothetical, prepared with the benefit of hindsight and modelled "
        "assumptions; they are not indicative of future returns and may not be achievable in a live account.",
        "<b>Market and factor risk.</b> Long, short, leveraged and concentrated exposures can lose value rapidly; "
        "short positions have potentially unlimited loss and require collateral that rises as prices move against them.",
        "<b>Model and data risk.</b> Signals, execution, liquidity, borrow, financing, FX, corporate-action and "
        "point-in-time membership assumptions may differ from realised conditions or contain data errors.",
        "<b>Liquidity and capacity.</b> ADV caps, price filters and residual-order handling limit trading speed; "
        "larger mandates or stressed markets may experience greater slippage and delayed exits.",
        "<b>Financing and leverage.</b> Leverage and margin debt magnify gains and losses, accrue daily interest, "
        "and can trigger collateral calls or forced liquidation if cash buffers are depleted.",
        "<b>Derivatives and operational risk.</b> Futures and FX positions involve margin, roll, basis and "
        "counterparty considerations; trading systems, broker connectivity and data availability may fail.",
    ]
    for item in risks:
        story.append(_p(item, styles["small"]))
        story.append(Spacer(1, 1.5))

    story.append(_p("Governance and Implementation Considerations", styles["h3"]))
    story.append(_p(
        "Before allocating capital, the Board should confirm the strategy's investment mandate, risk appetite, "
        "leverage and liquidity limits, benchmark suitability, operational ownership, broker arrangements, "
        "valuation and reconciliation controls, and the treatment of model changes. A live paper-trading period "
        "and independent validation of data, execution and accounting assumptions are recommended prior to any "
        "live capital allocation. The simulated reporting environment maintains a complete double-entry ledger "
        "and supports independent review of daily holdings, cash, collateral, financing and trade activity.",
        styles["small"],
    ))

    # =====================================================================================
    # IMPORTANT INFORMATION
    # =====================================================================================
    story.append(Spacer(1, 6))
    story.append(_section_heading("8", "Important Information", styles))
    story.append(_p(
        "<b>Simulated / hypothetical performance disclaimer.</b> This document is a simulated/hypothetical backtest "
        "prepared by Heimdall Portfolio Terminal for research and discussion purposes only. It does not represent "
        "the results of actual trading or the performance of any actual account. Simulated results are prepared "
        "with the benefit of hindsight and rely on modelled assumptions, including execution, liquidity, financing, "
        "FX, borrow, data and corporate-action assumptions, and may not be achievable in practice. Past or simulated "
        "performance is not a reliable indicator of future results.",
        styles["small"],
    ))
    story.append(_p(
        "<b>No offer or advice.</b> This document does not constitute an offer, solicitation, or recommendation to "
        "buy or sell any security, derivative, fund or strategy, and does not constitute investment, tax, legal, "
        "regulatory or accounting advice. It is provided solely for the internal use of the addressee and should "
        "not be relied upon by any other person. Recipients should consult their own advisers before making any "
        "investment decision.",
        styles["small"],
    ))
    story.append(_p(
        "<b>Data and third-party information.</b> Market data are sourced from Norgate Data through the local "
        "Norgate Data Updater and are used solely to generate the simulated results presented. Norgate Data is an "
        "independent third-party vendor and is not affiliated with, or an endorser of, the strategy or this report. "
        "No vendor market-data history is stored by the reporting application.",
        styles["small"],
    ))
    story.append(_p(
        "<b>Limitations.</b> Results do not reflect taxes, actual broker commissions or fees that may apply, "
        "market impact beyond the model, or any changes to strategy rules after the backtest date. Target weights, "
        "cash buffers, leverage, collateral and borrow assumptions are model parameters and may require adjustment "
        "for a live mandate. Past or simulated drawdowns may differ materially from future drawdowns.",
        styles["small"],
    ))
    story.append(_p(
        "<b>Confidentiality.</b> This material is confidential and intended only for the Board of Directors, "
        "Investment Committee and their advisers. It may not be reproduced, distributed or published in whole or "
        "in part without prior written consent of the strategy sponsor. Report generated by Heimdall Portfolio "
        "Terminal; run identifier " + _esc(run_id) + ".",
        styles["tiny"],
    ))

    # Build with header/footer on every page (header suppressed on page 1 via callback logic).
    special = f"{strategy_name}  |  Strategy Review  |  Simulated Results"
    doc.build(
        story,
        onFirstPage=lambda canvas, doc_: _draw_header_footer(canvas, doc_, special, run_id),
        onLaterPages=lambda canvas, doc_: _draw_header_footer(canvas, doc_, special, run_id),
    )
    return buf.getvalue()
