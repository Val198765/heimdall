"""Four-page Investment Committee pack.

1. Executive Summary (shared dashboard)
2. Performance Review & Returns
3. Portfolio, Cash & Costs
4. Risks, Governance & Important Information
"""

from __future__ import annotations

from app.accounting.pdf_report import charts
from app.accounting.pdf_report.components import (
    bullet_list,
    callout,
    draw_footer,
    draw_header,
    draw_interior_background,
    draw_table,
    metric_strip,
    page_title,
    paragraph,
    rule,
    section_heading,
    text,
)
from app.accounting.pdf_report.content import (
    governance_text,
    important_information_sections,
    performance_commentary,
    risk_items,
)
from app.accounting.pdf_report.data import ReportData
from app.accounting.pdf_report.formatting import (
    esc,
    fmt_int,
    fmt_pct,
    fmt_ratio,
)
from app.accounting.pdf_report.helpers import (
    allocation_table_rows,
    cash_table_rows,
    detailed_stats_rows,
    holdings_rows,
    period_returns_rows,
    pnl_attribution_rows,
    relative_table_rows,
)
from app.accounting.pdf_report.pages_board import (
    _draw_or_note,
    page_executive,
)
from app.accounting.pdf_report.theme import (
    CONTENT_W,
    MUTED,
    NAVY,
    ORANGE,
    RULE,
    SANS,
    SANS_BOLD,
    WARN_BG,
)


def _ic_performance(c, data: ReportData, page_no: int, total: int) -> None:
    draw_interior_background(c)
    draw_header(c, "Performance Review & Returns")
    y = page_title(
        c, "Performance Review & Returns",
        "Condense the return record: period and calendar returns, risk-adjusted performance and "
        "benchmark comparison on a single committee page.",
        eyebrow="02 / PERFORMANCE & RETURNS",
    )
    left_w = 252
    right_x = 308
    right_w = CONTENT_W - (right_x - 36)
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
    y_l = draw_table(
        c, 36, y + 12, left_w, pcols, period_returns_rows(data, with_benchmark=data.has_benchmark),
        font_size=6.8, row_height=14.0, header_height=16.5,
    )
    section_heading(c, right_x, y, "Calendar-year returns with excess", right_note="Paired bars", width=right_w)
    try:
        cal = charts.calendar_returns_chart(data, right_w, 146, show_excess=data.has_benchmark)
    except Exception:
        cal = None
    _draw_or_note(c, cal, right_x, y + 12, right_w, 146)
    y = max(y_l, y + 164) + 12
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
        font_size=6.7, header_height=16.0, row_height=12.8,
    )
    y += 14
    if data.has_benchmark:
        section_heading(c, 36, y, "Relative and ex-post attribution")
        rel_cols = [
            {"label": "Statistic", "weight": 1.45, "align": "left"},
            {"label": "Value", "weight": 0.8, "align": "right"},
            {"label": "Statistic", "weight": 1.45, "align": "left"},
            {"label": "Value", "weight": 0.8, "align": "right"},
        ]
        draw_table(
            c, 36, y + 12, 252, rel_cols, relative_table_rows(data),
            font_size=6.2, row_height=12.4, header_bg=None, header_color=NAVY,
        )
        section_heading(c, right_x, y, "Performance commentary")
        paragraph(c, right_x, y + 12, right_w, esc(performance_commentary(data)), "body_small")
    else:
        section_heading(c, 36, y, "Performance commentary")
        paragraph(c, 36, y + 12, 280, esc(performance_commentary(data)), "body_small")
    draw_footer(c, page_no, total, run_id=data.run_id)


def _ic_portfolio_cash_costs(c, data: ReportData, page_no: int, total: int) -> None:
    draw_interior_background(c)
    draw_header(c, "Portfolio, Cash & Costs")
    y = page_title(
        c, "Portfolio, Cash & Costs",
        "Summarize the final book, allocation, cash and collateral position, financing and the "
        "modelled cost drag on returns.",
        eyebrow="03 / PORTFOLIO, CASH & COSTS",
    )
    conc = data.concentration
    metrics = [
        {"label": "Positions", "value": fmt_int(conc.get("positions", data.holdings_count)),
         "sub": f"Long / short {conc.get('long_positions', 0)} / {conc.get('short_positions', 0)}"},
        {"label": "Top 10 concentration", "value": fmt_pct(conc.get("top10_pct_gross"), 1), "sub": "% of gross exposure"},
        {"label": "Gross exposure", "value": fmt_pct(conc.get("gross_exposure_pct_nav"), 1), "sub": "Final date, % of NAV"},
        {"label": "Cash & equivalents", "value": fmt_pct(conc.get("net_cash_pct_nav"), 1), "sub": "Final date, % of NAV"},
        {"label": "Sharpe ratio", "value": fmt_ratio(data.metric("sharpe")), "sub": "Net returns, risk-free 0%"},
    ]
    y = metric_strip(c, 36, y, CONTENT_W, metrics, value_size=12.5)
    left_w = 252
    right_x = 308
    right_w = CONTENT_W - (right_x - 36)
    top_y = y + 14
    section_heading(c, 36, top_y, "Allocation as % of NAV")
    try:
        alloc = charts.allocation_chart(data, left_w, 142)
    except Exception:
        alloc = None
    _draw_or_note(c, alloc, 36, top_y + 12, left_w, 142)
    section_heading(c, right_x, top_y, "Composition buckets")
    y_r = draw_table(
        c, right_x, top_y + 12, right_w,
        [{"label": "Bucket", "weight": 1.9, "align": "left"},
         {"label": "Value", "weight": 1.0, "align": "right"},
         {"label": "Weight", "weight": 0.7, "align": "right"}],
        allocation_table_rows(data), font_size=6.3, row_height=12.5, header_height=15.5,
        empty_message="No final-date allocation was captured.",
    )
    section_heading(c, right_x, y_r + 12, "Concentration and position statistics")
    conc_rows = [
        ["Number of positions", str(conc.get("positions", data.holdings_count))],
        ["Long / short", f"{conc.get('long_positions', 0)} / {conc.get('short_positions', 0)}"],
        ["Top 10 (% of gross)", fmt_pct(conc.get("top10_pct_gross"), 1)],
        ["Largest position (% of NAV)", fmt_pct(conc.get("largest_position_pct_nav"), 1)],
    ]
    y_r2 = draw_table(
        c, right_x, y_r + 24, right_w,
        [{"label": "Measure", "weight": 1.65, "align": "left"}, {"label": "Value", "weight": 0.9, "align": "right"}],
        conc_rows, font_size=6.4, row_height=12.4, header_bg=None, header_color=NAVY,
    )
    cash_y = max(top_y + 164, y_r2 + 12)
    section_heading(c, 36, cash_y, "Cash and collateral composition by currency", right_note=f"As of {esc(str(data.cash_latest_date or data.period_end))}", width=CONTENT_W)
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
    y_cash = draw_table(
        c, 36, cash_y + 12, CONTENT_W, cash_cols, cash_table_rows(data),
        font_size=6.1, row_height=12.6, header_height=20,
        empty_message="No cash history was captured for this run.",
    )
    text(
        c, 36, y_cash + 12,
        "Operating = unrestricted asset:cash; restricted collateral = per-short subaccounts; parked cash is liquid; "
        "futures margin is shown separately. Full definitions follow in the board review.",
        SANS, 5.8, MUTED,
    )
    bottom_y = y_cash + 24
    section_heading(c, 36, bottom_y, "Top holdings")
    h_cols = [
        {"label": "Symbol", "weight": 1.05, "align": "left"},
        {"label": "Asset", "weight": 0.62, "align": "left"},
        {"label": "Side", "weight": 0.55, "align": "left"},
        {"label": "Quantity", "weight": 0.85, "align": "right"},
        {"label": "CCY", "weight": 0.45, "align": "left"},
        {"label": "Price", "weight": 0.7, "align": "right"},
        {"label": "Weight", "weight": 0.7, "align": "right"},
        {"label": "Value", "weight": 0.85, "align": "right"},
    ]
    draw_table(
        c, 36, bottom_y + 12, 300, h_cols, holdings_rows(data, limit=7),
        font_size=6.1, row_height=12.3, header_height=15.5,
        empty_message="No holdings on final date.",
    )
    section_heading(c, 352, bottom_y, "P&L attribution & NAV reconciliation")
    draw_table(
        c, 352, bottom_y + 12, CONTENT_W - (352 - 36),
        [{"label": "Component", "weight": 1.65, "align": "left"},
         {"label": "Amount", "weight": 1.0, "align": "right"},
         {"label": "% avg NAV", "weight": 0.75, "align": "right"}],
        pnl_attribution_rows(data, compact=True, hide_zero=True),
        font_size=5.3, row_height=9.0, header_height=13.5, pad_y=0.6,
        max_bottom=782.0,
        empty_message="No P&L attribution captured.",
    )
    draw_footer(c, page_no, total, run_id=data.run_id)


def _ic_risks_disclosures(c, data: ReportData, page_no: int, total: int) -> None:
    draw_interior_background(c)
    draw_header(c, "Risks, Governance & Important Information")
    y = page_title(
        c, "Risks, Governance & Important Information",
        "Prioritize the principal risks, implementation requirements and the mandatory disclosures "
        "that frame every simulated result in this pack.",
        eyebrow="04 / RISKS, GOVERNANCE & DISCLOSURES",
    )
    y = callout(
        c, 36, y, CONTENT_W, "SIMULATED / HYPOTHETICAL PERFORMANCE",
        "This pack presents a simulated backtest for discussion only; it does not represent actual trading and is not "
        "an offer or solicitation. Full disclosures appear below.",
        fill=WARN_BG, accent=ORANGE, title_color="#6B4E08", height=54,
    )
    y += 14
    left_w = 252
    right_x = 308
    right_w = CONTENT_W - (right_x - 36)
    risks = risk_items()[:4]
    y_l = y
    for title, body in risks:
        text(c, 36, y_l + 9, title, SANS_BOLD, 7.3, NAVY)
        y_l = paragraph(c, 36, y_l + 17, left_w, esc(body), "body_small") + 9
    section_heading(c, right_x, y, "Governance and implementation")
    y_r = paragraph(c, right_x, y + 12, right_w, esc(governance_text(data)), "body_small") + 10
    checklist = [
        "Confirm mandate, risk appetite, leverage and liquidity limits.",
        "Validate data, execution assumptions and benchmark suitability.",
        "Reconcile daily ledger, holdings, cash and collateral.",
        "Complete paper-trading and independent model validation.",
    ]
    y_r = bullet_list(c, right_x, y_r, right_w, checklist, bullet_color=ORANGE, style="body_small", gap=3.5, square=True)
    y_r = callout(
        c, right_x, y_r + 8, right_w, "Recommendation",
        "Proceed to paper-trading validation and confirm the risk budget with the Investment Committee. "
        "No live capital is proposed.",
        fill=WARN_BG, accent=ORANGE, title_color="#6B4E08", height=58,
    )
    y = max(y_l, y_r) + 18
    rule(c, 36, y, 36 + CONTENT_W, RULE, 0.5)
    y += 14
    section_heading(c, 36, y, "Methodology and Accounting Assumptions")
    methodology_summary = (
        "Signals use capital-adjusted history with point-in-time index membership where applicable. Orders execute at "
        "an end-of-day auction proxy with whole shares or integer futures contracts, modelled spread, slippage, impact "
        "and commissions, ADV caps and residual handling. Every fill, dividend, split, financing accrual, FX "
        "revaluation, futures variation margin and short-collateral movement posts to a double-entry ledger. "
        "Benchmark comparison is index-level; Norgate provides membership but not daily constituent weights."
    )
    y_m = paragraph(c, 36, y + 12, left_w, methodology_summary, "body_small")
    section_heading(c, right_x, y, "Important Information")
    disc = important_information_sections()[0][1] + " " + important_information_sections()[1][1]
    y_d = paragraph(c, right_x, y + 12, right_w, esc(disc), "body_small")
    y_b = max(y_m, y_d) + 8
    if y_b < 730:
        text(
            c, 36, y_b,
            "Data source: Norgate Data (fetched into memory per run). Report engine: Heimdall Portfolio Terminal. "
            "No vendor market-data history is stored by the application.",
            SANS, 5.8, MUTED,
        )
    draw_footer(c, page_no, total, run_id=data.run_id)


IC_PAGES = [page_executive, _ic_performance, _ic_portfolio_cash_costs, _ic_risks_disclosures]
