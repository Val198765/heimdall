"""One-page dense Investor / LP fact sheet.

Clean white surface, restrained navy/orange palette, and high-density data modules (performance
table, growth, key facts, exposure snapshot, calendar returns, monthly heatmap, metrics strip).
"""

from __future__ import annotations

from app.accounting.pdf_report import charts
from app.accounting.pdf_report.components import (
    draw_footer,
    draw_heatmap,
    draw_table,
    fit_text,
    leader_rows,
    metric_strip,
    paragraph,
    pill,
    rule,
    section_heading,
    text,
)
from app.accounting.pdf_report.data import ReportData
from app.accounting.pdf_report.formatting import (
    esc,
    fmt_pct,
    fmt_ratio,
    safe_float,
)
from app.accounting.pdf_report.helpers import (
    draw_snapshot_bars,
    key_fact_rows,
    period_returns_rows,
    snapshot_exposure_values,
)
from app.accounting.pdf_report.pages_board import _draw_or_note
from app.accounting.pdf_report.theme import (
    BLUE,
    CONTENT_W,
    INK,
    MUTED,
    NAVY,
    ORANGE,
    PAGE_H,
    PAGE_W,
    RULE,
    SANS,
    SANS_BOLD,
    SLATE,
    WHITE,
    hx,
)


def _fact_background(c) -> None:
    c.setFillColor(hx(WHITE))
    c.rect(0, 0, PAGE_W, PAGE_H, stroke=0, fill=1)
    c.setFillColor(hx("#F2F7FB"))
    c.rect(0, PAGE_H - 126, PAGE_W, 126, stroke=0, fill=1)
    c.setFillColor(hx(ORANGE))
    c.rect(0, PAGE_H - 126, 54, 6, stroke=0, fill=1)


def _fact_exposure_bars(c, data: ReportData, x: float, y_top: float, width: float) -> float:
    values = snapshot_exposure_values(data)
    # Keep the most useful five lines in a stable order.
    order = ["Long equity / securities", "Short equity / securities", "Futures notional", "Cash & equivalents"]
    by_label = dict(values)
    rows = [(k, by_label.get(k, 0.0)) for k in order if k in by_label]
    if not rows:
        text(c, x, y_top + 10, "No final-date exposure snapshot.", SANS, 6.3, SLATE)
        return y_top + 20
    return draw_snapshot_bars(c, x, y_top, width, rows, label_w=72, row_h=14.3)


def _fact_largest_exposures(c, data: ReportData, x: float, y_top: float, width: float) -> float:
    if data.latest_holdings is None or data.latest_holdings.empty:
        text(c, x, y_top + 9, "No holdings captured on the final date.", SANS, 6.3, SLATE)
        return y_top + 18
    rows = []
    for r in data.latest_holdings.head(5).to_dict("records"):
        sym = str(r.get("symbol") or "—")
        side = str(r.get("side") or "").title()
        weight = safe_float(r.get("weight"))
        rows.append((f"{sym} · {side}", fmt_pct(weight, 1) if weight is not None else "—"))
    return leader_rows(c, x, y_top, width, rows, row_h=13.2, label_size=6.3, value_size=6.3)


def page_fact_sheet(c, data: ReportData, page_no: int, total: int) -> None:
    _fact_background(c)
    # Header / identity
    text(c, 36, 27, "HEIMDALL", SANS_BOLD, 11.5, NAVY, charspace=0.7)
    text(c, 36 + c.stringWidth("HEIMDALL", SANS_BOLD, 11.5) + 18, 27, "PORTFOLIO TERMINAL", SANS, 6.0, SLATE, charspace=0.5)
    text(c, PAGE_W - 36, 27, f"STRATEGY FACT SHEET  |  {esc(data.generated_at).upper()}", SANS, 6.0, SLATE, align="right", charspace=0.2)
    title, tsz = fit_text(c, data.name, "Times-Bold", 21.5, 13.0, PAGE_W - 72)
    text(c, 36, 65, title, "Times-Bold", tsz, NAVY)
    sub = f"{data.universe}  |  Benchmark: {data.benchmark_label}  |  {data.base_currency}"
    sub_fit, ssz = fit_text(c, sub, SANS, 7.8, 6.0, PAGE_W - 72)
    text(c, 36, 84, sub_fit, SANS, ssz, SLATE)
    pill(c, 36, 96, "SIMULATED / HYPOTHETICAL PERFORMANCE", ORANGE, WHITE, size=5.5, padx=8, h=14)
    text(c, PAGE_W - 36, 105, "Net of modelled costs  |  For discussion only", SANS, 6.0, SLATE, align="right")
    rule(c, 36, 120, PAGE_W - 36, RULE, 0.55)

    left_x, left_w = 36, 318
    right_x = 370
    right_w = CONTENT_W - (right_x - 36)

    # Left column: performance table, growth chart, calendar chart
    section_heading(c, left_x, 134, "Performance (%)", color=BLUE, size=8.2)
    pcols = (
        [{"label": "Period", "weight": 1.55, "align": "left"},
         {"label": "Strategy", "weight": 1.0, "align": "right"},
         {"label": "Benchmark", "weight": 1.0, "align": "right"},
         {"label": "Active", "weight": 1.0, "align": "right"}]
        if data.has_benchmark else
        [{"label": "Period", "weight": 1.6, "align": "left"},
         {"label": "Strategy", "weight": 1.0, "align": "right"}]
    )
    draw_table(
        c, left_x, 145, left_w, pcols, period_returns_rows(data, with_benchmark=data.has_benchmark),
        font_size=6.7, row_height=12.4, header_height=15.0, pad_y=1.4, header_bg=NAVY,
    )
    section_heading(c, left_x, 244, "Growth of C$10,000 (indexed)", color=BLUE, size=8.2)
    try:
        g = charts.growth_chart(data, left_w, 126, show_drawdown=False)
    except Exception:
        g = None
    _draw_or_note(c, g, left_x, 255, left_w, 126)
    section_heading(c, left_x, 394, "Calendar-year returns (%)", color=BLUE, size=8.2)
    try:
        cal = charts.calendar_returns_chart(data, left_w, 100, show_excess=False)
    except Exception:
        cal = None
    _draw_or_note(c, cal, left_x, 405, left_w, 100)
    text(c, left_x, 514, "Orange = strategy; light blue = benchmark." if data.has_benchmark else "Orange = strategy net returns.", SANS, 5.6, MUTED)

    # Right column: key facts, exposure, holdings, risk snippets
    section_heading(c, right_x, 134, "Key facts", color=BLUE, size=8.2)
    facts = key_fact_rows(data)
    keep = ["Initial capital", "Final NAV", "Benchmark", "Period", "Rebalance", "Positions (L / S)", "Cash & equivalents", "Sharpe ratio"]
    fact_rows = [r for r in facts if r[0] in keep][:8]
    leader_rows(c, right_x, 144, right_w, fact_rows, row_h=14.0, label_size=6.2, value_size=6.2)
    section_heading(c, right_x, 266, "Exposure profile (% NAV)", color=BLUE, size=8.2)
    _fact_exposure_bars(c, data, right_x, 278, right_w)
    section_heading(c, right_x, 358, "Largest active exposures", color=BLUE, size=8.2)
    _fact_largest_exposures(c, data, right_x, 370, right_w)
    section_heading(c, right_x, 448, "Risk snapshot", color=BLUE, size=8.2)
    risk_rows = [
        ("Beta vs benchmark", fmt_ratio(data.comparison.get("beta")) if data.has_benchmark else "—"),
        ("Tracking error (ann.)", fmt_pct(data.comparison.get("tracking_error"), 1) if data.has_benchmark else "—"),
        ("Information ratio", fmt_ratio(data.comparison.get("information_ratio")) if data.has_benchmark else "—"),
    ]
    leader_rows(c, right_x, 460, right_w, risk_rows, row_h=13.5, label_size=6.2, value_size=6.2)

    # Bottom: monthly heatmap, metrics strip, disclosure
    heat_title_y = 532
    heat_bottom = draw_heatmap(
        c, left_x, heat_title_y, CONTENT_W, data.monthly,
        title="Monthly portfolio returns (%)", row_height=10.4, max_years=4,
    )
    # If benchmark has monthly data, keep only strategy matrix on the one-pager for clarity.
    strip_y = max(heat_bottom + 8, 604)
    metrics = [
        {"label": "Total return", "value": fmt_pct(data.metric("total_return"), 1), "value_color": INK},
        {"label": "Ann. return", "value": fmt_pct(data.metric("annualized_return"), 1)},
        {"label": "Ann. vol", "value": fmt_pct(data.metric("annualized_vol"), 1)},
        {"label": "Sharpe", "value": fmt_ratio(data.metric("sharpe"))},
        {"label": "Sortino", "value": fmt_ratio(data.metric("sortino"))},
        {"label": "Max drawdown", "value": fmt_pct(data.metric("max_drawdown"), 1)},
        {"label": "VaR 95%", "value": fmt_pct(data.metric("historical_var_95"), 2)},
    ]
    strip_bottom = metric_strip(c, 36, strip_y, CONTENT_W, metrics, value_size=11.0)
    disclaimer_y = max(strip_bottom + 10, 688)
    disclaimer = (
        "<b>Important Information.</b> Simulated / hypothetical performance prepared for discussion only; it does not "
        "represent actual trading and is not an offer or solicitation. Returns are net of modelled costs, financing, "
        "borrow and fees. Past or simulated performance is not a reliable indicator of future results. Definitions, "
        "methodology, risks and full disclosures are set out in the board review."
    )
    paragraph(c, 36, disclaimer_y, CONTENT_W, disclaimer, "tiny")
    draw_footer(c, page_no, total, run_id=data.run_id)


FACT_SHEET_PAGES = [page_fact_sheet]
