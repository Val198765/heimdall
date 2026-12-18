"""Canvas drawing components for the PDF report engine.

Pages are composed on a top-origin coordinate system (`y_top` measured from the top edge) with a
restrained editorial look: soft background washes, hairline rules, typographic hierarchy and
tinted data modules rather than heavy boxed grids.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from reportlab.lib import colors
from reportlab.platypus import Paragraph

from app.accounting.pdf_report.theme import (
    BLUE,
    CARD_BLUE,
    CONTENT_W,
    INK,
    LIGHT_RULE,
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
    ZEBRA,
    hx,
    paragraph_styles,
)


# ---------------------------------------------------------------------------------------------
# Primitives
# ---------------------------------------------------------------------------------------------
def text(
    c,
    x: float,
    y_top: float,
    value: Any,
    font: str = SANS,
    size: float = 8.0,
    color: str = INK,
    align: str = "left",
    charspace: float = 0.0,
) -> None:
    """Draw a single line of text; `y_top` is the baseline distance from the top of the page."""
    s = str(value if value is not None else "—")
    width = c.stringWidth(s, font, size) + (charspace * max(0, len(s) - 1) if charspace else 0)
    draw_x = x
    if align == "right":
        draw_x = x - width
    elif align == "center":
        draw_x = x - width / 2.0
    baseline = PAGE_H - y_top
    if charspace:
        t = c.beginText(draw_x, baseline)
        t.setFont(font, size)
        t.setFillColor(hx(color))
        t.setCharSpace(charspace)
        t.textOut(s)
        # PDF character spacing (Tc) persists after ET; reset it so subsequent text is unaffected.
        t.setCharSpace(0)
        c.drawText(t)
    else:
        c.setFont(font, size)
        c.setFillColor(hx(color))
        c.drawString(draw_x, baseline, s)


def text_width(c, value: Any, font: str = SANS, size: float = 8.0) -> float:
    return c.stringWidth(str(value if value is not None else "—"), font, size)


def paragraph(
    c,
    x: float,
    y_top: float,
    width: float,
    html: str,
    style_name: str = "body",
    *,
    color: str | None = None,
) -> float:
    """Draw wrapped rich text (ReportLab markup) and return the new y_top below it."""
    style = paragraph_styles()[style_name]
    if color is not None:
        style = style.clone(style_name + "_c")
        style.textColor = hx(color)
    p = Paragraph(str(html or ""), style)
    _w, h = p.wrap(width, 10_000)
    p.drawOn(c, x, PAGE_H - y_top - h)
    return y_top + h


def wrap_lines(c, value: Any, font: str, size: float, width: float) -> list[str]:
    s = str(value if value is not None else "—").strip()
    if not s:
        return [""]
    words = s.split()
    lines: list[str] = []
    cur = ""
    for word in words:
        test = (cur + " " + word).strip()
        if c.stringWidth(test, font, size) <= width or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines or [""]


def fit_text(c, value: Any, font: str, max_size: float, min_size: float, width: float) -> tuple[str, float]:
    s = str(value if value is not None else "—")
    size = max_size
    while size > min_size and c.stringWidth(s, font, size) > width:
        size -= 0.25
    if c.stringWidth(s, font, size) > width and width > 0:
        # ellipsis as a last resort for a single cell
        while len(s) > 1 and c.stringWidth(s + "…", font, size) > width:
            s = s[:-1]
        s = s + "…" if s else s
    return s, size


def rule(c, x1: float, y_top: float, x2: float, color: str = RULE, width: float = 0.6) -> None:
    c.setStrokeColor(hx(color))
    c.setLineWidth(width)
    c.line(x1, PAGE_H - y_top, x2, PAGE_H - y_top)


def vrule(c, x: float, y_top1: float, y_top2: float, color: str = RULE, width: float = 0.6) -> None:
    c.setStrokeColor(hx(color))
    c.setLineWidth(width)
    c.line(x, PAGE_H - y_top1, x, PAGE_H - y_top2)


def box(
    c,
    x: float,
    y_top: float,
    w: float,
    h: float,
    *,
    fill: str | None = None,
    stroke: str | None = None,
    radius: float = 2.0,
    lw: float = 0.6,
) -> None:
    c.saveState()
    if fill:
        c.setFillColor(hx(fill))
    if stroke:
        c.setStrokeColor(hx(stroke))
    c.setLineWidth(lw)
    if fill and stroke:
        c.roundRect(x, PAGE_H - y_top - h, w, h, radius, stroke=1, fill=1)
    elif fill:
        c.roundRect(x, PAGE_H - y_top - h, w, h, radius, stroke=0, fill=1)
    elif stroke:
        c.roundRect(x, PAGE_H - y_top - h, w, h, radius, stroke=1, fill=0)
    c.restoreState()


def circle_dot(c, x: float, y_top: float, radius: float = 1.8, color: str = ORANGE) -> None:
    c.setFillColor(hx(color))
    c.circle(x, PAGE_H - y_top, radius, fill=1, stroke=0)


def pill(c, x: float, y_top: float, label: str, fill: str, fg: str = WHITE, size: float = 6.0, padx: float = 8.0, h: float = 14.0) -> float:
    w = c.stringWidth(label, SANS_BOLD, size) + 2 * padx
    box(c, x, y_top, w, h, fill=fill, radius=h / 2.0)
    c.setFillColor(hx(fg))
    c.setFont(SANS_BOLD, size)
    c.drawString(x + padx, PAGE_H - y_top - h + 4.2, label)
    return w


# ---------------------------------------------------------------------------------------------
# Backgrounds / furniture
# ---------------------------------------------------------------------------------------------
def draw_interior_background(c) -> None:
    """Very light cool wash behind the running header; the rest of the page stays clean white."""
    c.setFillColor(hx(WHITE))
    c.rect(0, 0, PAGE_W, PAGE_H, stroke=0, fill=1)
    c.setFillColor(hx("#F3F8FB"))
    c.rect(0, PAGE_H - 50, PAGE_W, 50, stroke=0, fill=1)
    c.setFillColor(hx(ORANGE))
    c.rect(0, PAGE_H - 50, 44, 50, stroke=0, fill=1)
    # broad, very soft wash shape lower-right for warmth without looking like a box
    c.setFillColor(hx("#FAFCFD"))
    p = c.beginPath()
    p.moveTo(PAGE_W, 0)
    p.lineTo(PAGE_W, 150)
    p.curveTo(PAGE_W - 120, 110, PAGE_W - 220, 60, PAGE_W - 300, 0)
    p.close()
    c.drawPath(p, fill=1, stroke=0)


def draw_cover_background(c) -> None:
    c.setFillColor(hx(WHITE))
    c.rect(0, 0, PAGE_W, PAGE_H, stroke=0, fill=1)
    # soft pale-blue top wash with an orange accent edge
    c.setFillColor(hx("#EEF5FA"))
    c.rect(0, PAGE_H - 158, PAGE_W, 158, stroke=0, fill=1)
    c.setFillColor(hx("#E3EFF8"))
    c.rect(0, PAGE_H - 158, PAGE_W, 7, stroke=0, fill=1)
    c.setFillColor(hx(ORANGE))
    c.rect(0, PAGE_H - 158, 64, 7, stroke=0, fill=1)
    # soft bottom-right arc
    c.setFillColor(hx("#F8FBFD"))
    p = c.beginPath()
    p.moveTo(PAGE_W, 0)
    p.lineTo(PAGE_W, 210)
    p.curveTo(PAGE_W - 150, 150, PAGE_W - 305, 95, PAGE_W - 420, 0)
    p.close()
    c.drawPath(p, fill=1, stroke=0)


def draw_header(
    c,
    section_label: str,
    *,
    brand: str = "HEIMDALL",
    report_label: str = "Institutional strategy review",
) -> None:
    text(c, 56, 22, brand, SANS_BOLD, 9.2, NAVY, charspace=0.65)
    text(c, 56 + c.stringWidth(brand, SANS_BOLD, 9.2) + 24, 22, "PORTFOLIO TERMINAL", SANS, 5.8, SLATE, charspace=0.45)
    text(c, PAGE_W - 36, 22, f"{report_label}  |  {section_label}", SANS, 6.6, SLATE, align="right")
    rule(c, 36, 42, PAGE_W - 36, RULE, 0.55)


def draw_footer(c, page_no: int, total_pages: int, *, run_id: str | None = None) -> None:
    rule(c, 36, 789, PAGE_W - 36, RULE, 0.5)
    text(
        c, 36, 801,
        "Heimdall Portfolio Terminal  |  Confidential — for discussion purposes only  |  Simulated / hypothetical performance",
        SANS, 5.7, MUTED,
    )
    right = f"{page_no} of {total_pages}"
    if run_id:
        right = f"Run {run_id}   |   {right}"
    text(c, PAGE_W - 36, 801, right, SANS, 5.7, MUTED, align="right")


def page_title(
    c,
    title: str,
    goal: str,
    *,
    eyebrow: str | None = None,
    x: float = 36,
    y_top: float = 66,
    width: float = CONTENT_W,
) -> float:
    """Draw a page title + clear goal lede + hairline rule; returns new y_top."""
    y = y_top
    if eyebrow:
        text(c, x, y, eyebrow.upper(), SANS_BOLD, 6.6, ORANGE, charspace=0.7)
        y += 14
    text(c, x, y + 20, title, "Times-Bold", 21.0, NAVY)
    y += 32
    y = paragraph(c, x, y, min(width, 450), goal, "lede")
    y += 12
    rule(c, x, y, x + width, RULE, 0.55)
    return y + 14


def section_heading(c, x: float, y_top: float, title: str, *, color: str = BLUE, size: float = 8.6, right_note: str | None = None, width: float | None = None) -> float:
    text(c, x, y_top, title, SANS_BOLD, size, color)
    if right_note and width:
        text(c, x + width, y_top, right_note, SANS, 6.2, SLATE, align="right")
    return y_top + 6


# ---------------------------------------------------------------------------------------------
# Cards / metric strips / callouts / bullets
# ---------------------------------------------------------------------------------------------
def metric_strip(
    c,
    x: float,
    y_top: float,
    width: float,
    metrics: Sequence[Mapping[str, Any]],
    *,
    bg: str | None = None,
    rules: bool = True,
    value_size: float = 15.0,
) -> float:
    """A clean KPI band with vertical hairlines (no per-tile boxes)."""
    n = max(1, len(metrics))
    h = 64.0
    if bg:
        box(c, x, y_top, width, h, fill=bg, radius=3)
    if rules:
        rule(c, x, y_top, x + width, RULE, 0.45)
        rule(c, x, y_top + h, x + width, RULE, 0.45)
    col_w = width / n
    for i, m in enumerate(metrics):
        cx = x + i * col_w
        if i > 0:
            vrule(c, cx - 1, y_top + 11, y_top + h - 11, LIGHT_RULE, 0.5)
        label_fit, lsize = fit_text(c, str(m.get("label", "")).upper(), SANS_BOLD, 5.6, 4.3, col_w - 16)
        text(c, cx + (10 if bg else 12), y_top + 15, label_fit, SANS_BOLD, lsize, SLATE, charspace=0.25)
        val = str(m.get("value", "—"))
        # shrink unusually long values to fit the column
        val_fit, vsize = fit_text(c, val, SANS_BOLD, value_size, 8.5, col_w - 18)
        text(c, cx + (10 if bg else 12), y_top + 35, val_fit, SANS_BOLD, vsize, m.get("value_color", INK))
        sub = m.get("sub")
        if sub:
            sub_fit, ssize = fit_text(c, sub, SANS, 6.2, 5.2, col_w - 18)
            tone = m.get("tone")
            sub_color = SLATE
            if tone == "good":
                sub_color = "#1D7A5C"
            elif tone == "bad":
                sub_color = "#A94B4B"
            text(c, cx + (10 if bg else 12), y_top + 49, sub_fit, SANS, ssize, sub_color)
    return y_top + h


def bullet_list(
    c,
    x: float,
    y_top: float,
    width: float,
    items: Sequence[str],
    *,
    bullet_color: str = ORANGE,
    style: str = "body_small",
    gap: float = 4.5,
    font_color: str | None = None,
    square: bool = False,
) -> float:
    y = y_top
    for item in items:
        if square:
            c.setFillColor(hx(bullet_color))
            c.rect(x + 0.5, PAGE_H - (y + 4.5), 4.6, 4.6, stroke=0, fill=1)
        else:
            circle_dot(c, x + 2.5, y + 4.5, 1.8, bullet_color)
        y = paragraph(c, x + 10, y, width - 10, str(item), style, color=font_color)
        y += gap
    return y


def callout(
    c,
    x: float,
    y_top: float,
    width: float,
    title: str,
    body: str,
    *,
    fill: str = CARD_BLUE,
    accent: str = ORANGE,
    title_color: str = NAVY,
    height: float | None = None,
) -> float:
    """Soft tinted note with a slim accent bar."""
    styles = paragraph_styles()
    p = Paragraph(body, styles["card"])
    _w, ph = p.wrap(width - 28, 10_000)
    h = height if height is not None else ph + 34
    box(c, x, y_top, width, h, fill=fill, radius=3)
    c.setFillColor(hx(accent))
    c.roundRect(x, PAGE_H - y_top - h, 3.5, h, 1.5, stroke=0, fill=1)
    text(c, x + 14, y_top + 15, title, SANS_BOLD, 6.6, title_color, charspace=0.35)
    p.drawOn(c, x + 14, PAGE_H - y_top - 22 - ph)
    return y_top + h


# ---------------------------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------------------------
def _cell_parts(cell) -> tuple[str, str | None, bool | None, str | None]:
    if isinstance(cell, Mapping):
        return (
            str(cell.get("text", "")),
            cell.get("color"),
            cell.get("bold"),
            cell.get("align"),
        )
    return str(cell if cell is not None else "—"), None, None, None


def draw_table(
    c,
    x: float,
    y_top: float,
    width: float,
    columns: Sequence[Mapping[str, Any]],
    rows: Sequence[Any],
    *,
    font_size: float = 7.0,
    header: bool = True,
    header_bg: str | None = NAVY,
    header_color: str = WHITE,
    header_font_size: float = 5.8,
    row_height: float = 14.2,
    header_height: float = 16.0,
    pad_x: float = 4.5,
    pad_y: float = 3.0,
    zebra: bool = True,
    border_bottom: str = LIGHT_RULE,
    total_bg: str = "#EEF4F8",
    group_bg: str = "#EEF4F8",
    empty_message: str = "No data available for this section.",
    max_bottom: float | None = None,
) -> float:
    """Draw a styled native PDF table; returns the y_top below the table.

    Column specs accept ``weight`` (relative) or ``width`` (absolute). Cells can be strings or
    dicts with text/color/bold/align. Rows can be dicts with ``cells``, ``span``, ``bold``,
    ``fill``, ``color``, ``border_top``.
    """
    # Resolve column widths.
    weights = [float(col.get("weight", 1.0)) if col.get("width") is None else None for col in columns]
    fixed = [float(col["width"]) if col.get("width") is not None else None for col in columns]
    fixed_total = sum(v for v in fixed if v is not None)
    weight_total = sum(v for v in weights if v is not None)
    if weight_total <= 0:
        weight_total = 1.0
    widths = []
    for col, fx, wt in zip(columns, fixed, weights):
        if fx is not None:
            widths.append(fx)
        else:
            widths.append((width - fixed_total) * (wt or 0.0) / weight_total)
    aligns = [str(col.get("align", "left")) for col in columns]

    def _available(i: int) -> float:
        return max(4.0, widths[i] - 2 * pad_x)

    y = y_top
    bottom_limit = max_bottom if max_bottom is not None else PAGE_H - 72

    # Header row
    if header:
        header_cells = [str(col.get("label", "")) for col in columns]
        header_lines = []
        for i, lab in enumerate(header_cells):
            align = aligns[i]
            if align == "right":
                s, _sz = fit_text(c, lab, SANS_BOLD, header_font_size, 4.8, _available(i))
                header_lines.append([s])
            else:
                header_lines.append(wrap_lines(c, lab, SANS_BOLD, header_font_size, _available(i)))
        lines_count = max(len(v) for v in header_lines) if header_lines else 1
        hh = max(header_height, lines_count * (header_font_size + 2.2) + 2 * pad_y)
        if header_bg:
            c.setFillColor(hx(header_bg))
            c.rect(x, PAGE_H - y - hh, width, hh, stroke=0, fill=1)
        else:
            rule(c, x, y, x + width, NAVY, 0.75)
        cx = x
        for i, lines in enumerate(header_lines):
            color = header_color if header_bg else NAVY
            align = aligns[i]
            for li, line in enumerate(lines):
                ty = y + pad_y + li * (header_font_size + 2.2) + header_font_size - 0.4
                if align == "right":
                    text(c, cx + widths[i] - pad_x, ty, line, SANS_BOLD, header_font_size, color, align="right")
                elif align == "center":
                    text(c, cx + widths[i] / 2, ty, line, SANS_BOLD, header_font_size, color, align="center")
                else:
                    text(c, cx + pad_x, ty, line, SANS_BOLD, header_font_size, color)
            cx += widths[i]
        if not header_bg:
            rule(c, x, y + hh, x + width, RULE, 0.5)
        y += hh

    if not rows:
        y = paragraph(c, x, y + 9, width, empty_message, "note")
        return y + 8

    row_index = 0
    for row in rows:
        row_dict = row if isinstance(row, Mapping) else {"cells": list(row)}
        if row_dict.get("span") is not None:
            label = str(row_dict.get("span"))
            rh = float(row_dict.get("height", 17.0))
            bg = row_dict.get("fill", group_bg)
            if bg:
                c.setFillColor(hx(bg))
                c.rect(x, PAGE_H - y - rh, width, rh, stroke=0, fill=1)
            text(c, x + pad_x, y + rh - 5.6, label, SANS_BOLD, 6.2, NAVY, charspace=0.25)
            y += rh
            continue
        cells = row_dict.get("cells") or [""] * len(columns)
        row_bold = bool(row_dict.get("bold", False))
        row_color = row_dict.get("color")
        if row_dict.get("border_top"):
            rule(c, x, y, x + width, NAVY, 0.65)
        # Fit/wrap each cell and calculate row height.
        prepared: list[tuple[list[str], str, float]] = []
        for i in range(len(columns)):
            raw = cells[i] if i < len(cells) else ""
            s, c_color, c_bold, c_align = _cell_parts(raw)
            bold = row_bold if c_bold is None else bool(c_bold)
            font = SANS_BOLD if bold else SANS
            align = c_align or aligns[i]
            avail = _available(i)
            if align in ("right", "center"):
                fitted, sz = fit_text(c, s, font, font_size, 5.0, avail)
                prepared.append(([fitted], font, sz))
            else:
                lines = wrap_lines(c, s, font, font_size, avail)
                prepared.append((lines, font, font_size))
        max_lines = max(len(p[0]) for p in prepared) if prepared else 1
        line_h = max(p[2] for p in prepared) + 2.2 if prepared else font_size + 2.2
        rh = max(row_height, max_lines * line_h + 2 * pad_y)
        fill = row_dict.get("fill")
        if fill is None and row_dict.get("kind") == "total":
            fill = total_bg
        if fill is None and zebra and row_index % 2 == 1:
            fill = ZEBRA
        if fill:
            c.setFillColor(hx(fill))
            c.rect(x, PAGE_H - y - rh, width, rh, stroke=0, fill=1)
        cx = x
        for i, (lines, font, sz) in enumerate(prepared):
            raw = cells[i] if i < len(cells) else ""
            _s, c_color, _c_bold, c_align = _cell_parts(raw)
            color = c_color or row_color or INK
            align = c_align or aligns[i]
            for li, line in enumerate(lines):
                ty = y + pad_y + li * (sz + 2.2) + sz - 0.2
                if align == "right":
                    text(c, cx + widths[i] - pad_x, ty, line, font, sz, color, align="right")
                elif align == "center":
                    text(c, cx + widths[i] / 2, ty, line, font, sz, color, align="center")
                else:
                    text(c, cx + pad_x, ty, line, font, sz, color)
            cx += widths[i]
        if border_bottom:
            rule(c, x, y + rh, x + width, border_bottom, 0.35)
        if row_dict.get("border_bottom"):
            rule(c, x, y + rh, x + width, NAVY, 0.6)
        y += rh
        row_index += 1
        if y > bottom_limit:
            break
    return y


# ---------------------------------------------------------------------------------------------
# Native monthly returns heatmap
# ---------------------------------------------------------------------------------------------
def _blend_hex(a: str, b: str, t: float) -> colors.Color:
    ca, cb = hx(a), hx(b)
    return colors.Color(
        ca.red + (cb.red - ca.red) * t,
        ca.green + (cb.green - ca.green) * t,
        ca.blue + (cb.blue - ca.blue) * t,
    )


def draw_heatmap(
    c,
    x: float,
    y_top: float,
    width: float,
    monthly,
    *,
    row_height: float = 13.4,
    max_years: int = 12,
    header_bg: str = NAVY,
    title: str | None = None,
) -> float:
    """Draw a native monthly return matrix with subtle semantic cell tints."""
    if title:
        text(c, x, y_top, title, SANS_BOLD, 8.2, NAVY)
        y_top += 12
    if monthly is None or getattr(monthly, "empty", True):
        text(c, x, y_top + 12, "No monthly returns were captured for this period.", SANS, 7.0, SLATE)
        return y_top + 26
    frame = monthly
    years = [int(y) for y in frame.index]
    truncated = False
    if len(years) > max_years:
        years = years[-max_years:]
        truncated = True
    first_w = 34.0
    ytd_w = 42.0
    cell_w = (width - first_w - ytd_w) / 12.0
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    cell_font = 4.75 if cell_w < 17.0 else 5.2

    # Header
    c.setFillColor(hx(header_bg))
    c.rect(x, PAGE_H - y_top - row_height - 2, width, row_height + 2, stroke=0, fill=1)
    text(c, x + 5, y_top + row_height - 4.2, "Year", SANS_BOLD, 5.6, WHITE)
    for i, m in enumerate(months):
        text(c, x + first_w + cell_w * (i + 0.5), y_top + row_height - 4.2, m, SANS_BOLD, 5.2 if cell_w < 17 else 5.6, WHITE, align="center")
    text(c, x + width - 4, y_top + row_height - 4.2, "YTD", SANS_BOLD, 5.2 if cell_w < 17 else 5.6, WHITE, align="right")
    y = y_top + row_height + 2

    from app.accounting.performance import ytd_from_monthly
    ytd = ytd_from_monthly(frame)
    for year in years:
        if year not in frame.index:
            continue
        text(c, x + 5, y + row_height - 4.2, str(year), SANS_BOLD, 5.9, NAVY)
        for m in range(1, 13):
            val = frame.loc[year, m] if m in frame.columns else float("nan")
            try:
                is_valid = val is not None and not (isinstance(val, float) and (val != val))
            except Exception:
                is_valid = False
            if not is_valid:
                text(c, x + first_w + cell_w * (m - 0.5), y + row_height - 4.2, "—", SANS, 5.2, MUTED, align="center")
                continue
            v = float(val)
            # subtle tint: positive cool blue/green, negative warm muted red
            if v >= 0:
                t = min(0.48, 0.06 + abs(v) * 4.2)
                fill = _blend_hex(WHITE, "#5FA7A0", t)
            else:
                t = min(0.48, 0.06 + abs(v) * 4.2)
                fill = _blend_hex(WHITE, "#D59A99", t)
            c.setFillColor(fill)
            c.rect(x + first_w + cell_w * (m - 1) + 0.3, PAGE_H - y - row_height, cell_w - 0.7, row_height - 0.7, stroke=0, fill=1)
            text(
                c, x + first_w + cell_w * (m - 0.5), y + row_height - 4.2,
                f"{v * 100:.1f}", SANS, cell_font, INK, align="center",
            )
        ytd_v = ytd.loc[year] if year in ytd.index else float("nan")
        if ytd_v == ytd_v:
            text(c, x + width - 4, y + row_height - 4.2, f"{float(ytd_v) * 100:.1f}%", SANS_BOLD, 5.5, NAVY, align="right")
        else:
            text(c, x + width - 4, y + row_height - 4.2, "—", SANS, 5.2, MUTED, align="right")
        y += row_height
    if truncated:
        text(c, x, y + 9, f"Showing the latest {max_years} calendar years; full history is available in the data export.", SANS, 5.8, MUTED)
        y += 15
    return y


# ---------------------------------------------------------------------------------------------
# Leader rows (clean snapshot lists)
# ---------------------------------------------------------------------------------------------
def leader_rows(
    c,
    x: float,
    y_top: float,
    width: float,
    rows: Sequence[tuple[str, str] | tuple[str, str, str | None]],
    *,
    label_size: float = 6.7,
    value_size: float = 6.8,
    label_color: str = NAVY,
    value_color: str = NAVY,
    rule_color: str = LIGHT_RULE,
    row_h: float = 17.0,
) -> float:
    y = y_top
    for row in rows:
        label, value = row[0], row[1]
        color = row[2] if len(row) > 2 and row[2] else value_color
        lab_fit, lsz = fit_text(c, label, SANS, label_size, 5.2, width * 0.58)
        val_fit, vsz = fit_text(c, value, SANS_BOLD, value_size, 5.2, width * 0.40)
        text(c, x, y + 12, lab_fit, SANS, lsz, label_color)
        text(c, x + width, y + 12, val_fit, SANS_BOLD, vsz, color, align="right")
        rule(c, x, y + row_h, x + width, rule_color, 0.35)
        y += row_h
    return y
