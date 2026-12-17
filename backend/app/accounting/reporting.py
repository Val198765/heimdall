"""Exports for accounting backtest runs: CSV zip, Excel workbook and PDF fact sheet."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone

import matplotlib
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.accounting import run_store

matplotlib.use("Agg")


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
        "fills": "Fills", "rejected": "Rejected", "ledger": "Ledger", "trial_balance": "Trial Balance",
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


def _pdf_chart(nav_rows: list[dict]) -> io.BytesIO | None:
    if not nav_rows:
        return None
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    dates = [pd.Timestamp(r["date"]) for r in nav_rows]
    values = [float(r["nav"]) for r in nav_rows]
    fig, ax = plt.subplots(figsize=(7.2, 2.7), dpi=130)
    ax.plot(dates, values, color="#3987e5", linewidth=1.5)
    ax.set_title("NAV (base currency)", fontsize=9, loc="left")
    ax.grid(True, alpha=0.25)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax.tick_params(labelsize=7)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return buf


def export_pdf_factsheet(run_id: str) -> bytes:
    run = run_store.get_run(run_id)
    if run is None:
        raise KeyError(f"unknown run {run_id!r}")
    frames = run_store.export_frames(run_id)
    summary = run.get("summary", {})
    result = run.get("result", {})
    styles = getSampleStyleSheet()
    title_style = styles["Title"]
    h_style = styles["Heading2"]
    normal = styles["Normal"]
    small = styles["BodyText"].clone("small")
    small.fontSize = 8
    small.leading = 10

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.4 * cm, rightMargin=1.4 * cm,
                            topMargin=1.2 * cm, bottomMargin=1.2 * cm)
    story = []
    story.append(Paragraph("Heimdall Strategy Fact Sheet", title_style))
    story.append(Paragraph(
        f"<b>{run['name']}</b> &nbsp;·&nbsp; {run['kind']} &nbsp;·&nbsp; run {run_id} &nbsp;·&nbsp; "
        f"generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}", normal))
    story.append(Spacer(1, 6))
    nav_rows = result.get("nav", [])
    period = f"{nav_rows[0]['date']} → {nav_rows[-1]['date']}" if nav_rows else "—"
    req = run.get("request", {})
    universe = req.get("universe_index") or ", ".join(req.get("symbols") or []) or "—"
    story.append(Paragraph(
        f"Period: {period} · Base currency: {run.get('base_currency') or '—'} · Universe: {universe}",
        small))

    def fmt(v, pct=False, digits=2):
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return "—"
        if isinstance(v, (int, float)):
            return f"{v*100:.{digits}f}%" if pct else f"{v:,.{digits}f}"
        return str(v)

    metrics = [
        ["Final NAV", fmt(summary.get("final_nav")), "Total return", fmt(summary.get("total_return"), True)],
        ["Annualized return", fmt(summary.get("annualized_return"), True),
         "Annualized vol", fmt(summary.get("annualized_vol"), True)],
        ["Sharpe", fmt(summary.get("sharpe")), "Max drawdown", fmt(summary.get("max_drawdown"), True)],
        ["Fills", str(summary.get("fills", len(frames.get("fills", [])))),
         "Rejected orders", str(summary.get("rejected", len(frames.get("rejected", []))))],
        ["Ledger balanced", str(summary.get("ledger_balanced")),
         "Trading days", str(summary.get("trading_days", len(nav_rows)))],
    ]
    t = Table(metrics, colWidths=[4.2 * cm, 4.0 * cm, 4.2 * cm, 4.0 * cm])
    t.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#555555")),
        ("TEXTCOLOR", (2, 0), (2, -1), colors.HexColor("#555555")),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#dddddd")),
    ]))
    story.append(Spacer(1, 5))
    story.append(t)
    chart = _pdf_chart(nav_rows)
    if chart is not None:
        story.append(Spacer(1, 6))
        story.append(Image(chart, width=17.5 * cm, height=6.5 * cm))

    costs = result.get("cost_totals", {})
    if costs:
        story.append(Paragraph("Costs &amp; P&amp;L attribution", h_style))
        cost_rows = [["Item", "Amount"]] + [[k.replace("_", " "), fmt(v)] for k, v in costs.items()]
        ct = Table(cost_rows, colWidths=[8.0 * cm, 5.0 * cm])
        ct.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ]))
        story.append(ct)

    events = result.get("events", [])
    if events:
        counts: dict[str, int] = {}
        for e in events:
            counts[str(e.get("event", "event"))] = counts.get(str(e.get("event", "event")), 0) + 1
        story.append(Paragraph("Corporate actions, forced removals &amp; rebalances", h_style))
        story.append(Paragraph(
            " · ".join(f"{k}: {v}" for k, v in sorted(counts.items())), small))

    holdings = frames.get("holdings")
    if isinstance(holdings, pd.DataFrame) and not holdings.empty:
        last_date = holdings["date"].max()
        last = holdings[holdings["date"] == last_date].sort_values("market_value_base", ascending=False).head(15)
        story.append(Paragraph(f"Top holdings ({last_date})", h_style))
        rows = [["Symbol", "Side", "Quantity", "Currency", "Weight", "Value (base)"]]
        for r in last.to_dict("records"):
            rows.append([
                str(r.get("symbol")), str(r.get("side")), fmt(r.get("quantity"), digits=2),
                str(r.get("currency")), fmt(r.get("weight"), pct=True),
                fmt(r.get("market_value_base")),
            ])
        ht = Table(rows, colWidths=[3.4 * cm, 1.8 * cm, 2.6 * cm, 1.8 * cm, 2.2 * cm, 3.4 * cm])
        ht.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
            ("ALIGN", (2, 1), (2, -1), "RIGHT"),
            ("ALIGN", (4, 1), (5, -1), "RIGHT"),
        ]))
        story.append(ht)
    story.append(Spacer(1, 8))
    story.append(Paragraph(
        "Assumptions: whole-share equity execution at end-of-day auction close with modelled "
        "spread/slippage/impact, point-in-time index/liquidity filters, ADV participation cap, "
        "double-entry ledger with cash, FX, margin, futures and corporate actions. "
        "Backtested/simulated results are not indicative of future results. Market data: live "
        "Norgate; no market-data history is stored in this report or application.",
        small))
    doc.build(story)
    return buf.getvalue()
