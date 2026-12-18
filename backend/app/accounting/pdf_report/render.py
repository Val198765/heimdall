"""Public renderer entry point for the PDF report engine."""

from __future__ import annotations

from reportlab.pdfgen import canvas

from app.accounting.pdf_report.data import build_report_data
from app.accounting.pdf_report.pages_board import BOARD_PAGES
from app.accounting.pdf_report.theme import PAGE_H, PAGE_W

TEMPLATES = ("board_review", "ic_pack", "fact_sheet")
ALIASES = {
    "board": "board_review",
    "full": "board_review",
    "ic": "ic_pack",
    "factsheet": "fact_sheet",
    "fact-sheet": "fact_sheet",
}


def normalise_template(template: str | None) -> str:
    name = str(template or "board_review").strip().lower()
    name = ALIASES.get(name, name)
    if name not in TEMPLATES:
        raise ValueError(
            f"unknown PDF template {template!r}; expected one of {', '.join(TEMPLATES)}"
        )
    return name


def _page_functions(template: str):
    if template == "board_review":
        return BOARD_PAGES
    if template == "ic_pack":
        from app.accounting.pdf_report.pages_ic import IC_PAGES
        return IC_PAGES
    if template == "fact_sheet":
        from app.accounting.pdf_report.pages_factsheet import FACT_SHEET_PAGES
        return FACT_SHEET_PAGES
    raise ValueError(f"unknown PDF template {template!r}")


def render_pdf(run_id: str, template: str = "board_review") -> bytes:
    name = normalise_template(template)
    data = build_report_data(run_id)
    pages = _page_functions(name)
    total = len(pages)
    buf = __import__("io").BytesIO()
    c = canvas.Canvas(buf, pagesize=(PAGE_W, PAGE_H))
    c.setTitle(f"Heimdall {name.replace('_', ' ').title()} - {data.name}")
    c.setAuthor("Heimdall Portfolio Terminal")
    c.setSubject("Simulated strategy review - institutional format")
    for idx, page_fn in enumerate(pages, start=1):
        page_fn(c, data, idx, total)
        c.showPage()
    c.save()
    return buf.getvalue()
