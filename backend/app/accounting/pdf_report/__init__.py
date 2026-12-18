"""Ledger-backed PDF report engine (board review, IC pack and one-page fact sheet)."""

from __future__ import annotations

from app.accounting.pdf_report.render import TEMPLATES, normalise_template, render_pdf

__all__ = ["TEMPLATES", "normalise_template", "render_pdf"]
