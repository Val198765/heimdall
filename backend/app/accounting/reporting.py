"""Exports for accounting backtests: CSV zip, Excel workbook and PDF reports.

The PDF report engine lives in :mod:`app.accounting.pdf_report` and supports three templates:
``board_review`` (full multi-page Board / Investment Committee review), ``ic_pack`` (four-page
Investment Committee pack) and ``fact_sheet`` (one-page dense Investor / LP fact sheet).
"""

from __future__ import annotations

import io
import json
import zipfile

import numpy as np
import pandas as pd

from app.accounting import run_store
from app.accounting.pdf_report import normalise_template, render_pdf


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
                    elif isinstance(v, (dict, list, tuple, set)):
                        # Event payloads can carry nested structures (e.g. margin borrow
                        # reason breakdowns); xlsxwriter only accepts scalar cell values.
                        values.append(json.dumps(v, default=str))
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


def export_pdf(run_id: str, template: str = "board_review") -> bytes:
    """Render a PDF report using the requested template."""
    return render_pdf(run_id, template=template)


def export_pdf_factsheet(run_id: str, template: str = "board_review") -> bytes:
    """Backward-compatible entry point; delegates to the modular PDF report engine."""
    return render_pdf(run_id, template=normalise_template(template))
