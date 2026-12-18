"""Full multi-page Board / Investment Committee review pages.

Each page has a single explicit goal: page 1 is the executive dashboard; every subsequent page
owns one topic and states its purpose in the lede directly under the page title.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from app.accounting.pdf_report import charts
from app.accounting.pdf_report.components import (
    box,
    bullet_list,
    callout,
    circle_dot,
    draw_cover_background,
    draw_footer,
    draw_header,
    draw_heatmap,
    draw_interior_background,
    draw_table,
    fit_text,
    leader_rows,
    metric_strip,
    page_title,
    paragraph,
    pill,
    section_heading,
    text,
)
from app.accounting.pdf_report.content import (
    cash_commentary,
    cash_definitions_html,
    committee_attention_items,
    executive_narrative,
    governance_text,
    important_information_sections,
    methodology_items,
    performance_commentary,
    portfolio_commentary,
    returns_note,
    risk_items,
)
from app.accounting.pdf_report.data import ReportData
from app.accounting.pdf_report.formatting import (
    esc,
    fmt_int,
    fmt_money,
    fmt_num,
    fmt_pct,
    fmt_ratio,
    fmt_signed_pct,
    safe_float,
)
from app.accounting.pdf_report.helpers import (
    activity_rows,
    allocation_table_rows,
    cash_table_rows,
    detailed_stats_rows,
    exposure_stat_rows,
    holdings_rows,
    key_fact_rows,
    period_returns_rows,
    pnl_attribution_commentary,
    pnl_attribution_rows,
    rejected_order_rows,
    rejection_reason_rows,
    relative_table_rows,
    risk_distribution_rows,
    settings_assumption_pairs,
    subaccount_rows,
)
from app.accounting.pdf_report.theme import (
    BLUE,
    CARD_BLUE,
    CONTENT_W,
    MUTED,
    NAVY,
    ORANGE,
    PAGE_H,
    PAGE_W,
    SANS,
    SANS_BOLD,
    SLATE,
    WARN_BG,
    WHITE,
    hx,
)


def _draw_or_note(c, buf, x, y_top, width, height, message: str = "Chart not available for this period.") -> None:
    if buf is None:
        box(c, x, y_top, width, height, fill="#F7FAFC", radius=3)
        text(c, x + 12, y_top + height / 2 + 2, message, SANS, 7.0, SLATE)
        return
    from reportlab.lib.utils import ImageReader
    buf.seek(0)
    c.drawImage(ImageReader(buf), x, PAGE_H - y_top - height, width=width, height=height, mask="auto")


def _kpi_metrics(data: ReportData) -> list[dict[str, Any]]:
    s = data.summary
    bm = data.bm_metrics or {}
    comp = data.comparison or {}

    def cmp_tone(a: float | None, b: float | None, higher_is_better: bool = True) -> str | None:
        if a is None or b is None:
            return None
        if abs(a - b) < 1e-12:
            return None
        good = a > b if higher_is_better else a < b
        return "good" if good else "bad"

    total = safe_float(s.get("total_return"))
    bm_total = safe_float(bm.get("total_return")) if data.has_benchmark else None
    ann = safe_float(s.get("annualized_return"))
    bm_ann = safe_float(bm.get("annualized_return")) if data.has_benchmark else None
    vol = safe_float(s.get("annualized_vol"))
    bm_vol = safe_float(bm.get("annualized_vol")) if data.has_benchmark else None
    sharpe = safe_float(s.get("sharpe"))
    bm_sharpe = safe_float(bm.get("sharpe")) if data.has_benchmark else None
    mdd = safe_float(s.get("max_drawdown"))
    bm_mdd = safe_float(bm.get("max_drawdown")) if data.has_benchmark else None
    if data.has_benchmark:
        sixth_label = "Information ratio"
        sixth_val = fmt_ratio(comp.get("information_ratio"))
        sixth_sub = f"Tracking error {fmt_pct(comp.get('tracking_error'), 1)}"
        sixth_tone = None
    else:
        sixth_label = "Sortino ratio"
        sixth_val = fmt_ratio(s.get("sortino"))
        sixth_sub = "No benchmark attached"
        sixth_tone = None
    return [
        {
            "label": "Cumulative return", "value": fmt_pct(total, 1),
            "sub": f"Benchmark {fmt_pct(bm_total, 1)}" if data.has_benchmark else "Absolute return",
            "tone": cmp_tone(total, bm_total, True),
        },
        {
            "label": "Annualized return", "value": fmt_pct(ann, 1),
            "sub": f"Benchmark {fmt_pct(bm_ann, 1)}" if data.has_benchmark else "Net of costs",
            "tone": cmp_tone(ann, bm_ann, True),
        },
        {
            "label": "Annualized volatility", "value": fmt_pct(vol, 1),
            "sub": f"Benchmark {fmt_pct(bm_vol, 1)}" if data.has_benchmark else "Daily returns, ann.",
            "tone": cmp_tone(vol, bm_vol, False),
        },
        {
            "label": "Sharpe ratio", "value": fmt_ratio(sharpe),
            "sub": f"Benchmark {fmt_ratio(bm_sharpe)}" if data.has_benchmark else "Risk-free 0%",
            "tone": cmp_tone(sharpe, bm_sharpe, True),
        },
        {
            "label": "Maximum drawdown", "value": fmt_pct(mdd, 1),
            "sub": f"Benchmark {fmt_pct(bm_mdd, 1)}" if data.has_benchmark else "Peak-to-trough",
            "tone": cmp_tone(mdd, bm_mdd, True),
        },
        {
            "label": sixth_label, "value": sixth_val, "sub": sixth_sub, "tone": sixth_tone,
        },
    ]


def _attention_panel(c, data: ReportData, x: float, y_top: float, width: float) -> float:
    items = committee_attention_items(data)[:3]
    # Estimate text height for the soft panel.
    from reportlab.platypus import Paragraph
    from app.accounting.pdf_report.theme import paragraph_styles
    style = paragraph_styles()["note"]
    heights = []
    for item in items:
        p = Paragraph(esc(item), style)
        _w, h = p.wrap(width - 30, 10_000)
        heights.append(h + 4)
    body_h = sum(heights) + 12
    h = max(92.0, 32 + body_h)
    box(c, x, y_top, width, h, fill="#FBF7EF", radius=3)
    c.setFillColor(hx(ORANGE))
    c.roundRect(x, PAGE_H - y_top - h, 3.5, h, 1.5, stroke=0, fill=1)
    text(c, x + 13, y_top + 15, "COMMITTEE ATTENTION", SANS_BOLD, 6.4, "#7A5617", charspace=0.45)
    y = y_top + 27
    for item in items:
        c.setFillColor(hx(ORANGE))
        c.rect(x + 14, PAGE_H - (y + 4.0), 3.8, 3.8, stroke=0, fill=1)
        y = paragraph(c, x + 23, y, width - 34, esc(item), "note", color="#5C4A2C") + 4
    return y_top + h


def page_executive(c, data: ReportData, page_no: int, total: int) -> None:
    draw_cover_background(c)
    # Top identity on the soft wash
    text(c, 36, 28, "HEIMDALL", SANS_BOLD, 11.5, NAVY, charspace=0.7)
    text(c, 36 + c.stringWidth("HEIMDALL", SANS_BOLD, 11.5) + 20, 28, "PORTFOLIO TERMINAL", SANS, 6.0, SLATE, charspace=0.5)
    text(c, PAGE_W - 36, 28, f"STRATEGY REVIEW  |  {esc(data.generated_at).upper()}", SANS, 6.2, SLATE, align="right", charspace=0.25)
    title, sz = fit_text(c, data.name, "Times-Bold", 23.5, 14.0, PAGE_W - 72)
    text(c, 36, 72, title, "Times-Bold", sz, NAVY)
    sub = f"{data.universe}  |  {data.benchmark_label}  |  Base currency {data.base_currency}"
    sub_fit, sub_sz = fit_text(c, sub, SANS, 8.3, 6.3, PAGE_W - 72)
    text(c, 36, 92, sub_fit, SANS, sub_sz, SLATE)
    pill(c, 36, 106, "SIMULATED / HYPOTHETICAL PERFORMANCE", ORANGE, WHITE, size=5.8, padx=9, h=15)
    text(
        c, PAGE_W - 36, 117,
        "Board of Directors / Investment Committee  |  Simulated strategy review",
        SANS, 6.3, SLATE, align="right",
    )
    y = page_title(
        c, "Executive Summary",
        "A one-page committee dashboard: what the strategy is, how it performed against its "
        "benchmark, and what needs attention before any capital is discussed.",
        eyebrow="01 / COMMITTEE DASHBOARD", y_top=170,
    )
    # KPI strip
    y = metric_strip(c, 36, y, CONTENT_W, _kpi_metrics(data), value_size=13.5)
    # Chart + snapshot/attention column
    chart_y = y + 18
    left_w = 310
    right_x = 362
    right_w = CONTENT_W - (right_x - 36)
    section_heading(c, 36, chart_y, "Growth of capital and drawdown", right_note="Indexed to 10,000; net of modelled costs", width=left_w)
    try:
        chart_buf = charts.growth_chart(data, left_w, 200, show_drawdown=True)
    except Exception:
        chart_buf = None
    _draw_or_note(c, chart_buf, 36, chart_y + 12, left_w, 200)
    text(c, 36, chart_y + 224, "Source: Heimdall Portfolio Terminal; Norgate Data (simulated). Drawdown is from net NAV.", SANS, 5.7, MUTED)

    # Snapshot card + attention panel
    card_y = chart_y
    box(c, right_x, card_y, right_w, 132, fill=CARD_BLUE, radius=3)
    text(c, right_x + 12, card_y + 16, "STRATEGY SNAPSHOT", SANS_BOLD, 6.5, BLUE, charspace=0.45)
    snapshot_rows = key_fact_rows(data)
    # choose six most useful snapshot lines for the compact panel
    keep_labels = {"Initial capital", "Final NAV", "Benchmark", "Period", "Rebalance", "Positions (L / S)"}
    snap = [r for r in snapshot_rows if r[0] in keep_labels][:6]
    leader_rows(c, right_x + 12, card_y + 25, right_w - 24, snap, row_h=15.0, label_size=6.4, value_size=6.4)
    att_y = card_y + 145
    _attention_panel(c, data, right_x, att_y, right_w)

    # Narrative under chart, left column
    narr_y = chart_y + 240
    section_heading(c, 36, narr_y, "Performance in brief")
    narr = executive_narrative(data)
    narr_bottom = paragraph(c, 36, narr_y + 12, left_w, narr, "body_small")
    # Report contents soft panel near the footer (kept below the narrative if it grows).
    box_y = min(max(704, narr_bottom + 12), 712)
    box(c, 36, box_y, CONTENT_W, 66, fill="#F8FAFC", radius=3)
    text(c, 48, box_y + 16, "REPORT CONTENTS", SANS_BOLD, 6.1, BLUE, charspace=0.5)
    if total <= 4:
        sections = ["01  Executive Summary", "02  Performance & Returns", "03  Portfolio, Cash & Costs", "04  Risks & Disclosures"]
        col_w = (CONTENT_W - 24) / 4
        for i, label in enumerate(sections):
            text(c, 48 + i * col_w, box_y + 34, label, SANS, 5.8, SLATE)
    else:
        sections = [
            "01  Executive Summary", "02  Performance Review", "03  Returns & Calendar", "04  Risk & Exposure",
            "05  Portfolio & Holdings", "06  Cash & Collateral", "07  Trading, Costs & Ops", "08  Methodology",
            "09  Risks & Governance", "10  Important Information",
        ]
        col_w = (CONTENT_W - 24) / 5
        for i, label in enumerate(sections):
            row, col = divmod(i, 5)
            text(c, 48 + col * col_w, box_y + 33 + row * 13, label, SANS, 5.8, SLATE)
    draw_footer(c, page_no, total, run_id=data.run_id)


# ---------------------------------------------------------------------------------------------
def page_performance(c, data: ReportData, page_no: int, total: int) -> None:
    draw_interior_background(c)
    draw_header(c, "Performance Review")
    y = page_title(
        c, "Performance Review",
        "Compare net strategy returns with the benchmark across standard horizons and examine "
        "risk-adjusted performance, drawdown behaviour and market sensitivity.",
        eyebrow="02 / PERFORMANCE REVIEW",
    )
    left_w = 252
    right_x = 308
    right_w = CONTENT_W - (right_x - 36)
    # Period returns left
    section_heading(c, 36, y, "Period returns (%)")
    pcols = (
        [{"label": "Period", "weight": 1.55, "align": "left"},
         {"label": "Strategy", "weight": 1.0, "align": "right"},
         {"label": "Benchmark", "weight": 1.0, "align": "right"},
         {"label": "Active", "weight": 1.0, "align": "right"}]
        if data.has_benchmark else
        [{"label": "Period", "weight": 1.6, "align": "left"},
         {"label": "Strategy", "weight": 1.0, "align": "right"}]
    )
    y_left = draw_table(
        c, 36, y + 12, left_w, pcols, period_returns_rows(data, with_benchmark=data.has_benchmark),
        font_size=7.0, row_height=14.8, header_height=17,
    )
    # Calendar chart right
    section_heading(c, right_x, y, "Calendar-year returns (%)", right_note="Paired bars" if data.has_benchmark else None, width=right_w)
    try:
        cal_buf = charts.calendar_returns_chart(data, right_w, 130, show_excess=False)
    except Exception:
        cal_buf = None
    _draw_or_note(c, cal_buf, right_x, y + 12, right_w, 130)
    y_right = y + 152
    note = "Strategy in orange, benchmark in light blue." if data.has_benchmark else "Strategy net returns by calendar year."
    text(c, right_x, y_right - 6, note, SANS, 5.8, MUTED)

    y = max(y_left, y_right) + 18
    section_heading(c, 36, y, "Detailed performance and risk statistics")
    stats_cols = (
        [{"label": "Statistic", "weight": 2.9, "align": "left"},
         {"label": "Strategy", "weight": 1.0, "align": "right"},
         {"label": "Benchmark", "weight": 1.0, "align": "right"}]
        if data.has_benchmark else
        [{"label": "Statistic", "weight": 2.9, "align": "left"},
         {"label": "Strategy", "weight": 1.0, "align": "right"}]
    )
    y = draw_table(
        c, 36, y + 12, CONTENT_W, stats_cols, detailed_stats_rows(data, with_benchmark=data.has_benchmark),
        font_size=6.8, header_height=16.5, row_height=13.4, header_bg=NAVY,
    )
    y += 16
    if data.has_benchmark:
        left_bottom_w = 252
        section_heading(c, 36, y, "Relative and ex-post attribution")
        rel_cols = [
            {"label": "Statistic", "weight": 1.45, "align": "left"},
            {"label": "Value", "weight": 0.8, "align": "right"},
            {"label": "Statistic", "weight": 1.45, "align": "left"},
            {"label": "Value", "weight": 0.8, "align": "right"},
        ]
        draw_table(
            c, 36, y + 12, left_bottom_w, rel_cols, relative_table_rows(data),
            font_size=6.3, row_height=13.0, header_bg=None, header_color=NAVY, zebra=True,
        )
        section_heading(c, right_x, y, "Performance commentary")
        y_r = paragraph(c, right_x, y + 12, right_w, esc(performance_commentary(data)), "body_small")
        y_r = callout(
            c, right_x, y_r + 10, right_w, "Benchmark note",
            "Comparison is index-level using the point-in-time index series aligned to portfolio NAV dates. "
            "Norgate does not provide daily constituent weights, so this is not a weighted attribution.",
            fill=CARD_BLUE, accent=ORANGE, height=66,
        )
    else:
        section_heading(c, 36, y, "Performance commentary")
        paragraph(c, 36, y + 12, 310, esc(performance_commentary(data)), "body_small")
        callout(
            c, 362, y, CONTENT_W - (362 - 36), "No benchmark attached",
            "This run used fixed symbols rather than a point-in-time index universe, so only absolute "
            "return and risk statistics are shown. Add an index universe to enable benchmark comparisons.",
            fill=CARD_BLUE, accent=ORANGE, height=76,
        )
    draw_footer(c, page_no, total, run_id=data.run_id)


# ---------------------------------------------------------------------------------------------
def _monthly_distribution(data: ReportData) -> list[list[Any]]:
    vals: list[float] = []
    if data.monthly is not None and not data.monthly.empty:
        arr = data.monthly.to_numpy(dtype=float, na_value=np.nan).ravel()
        vals = [float(v) for v in arr if np.isfinite(v)]
    if not vals:
        return [["Positive / negative months", "—"], ["Best / worst month", "—"], ["Average month", "—"]]
    pos = sum(1 for v in vals if v > 0)
    neg = sum(1 for v in vals if v < 0)
    best = max(vals)
    worst = min(vals)
    return [
        ["Positive / negative months", f"{pos} / {neg}"],
        ["Positive month rate", fmt_pct(pos / len(vals), 1)],
        ["Best month", fmt_signed_pct(best, 1)],
        ["Worst month", fmt_signed_pct(worst, 1)],
        ["Average month", fmt_signed_pct(float(np.mean(vals)), 2)],
        ["Monthly volatility (avg)", fmt_pct(float(np.std(vals)) if len(vals) > 1 else None, 1)],
    ]


def page_returns(c, data: ReportData, page_no: int, total: int) -> None:
    draw_interior_background(c)
    draw_header(c, "Returns & Calendar Analysis")
    y = page_title(
        c, "Returns & Calendar Analysis",
        "Examine the consistency and path of monthly and calendar-year returns against the benchmark, "
        "including the pattern of positive and negative periods.",
        eyebrow="03 / RETURN PATH",
    )
    # Top: calendar chart left, calendar table + note right
    chart_w = 300
    right_x = 356
    right_w = CONTENT_W - (right_x - 36)
    section_heading(c, 36, y, "Calendar-year returns with excess vs benchmark" if data.has_benchmark else "Calendar-year returns")
    try:
        cal = charts.calendar_returns_chart(data, chart_w, 178, show_excess=data.has_benchmark)
    except Exception:
        cal = None
    _draw_or_note(c, cal, 36, y + 12, chart_w, 178)
    text(c, 36, y + 202, "Orange bars: strategy. Light blue bars: benchmark. Bottom strip: excess return in percentage points.", SANS, 5.7, MUTED)

    section_heading(c, right_x, y, "Calendar-year return table", right_note="Net returns", width=right_w)
    ann = data.annual_returns
    if data.has_benchmark:
        cols = [
            {"label": "Year", "weight": 0.85, "align": "left"},
            {"label": "Strategy", "weight": 1.0, "align": "right"},
            {"label": "Bench", "weight": 1.0, "align": "right"},
            {"label": "Active", "weight": 1.0, "align": "right"},
        ]
        rows = []
        for a in ann[-10:]:
            rows.append([
                str(a["year"]),
                fmt_signed_pct(a.get("strategy"), 1),
                fmt_signed_pct(a.get("benchmark"), 1),
                fmt_signed_pct(a.get("active"), 1),
            ])
    else:
        cols = [
            {"label": "Year", "weight": 0.9, "align": "left"},
            {"label": "Strategy", "weight": 1.1, "align": "right"},
        ]
        rows = [[str(a["year"]), fmt_signed_pct(a.get("strategy"), 1)] for a in ann[-10:]]
    y_after_table = draw_table(
        c, right_x, y + 12, right_w, cols, rows,
        font_size=6.6, row_height=13.2, header_height=16.2,
        empty_message="Calendar-year returns require at least one completed month.",
    )
    # Top right note card
    note_body = (
        f"Positive calendar years: {sum(1 for a in ann if (a.get('strategy') or 0) > 0)} of {len(ann)}. "
        "Calendar-year figures for the final year are year-to-date through the period end."
        if ann else "No calendar-year returns were captured for this period."
    )
    if y_after_table < y + 154:
        callout(c, right_x, max(y_after_table + 10, y + 142), right_w, "Return pattern", note_body, height=58)
    # Heatmaps
    heat_y = y + 228
    if data.has_benchmark:
        heat_w = (CONTENT_W - 16) / 2
        left_bottom = draw_heatmap(
            c, 36, heat_y, heat_w, data.monthly,
            title="Monthly portfolio returns (%)", row_height=13.0, max_years=10,
        )
        right_bottom = draw_heatmap(
            c, 36 + heat_w + 16, heat_y, heat_w, data.benchmark_monthly,
            title="Monthly benchmark returns (%)", row_height=13.0, max_years=10,
        )
        after_heat = max(left_bottom, right_bottom)
    else:
        after_heat = draw_heatmap(
            c, 36, heat_y, CONTENT_W, data.monthly,
            title="Monthly portfolio returns (%)", row_height=13.4, max_years=10,
        )
    bottom_y = max(after_heat + 16, heat_y + 78)
    section_heading(c, 36, bottom_y, "Monthly return distribution")
    dist_cols = [
        {"label": "Measure", "weight": 1.7, "align": "left"},
        {"label": "Value", "weight": 1.0, "align": "right"},
    ]
    draw_table(
        c, 36, bottom_y + 12, 252, dist_cols, _monthly_distribution(data),
        font_size=6.7, row_height=13.4, header_bg=None, header_color=NAVY,
    )
    callout(
        c, 308, bottom_y, CONTENT_W - (308 - 36), "Calendar analysis notes",
        esc(returns_note(data)),
        fill=CARD_BLUE, accent=ORANGE, height=90,
    )
    draw_footer(c, page_no, total, run_id=data.run_id)


# ---------------------------------------------------------------------------------------------
def page_risk(c, data: ReportData, page_no: int, total: int) -> None:
    draw_interior_background(c)
    draw_header(c, "Risk & Exposure Analytics")
    y = page_title(
        c, "Risk & Exposure Analytics",
        "Understand the risk distribution, drawdown behaviour and how long, short, futures and cash "
        "exposures evolved through the period.",
        eyebrow="04 / RISK & EXPOSURE",
    )
    metrics = [
        {"label": "Annualized volatility", "value": fmt_pct(data.metric("annualized_vol"), 1),
         "sub": f"Benchmark {fmt_pct(data.bm_metrics.get('annualized_vol'), 1)}" if data.has_benchmark else "Daily returns, ann."},
        {"label": "Beta vs benchmark", "value": fmt_ratio(data.comparison.get("beta")),
         "sub": f"Tracking error {fmt_pct(data.comparison.get('tracking_error'), 1)}" if data.has_benchmark else "No benchmark"},
        {"label": "Maximum drawdown", "value": fmt_pct(data.metric("max_drawdown"), 1),
         "sub": f"Benchmark {fmt_pct(data.bm_metrics.get('max_drawdown'), 1)}" if data.has_benchmark else "Peak-to-trough"},
        {"label": "Historical VaR 95%", "value": fmt_pct(data.metric("historical_var_95"), 2),
         "sub": "Daily, historical simulation"},
        {"label": "Historical CVaR 95%", "value": fmt_pct(data.metric("historical_cvar_95"), 2),
         "sub": "Expected shortfall beyond VaR"},
    ]
    y = metric_strip(c, 36, y, CONTENT_W, metrics, value_size=12.5)
    section_heading(c, 36, y + 16, "Exposure profile through time", right_note="Long, short, futures and cash as % of NAV", width=CONTENT_W)
    try:
        exp_buf = charts.exposure_chart(data, CONTENT_W, 190)
    except Exception:
        exp_buf = None
    _draw_or_note(c, exp_buf, 36, y + 28, CONTENT_W, 190, "No exposure history was captured for this run.")
    text(c, 36, y + 230, "Short securities are plotted below zero; long and cash exposures above zero. Futures notional is shown separately.", SANS, 5.7, MUTED)
    bottom_y = y + 244
    left_w = 252
    right_x = 308
    right_w = CONTENT_W - (right_x - 36)
    section_heading(c, 36, bottom_y, "Risk and return distribution")
    left_cols = [
        {"label": "Measure", "weight": 1.7, "align": "left"},
        {"label": "Value", "weight": 1.0, "align": "right"},
    ]
    y_l = draw_table(
        c, 36, bottom_y + 12, left_w, left_cols, risk_distribution_rows(data),
        font_size=6.8, row_height=13.6, header_bg=None, header_color=NAVY,
    )
    section_heading(c, right_x, bottom_y, "Exposure and financing statistics")
    y_r = draw_table(
        c, right_x, bottom_y + 12, right_w, left_cols, exposure_stat_rows(data),
        font_size=6.4, row_height=12.5, header_bg=None, header_color=NAVY,
    )
    y_note = max(y_l, y_r) + 12
    callout(
        c, 36, y_note, CONTENT_W, "Risk interpretation",
        "Risk metrics are computed from net daily returns with a 0% risk-free rate unless otherwise stated. "
        "Exposure statistics reflect simulated daily ledger balances and can change with financing, collateral "
        "and cash-management flows as well as with security positions.",
        fill=CARD_BLUE, accent=ORANGE, height=54,
    )
    draw_footer(c, page_no, total, run_id=data.run_id)


# ---------------------------------------------------------------------------------------------
def page_holdings(c, data: ReportData, page_no: int, total: int) -> None:
    draw_interior_background(c)
    draw_header(c, "Portfolio Composition & Holdings")
    y = page_title(
        c, "Portfolio Composition & Holdings",
        "Show what the strategy owns at the final date: allocation, concentration and the largest "
        "long and short positions in the book.",
        eyebrow="05 / PORTFOLIO & HOLDINGS",
    )
    conc = data.concentration
    metrics = [
        {"label": "Positions held", "value": fmt_int(conc.get("positions", data.holdings_count)),
         "sub": f"Long / short {conc.get('long_positions', 0)} / {conc.get('short_positions', 0)}"},
        {"label": "Top 10 concentration", "value": fmt_pct(conc.get("top10_pct_gross"), 1), "sub": "% of gross exposure"},
        {"label": "Largest position", "value": fmt_pct(conc.get("largest_position_pct_nav"), 1), "sub": "% of NAV"},
        {"label": "Gross exposure", "value": fmt_pct(conc.get("gross_exposure_pct_nav"), 1), "sub": "Final date, % of NAV"},
        {"label": "Cash & equivalents", "value": fmt_pct(conc.get("net_cash_pct_nav"), 1), "sub": "Final date, % of NAV"},
    ]
    y = metric_strip(c, 36, y, CONTENT_W, metrics, value_size=12.5)
    left_w = 252
    right_x = 308
    right_w = CONTENT_W - (right_x - 36)
    top_y = y + 16
    section_heading(c, 36, top_y, "Allocation as % of NAV")
    try:
        alloc = charts.allocation_chart(data, left_w, 148)
    except Exception:
        alloc = None
    _draw_or_note(c, alloc, 36, top_y + 12, left_w, 148, "No holdings allocation was captured for the final date.")
    text(c, 36, top_y + 174, f"As of {esc(str(data.latest_holdings_date or data.period_end))}; cash includes restricted collateral.", SANS, 5.7, MUTED)
    section_heading(c, right_x, top_y, "Composition buckets")
    alloc_cols = [
        {"label": "Bucket", "weight": 1.9, "align": "left"},
        {"label": "Value (base)", "weight": 1.0, "align": "right"},
        {"label": "Weight", "weight": 0.7, "align": "right"},
    ]
    y_r = draw_table(
        c, right_x, top_y + 12, right_w, alloc_cols, allocation_table_rows(data),
        font_size=6.5, row_height=13.2, header_height=16,
        empty_message="No final-date holdings allocation was captured.",
    )
    section_heading(c, right_x, y_r + 14, "Concentration & position statistics")
    conc_rows = [
        ["Number of positions", str(conc.get("positions", data.holdings_count))],
        ["Long / short positions", f"{conc.get('long_positions', 0)} / {conc.get('short_positions', 0)}"],
        ["Top 10 (% of gross exposure)", fmt_pct(conc.get("top10_pct_gross"), 1)],
        ["Largest position (% of NAV)", fmt_pct(conc.get("largest_position_pct_nav"), 1)],
    ]
    y_r2 = draw_table(
        c, right_x, y_r + 26, right_w, [{"label": "Measure", "weight": 1.7, "align": "left"}, {"label": "Value", "weight": 1.0, "align": "right"}],
        conc_rows, font_size=6.5, row_height=13.0, header_bg=None, header_color=NAVY,
    )
    table_y = max(top_y + 194, y_r2 + 14)
    section_heading(c, 36, table_y, f"Top holdings as of {esc(str(data.latest_holdings_date or data.period_end))}", right_note="Sorted by absolute market value", width=CONTENT_W)
    h_cols = [
        {"label": "Symbol", "weight": 1.05, "align": "left"},
        {"label": "Asset", "weight": 0.62, "align": "left"},
        {"label": "Side", "weight": 0.55, "align": "left"},
        {"label": "Quantity", "weight": 0.85, "align": "right"},
        {"label": "CCY", "weight": 0.45, "align": "left"},
        {"label": "Price", "weight": 0.7, "align": "right"},
        {"label": "Weight", "weight": 0.7, "align": "right"},
        {"label": "Value (base)", "weight": 0.9, "align": "right"},
    ]
    rows = holdings_rows(data, limit=15)
    y_tbl = draw_table(
        c, 36, table_y + 12, CONTENT_W, h_cols, rows,
        font_size=6.6, row_height=13.7, header_height=16.5,
        empty_message="No holdings were captured for the final date (this can be a valid all-cash run).",
    )
    note = f"Showing the {min(15, data.holdings_count)} largest positions of {data.holdings_count}; complete daily holdings are available in the data export." if data.holdings_count > 15 else portfolio_commentary(data)
    text(c, 36, y_tbl + 12, note, SANS, 5.9, MUTED)
    draw_footer(c, page_no, total, run_id=data.run_id)


# ---------------------------------------------------------------------------------------------
def page_cash(c, data: ReportData, page_no: int, total: int) -> None:
    draw_interior_background(c)
    draw_header(c, "Cash, Collateral & Financing Operations")
    y = page_title(
        c, "Cash, Collateral & Financing Operations",
        "Break down cash by currency, restricted short collateral, parked cash, futures margin and "
        "the financing position at period end.",
        eyebrow="06 / CASH & FINANCING",
    )
    cash_date = data.cash_latest_date or data.period_end
    section_heading(c, 36, y, f"Cash and collateral composition by currency ({esc(str(cash_date))})")
    cash_cols = [
        {"label": "CCY", "weight": 0.5, "align": "left"},
        {"label": "Operating", "weight": 0.95, "align": "right"},
        {"label": "Restricted collateral", "weight": 1.2, "align": "right"},
        {"label": "Parked (swept)", "weight": 0.95, "align": "right"},
        {"label": "Futures margin", "weight": 0.95, "align": "right"},
        {"label": "Free / available", "weight": 0.95, "align": "right"},
        {"label": "Total cash", "weight": 0.95, "align": "right"},
        {"label": "Base value", "weight": 0.95, "align": "right"},
    ]
    y = draw_table(
        c, 36, y + 12, CONTENT_W, cash_cols, cash_table_rows(data),
        font_size=6.3, row_height=13.2, header_height=21,
        empty_message="No cash history was captured for this run.",
    )
    y = paragraph(c, 36, y + 12, CONTENT_W, cash_definitions_html(), "body_small") + 14
    # Two-column bottom
    left_w = 252
    right_x = 308
    right_w = CONTENT_W - (right_x - 36)
    section_heading(c, 36, y, "Financing and margin position (final date)")
    last = data.latest_exposure or {}
    fin_rows = [
        ["NAV", fmt_money(last.get("nav"), data.base_currency, compact=True)],
        ["Cash & equivalents", fmt_money(last.get("cash"), data.base_currency, compact=True)],
        ["Operating cash", fmt_money(last.get("operating_cash"), data.base_currency, compact=True)],
        ["Parked (swept) cash", fmt_money(last.get("parked_cash"), data.base_currency, compact=True)],
        ["Restricted collateral", fmt_money(last.get("restricted_cash"), data.base_currency, compact=True)],
        ["Futures margin deposit", fmt_money(last.get("futures_margin_deposit"), data.base_currency, compact=True)],
        ["Margin loan / debt", fmt_money(last.get("margin_loan"), data.base_currency, compact=True)],
        ["Short borrow payable", fmt_money(last.get("short_borrow_payable"), data.base_currency, compact=True)],
        ["Gross exposure", fmt_money(last.get("gross_exposure"), data.base_currency, compact=True)],
    ]
    y_l = draw_table(
        c, 36, y + 12, left_w,
        [{"label": "Balance sheet item", "weight": 1.7, "align": "left"}, {"label": "Value (base)", "weight": 1.0, "align": "right"}],
        fin_rows, font_size=6.7, row_height=13.4, header_bg=None, header_color=NAVY,
        empty_message="No exposure snapshot was captured for the final date.",
    )
    y_l = callout(
        c, 36, y_l + 12, left_w, "Financing note", esc(cash_commentary(data)),
        fill=CARD_BLUE, accent=ORANGE, height=64,
    )
    section_heading(c, right_x, y, "Cash subaccounts", right_note=f"{len(data.cash_subaccounts)} active", width=right_w)
    sub_cols = [
        {"label": "Account", "weight": 1.25, "align": "left"},
        {"label": "Symbol", "weight": 1.0, "align": "left"},
        {"label": "CCY", "weight": 0.45, "align": "left"},
        {"label": "Balance (base)", "weight": 0.95, "align": "right"},
    ]
    sub_rows = []
    for kind, sym, ccy, _local, base in subaccount_rows(data, limit=8):
        sub_rows.append([kind, sym, ccy, base])
    y_r = draw_table(
        c, right_x, y + 12, right_w, sub_cols, sub_rows,
        font_size=6.3, row_height=12.8, header_height=16.5,
        empty_message="No restricted collateral or futures margin subaccounts on the final date.",
    )
    section_heading(c, right_x, y_r + 14, "Cash management settings")
    s = data.settings or {}
    setting_rows = [
        ["Minimum free-cash floor", fmt_pct(s.get("min_cash_pct"), 1) if s.get("min_cash_pct") is not None else "—"],
        ["Allow margin / revolver", f"{'Yes' if s.get('allow_margin') else 'No'} / {'Yes' if s.get('allow_revolver') else 'No'}"],
        ["Cash sweep enabled", "Yes" if s.get("cash_sweep_enabled") else "No"],
        ["Auto-repay margin debt", "Yes" if s.get("auto_repay_margin") else "No"],
        ["Short collateral ratio", fmt_pct(s.get("short_collateral_ratio"), 1) if s.get("short_collateral_ratio") is not None else "—"],
        ["Short borrow bps (annual)", fmt_num(s.get("short_borrow_bps"), 1)],
    ]
    draw_table(
        c, right_x, y_r + 26, right_w,
        [{"label": "Setting", "weight": 1.55, "align": "left"}, {"label": "Value", "weight": 1.0, "align": "right"}],
        setting_rows, font_size=6.4, row_height=12.8, header_bg=None, header_color=NAVY,
    )
    draw_footer(c, page_no, total, run_id=data.run_id)


# ---------------------------------------------------------------------------------------------
def page_trading_costs(c, data: ReportData, page_no: int, total: int) -> None:
    draw_interior_background(c)
    draw_header(c, "Trading Activity, Costs & Operations")
    y = page_title(
        c, "Trading Activity, Costs & Operations",
        "Review trading intensity, order outcomes, ledger events and the modelled cost drag on "
        "returns, with the full detail available in the data export.",
        eyebrow="07 / TRADING & COSTS",
    )
    a = data.activity
    metrics = [
        {"label": "Fills", "value": fmt_int(a.get("fills")), "sub": "Simulated auction fills"},
        {"label": "Rejected orders", "value": fmt_int(a.get("rejected")), "sub": "Policy / eligibility filters"},
        {"label": "Trading days", "value": fmt_int(a.get("trading_days")), "sub": "Period observations"},
        {"label": "Events logged", "value": fmt_int(len(data.events)), "sub": "Corporate / ledger events"},
        {"label": "Ledger balanced", "value": "Yes" if data.trial_balanced else "No",
         "sub": f"Identity error {fmt_num(data.accounting_identity_error, 4)}"},
    ]
    y = metric_strip(c, 36, y, CONTENT_W, metrics, value_size=12.5)
    left_w = 252
    right_x = 308
    right_w = CONTENT_W - (right_x - 36)
    top_y = y + 16
    section_heading(c, 36, top_y, "Trading and operational activity")
    act_cols = [{"label": "Activity measure", "weight": 1.8, "align": "left"}, {"label": "Value", "weight": 0.9, "align": "right"}]
    y_l = draw_table(
        c, 36, top_y + 12, left_w, act_cols, activity_rows(data),
        font_size=6.8, row_height=13.6, header_bg=None, header_color=NAVY,
    )
    event_y = y_l + 16
    section_heading(c, 36, event_y, "Events and corporate actions")
    ev_rows = [[label, fmt_int(count)] for label, count in data.event_counts[:5]]
    y_ev = draw_table(
        c, 36, event_y + 12, left_w,
        [{"label": "Event type", "weight": 1.8, "align": "left"}, {"label": "Count", "weight": 0.7, "align": "right"}],
        ev_rows, font_size=6.3, row_height=11.6, header_height=14.5, header_bg=None, header_color=NAVY,
        pad_y=1.0,
        empty_message="No ledger events were captured for this run.",
    )
    rej_y = y_ev + 14
    section_heading(c, 36, rej_y, "Rejected orders by reason")
    y_rej = draw_table(
        c, 36, rej_y + 12, left_w,
        [{"label": "Reason", "weight": 1.65, "align": "left"},
         {"label": "Count", "weight": 0.5, "align": "right"},
         {"label": "Share", "weight": 0.55, "align": "right"}],
        rejection_reason_rows(data, limit=5),
        font_size=6.0, row_height=11.2, header_height=14.0, header_bg=None, header_color=NAVY,
        pad_y=0.9,
        empty_message="No rejected orders were recorded in this run.",
    )
    sample_y = y_rej + 12
    section_heading(c, 36, sample_y, "Sample rejected orders")
    y_sample = draw_table(
        c, 36, sample_y + 12, left_w,
        [{"label": "Date", "weight": 0.9, "align": "left"},
         {"label": "Symbol", "weight": 0.95, "align": "left"},
         {"label": "Side", "weight": 0.5, "align": "left"},
         {"label": "Qty", "weight": 0.6, "align": "right"},
         {"label": "Reason", "weight": 1.65, "align": "left"}],
        rejected_order_rows(data, limit=3),
        font_size=5.6, row_height=10.0, header_height=13.0, header_bg=None, header_color=NAVY,
        pad_y=0.8, zebra=False,
        empty_message="No rejected orders were recorded in this run.",
    )

    # Complete P&L attribution + balance-sheet reconciliation mini-report: P&L components,
    # net P&L total, assets, liabilities, NAV and equity bridge with an explicit check.
    section_heading(c, right_x, top_y, "P&L attribution & NAV reconciliation")
    pnl_cols = [
        {"label": "Component", "weight": 1.75, "align": "left"},
        {"label": "Amount", "weight": 0.95, "align": "right"},
        {"label": "% avg NAV", "weight": 0.7, "align": "right"},
    ]
    y_r = draw_table(
        c, right_x, top_y + 12, right_w, pnl_cols,
        pnl_attribution_rows(data),
        font_size=5.8, row_height=10.4, header_height=15.0, header_bg=NAVY, pad_y=1.1,
        empty_message="No P&L attribution was captured for this run.",
    )
    y_bottom = max(y_sample, y_r) + 8
    avg_nav = safe_float(data.pnl_attribution.get("avg_nav")) if isinstance(data.pnl_attribution, dict) else None
    commentary = (
        f"{pnl_attribution_commentary(data)} "
        f"Average NAV over the period was {fmt_money(avg_nav, data.base_currency, compact=True)}."
    )
    callout(
        c, 36, min(max(y_bottom, 664), 700), CONTENT_W, "P&L attribution and reconciliation commentary",
        esc(commentary), fill=CARD_BLUE, accent=ORANGE, height=74,
    )
    draw_footer(c, page_no, total, run_id=data.run_id)


# ---------------------------------------------------------------------------------------------
def _method_item(c, x: float, y_top: float, width: float, idx: int, title: str, body: str) -> float:
    circle_dot(c, x + 4, y_top + 5, 2.1, ORANGE)
    text(c, x + 13, y_top + 9, f"{idx:02d}  {title}", SANS_BOLD, 7.6, NAVY)
    y = paragraph(c, x + 13, y_top + 18, width - 13, esc(body), "body_small") + 14
    return y


def page_methodology(c, data: ReportData, page_no: int, total: int) -> None:
    draw_interior_background(c)
    draw_header(c, "Methodology & Accounting Assumptions")
    y = page_title(
        c, "Methodology and Accounting Assumptions",
        "Document how signals, execution, accounting, collateral, cash management and benchmarks are "
        "constructed so the Committee can assess model risk and reproducibility.",
        eyebrow="08 / METHODOLOGY",
    )
    items = methodology_items()
    left_w = 252
    right_x = 308
    right_w = CONTENT_W - (right_x - 36)
    y_l = y
    for i in range(2):
        if i < len(items):
            y_l = _method_item(c, 36, y_l, left_w, i + 1, items[i][0], items[i][1])
    y_r = y
    for i in range(2, 4):
        if i < len(items):
            y_r = _method_item(c, right_x, y_r, right_w, i + 1, items[i][0], items[i][1])
    y = max(y_l, y_r) + 4
    section_heading(c, 36, y, "Model configuration and assumptions")
    pairs = settings_assumption_pairs(data)
    rows = []
    mid = (len(pairs) + 1) // 2
    for i in range(mid):
        a = pairs[i]
        b = pairs[i + mid] if i + mid < len(pairs) else ("", "")
        rows.append([a[0], a[1], b[0], b[1]])
    cols = [
        {"label": "Setting", "weight": 1.55, "align": "left"},
        {"label": "Value", "weight": 0.9, "align": "right"},
        {"label": "Setting", "weight": 1.55, "align": "left"},
        {"label": "Value", "weight": 0.9, "align": "right"},
    ]
    y = draw_table(
        c, 36, y + 12, CONTENT_W, cols, rows,
        font_size=6.3, row_height=12.4, header_height=16.0, header_bg=NAVY,
    )
    y += 16
    callout_w = (CONTENT_W - 16) / 2
    callout(
        c, 36, y, callout_w, "Data lineage & reproducibility",
        "Each run is computed from Norgate Data fetched into memory; no vendor market-data history is persisted "
        "or embedded in this report. App-owned settings, request parameters, trades, daily holdings, cash, events "
        "and the double-entry ledger are stored in the latest-run artifact and available in the CSV/Excel export.",
        fill=CARD_BLUE, accent=ORANGE, height=82,
    )
    callout(
        c, 36 + callout_w + 16, y, callout_w, "Benchmark construction & scope",
        "Where an index universe has a Norgate index series, the benchmark is aligned to portfolio NAV dates and "
        "compared on a total-return or price-index basis. Norgate exposes point-in-time membership but not daily "
        "constituent weights, so benchmark-relative results are index-level rather than a weighted attribution.",
        fill=CARD_BLUE, accent=ORANGE, height=82,
    )
    draw_footer(c, page_no, total, run_id=data.run_id)


# ---------------------------------------------------------------------------------------------
def page_risks_governance(c, data: ReportData, page_no: int, total: int) -> None:
    draw_interior_background(c)
    draw_header(c, "Key Risks, Governance & Implementation")
    y = page_title(
        c, "Key Risks, Governance & Implementation",
        "Set out the principal risks, governance checks and practical steps required before any live "
        "capital is allocated.",
        eyebrow="09 / RISKS & GOVERNANCE",
    )
    left_w = 304
    right_x = 356
    right_w = CONTENT_W - (right_x - 36)
    risks = risk_items()
    y_l = y
    for i, (title, body) in enumerate(risks):
        text(c, 36, y_l + 8, title, SANS_BOLD, 7.5, NAVY)
        # numbered/dot accent in the margin
        c.setFillColor(hx(ORANGE))
        c.rect(36, PAGE_H - (y_l + 10), 3.2, 7.0, stroke=0, fill=1)
        y_l = paragraph(c, 46, y_l + 17, left_w - 10, esc(body), "body_small") + 11
    section_heading(c, right_x, y, "Governance and implementation")
    y_r = paragraph(c, right_x, y + 12, right_w, esc(governance_text(data)), "body_small") + 12
    checklist = [
        "Confirm mandate, risk appetite, leverage and liquidity limits.",
        "Validate data lineage, execution assumptions and benchmark choice.",
        "Reconcile the daily ledger, holdings, cash and collateral.",
        "Run a live paper-trading period and independent model review.",
    ]
    y_r = bullet_list(c, right_x, y_r, right_w, checklist, bullet_color=ORANGE, style="body_small", gap=4.0, square=True)
    y_r += 8
    y_r = callout(
        c, right_x, y_r, right_w, "Recommendation",
        "Proceed to paper-trading validation and confirm the risk budget with the Investment Committee. "
        "No live capital is proposed in this report.",
        fill=WARN_BG, accent=ORANGE, title_color="#6B4E08", height=62,
    )
    y_bottom = max(y_l, y_r) + 14
    callout(
        c, 36, min(y_bottom, 650), CONTENT_W, "Committee decision requested",
        "Note the simulated status and model limitations; confirm risk appetite, leverage and liquidity parameters; "
        "approve a paper-trading validation period and independent review of data, execution and accounting "
        "assumptions before any capital allocation is considered. Full disclosures follow on the next page.",
        fill=CARD_BLUE, accent=ORANGE, height=68,
    )
    draw_footer(c, page_no, total, run_id=data.run_id)


# ---------------------------------------------------------------------------------------------
def page_important_information(c, data: ReportData, page_no: int, total: int) -> None:
    draw_interior_background(c)
    draw_header(c, "Important Information")
    y = page_title(
        c, "Important Information",
        "Read the simulated-performance disclaimer, data attribution, limitations and confidentiality "
        "terms before using this report or relying on any figure in it.",
        eyebrow="10 / IMPORTANT INFORMATION",
    )
    y = callout(
        c, 36, y, CONTENT_W, "SIMULATED / HYPOTHETICAL PERFORMANCE",
        "This document is a simulated backtest prepared for discussion purposes only. It does not represent actual "
        "trading results and is not an offer or solicitation. See the detailed disclosures below.",
        fill=WARN_BG, accent=ORANGE, title_color="#6B4E08", height=58,
    )
    y += 18
    sections = important_information_sections()
    left_w = 252
    right_x = 308
    right_w = CONTENT_W - (right_x - 36)
    y_l = y
    for title, body in sections[:3]:
        text(c, 36, y_l + 9, title, SANS_BOLD, 7.5, NAVY)
        y_l = paragraph(c, 36, y_l + 18, left_w, esc(body), "body_small") + 12
    y_r = y
    for title, body in sections[3:]:
        text(c, right_x, y_r + 9, title, SANS_BOLD, 7.5, NAVY)
        y_r = paragraph(c, right_x, y_r + 18, right_w, esc(body), "body_small") + 12
    y = max(y_l, y_r) + 8
    # Report identification panel
    box(c, 36, y, CONTENT_W, 112, fill=CARD_BLUE, radius=3)
    text(c, 48, y + 16, "REPORT IDENTIFICATION", SANS_BOLD, 6.5, BLUE, charspace=0.45)
    left_rows = [
        ("Run identifier", data.run_id),
        ("Report generated", data.generated_at),
        ("Strategy", data.name),
    ]
    right_rows = [
        ("Review period", f"{data.period_start} to {data.period_end}"),
        ("Base currency / benchmark", f"{data.base_currency} / {data.benchmark_short if data.has_benchmark else 'None'}"),
        ("Accounting basis", "Double-entry ledger; whole shares / integer futures"),
    ]
    leader_rows(c, 48, y + 25, 235, left_rows, row_h=20.0, label_size=6.2, value_size=6.2)
    leader_rows(c, 312, y + 25, 235, right_rows, row_h=20.0, label_size=6.2, value_size=6.2)
    text(
        c, 36, min(y + 132, 758),
        "Data source: Norgate Data (fetched into memory per run). Report engine: Heimdall Portfolio Terminal. "
        "No vendor market-data history is stored by the application.",
        SANS, 5.9, MUTED,
    )
    draw_footer(c, page_no, total, run_id=data.run_id)


BOARD_PAGES = [
    page_executive,
    page_performance,
    page_returns,
    page_risk,
    page_holdings,
    page_cash,
    page_trading_costs,
    page_methodology,
    page_risks_governance,
    page_important_information,
]
