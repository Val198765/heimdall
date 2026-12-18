"""Standardised matplotlib chart builders for the PDF report engine.

Charts are clean, theme-driven and leave titles/ledes to the page layout. Every function returns
an in-memory PNG buffer or ``None`` when there is not enough data for a meaningful chart.
"""

from __future__ import annotations

import io

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from app.accounting.pdf_report.data import ReportData
from app.accounting.pdf_report.formatting import (
    fmt_money,
    fmt_pct,
)
from app.accounting.pdf_report.theme import (
    M_BLUE,
    M_GREY,
    M_ORANGE,
    M_PALE_BLUE,
    M_RED,
    NAVY,
)

_DPI = 240


def _apply_style() -> None:
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 6.0,
        "axes.edgecolor": "#C8CFD6",
        "axes.linewidth": 0.55,
        "axes.labelcolor": "#5B6B7A",
        "axes.titlecolor": NAVY,
        "xtick.color": "#6B7885",
        "ytick.color": "#6B7885",
        "grid.color": "#E4E8EC",
        "grid.linewidth": 0.5,
        "legend.frameon": False,
        "axes.spines.top": False,
        "axes.spines.right": False,
    })


def _save(fig) -> io.BytesIO:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=_DPI, facecolor="white")
    plt.close(fig)
    buf.seek(0)
    return buf


def _clean_axis(ax) -> None:
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color("#C8CFD6")
    ax.tick_params(labelsize=5.8, colors="#6B7885", length=0)
    ax.grid(axis="y", color="#E4E8EC", lw=0.5)


def _format_endpoint(value: float, ccy: str) -> str:
    return fmt_money(value, ccy, compact=True)


def growth_chart(
    data: ReportData,
    width_pt: float,
    height_pt: float,
    *,
    show_drawdown: bool = True,
    display_start: float = 10_000.0,
) -> io.BytesIO | None:
    """Indexed growth-of-capital chart with optional drawdown panel."""
    nav = data.nav.dropna()
    if len(nav) < 2:
        return None
    _apply_style()
    dates = pd.DatetimeIndex(nav.index)
    nav_norm = nav.astype(float) / float(nav.iloc[0]) * display_start

    bm_norm = None
    if data.benchmark_nav is not None and not data.benchmark_nav.empty:
        bm = data.benchmark_nav.astype(float).sort_index()
        bm = bm.reindex(bm.index.union(dates)).ffill().reindex(dates)
        if bm.notna().any() and float(bm.dropna().iloc[0]) > 0:
            bm_norm = bm / float(bm.dropna().iloc[0]) * display_start

    fig = plt.figure(figsize=(width_pt / 72.0, height_pt / 72.0), dpi=_DPI)
    if show_drawdown and len(nav) >= 2:
        gs = fig.add_gridspec(2, 1, height_ratios=[2.55, 1.0], hspace=0.20)
        ax = fig.add_subplot(gs[0])
        ax2 = fig.add_subplot(gs[1], sharex=ax)
    else:
        ax = fig.add_subplot(111)
        ax2 = None

    ccy = data.base_currency
    ax.plot(
        dates, nav_norm.to_numpy(), color=M_BLUE, lw=1.9,
        label=f"Strategy (net)  {_format_endpoint(float(nav_norm.iloc[-1]), ccy)}",
    )
    if bm_norm is not None:
        ax.plot(
            dates, bm_norm.to_numpy(), color=M_GREY, lw=1.25, ls=(0, (3, 2)),
            label=f"Benchmark  {_format_endpoint(float(bm_norm.dropna().iloc[-1]), ccy)}",
        )
    _clean_axis(ax)
    ymax = max(float(nav_norm.max()), float(bm_norm.max()) if bm_norm is not None else float(nav_norm.max()))
    ymin = min(float(nav_norm.min()), float(bm_norm.min()) if bm_norm is not None else float(nav_norm.min()))
    span = max(ymax - ymin, 1.0)
    ax.set_ylim(ymin - 0.08 * span, ymax + 0.13 * span)
    ax.set_xlim(dates[0], dates[-1])
    locator = mdates.AutoDateLocator(maxticks=6)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
    if ax2 is not None:
        ax.tick_params(axis="x", labelbottom=False)
    leg = ax.legend(loc="upper left", fontsize=5.8, handlelength=1.7, borderaxespad=0.2)
    for t in leg.get_texts():
        t.set_color("#44515D")

    if ax2 is not None:
        running_max = nav.cummax()
        drawdown = (nav / running_max - 1.0) * 100.0
        ax2.fill_between(dates, drawdown.to_numpy(), 0, color="#ECDAD8", lw=0)
        ax2.plot(dates, drawdown.to_numpy(), color=M_RED, lw=0.85)
        _clean_axis(ax2)
        dd_min = float(drawdown.min()) if len(drawdown) else 0.0
        ax2.set_ylim(min(dd_min * 1.18, -1.0), 0.4)
        ax2.xaxis.set_major_locator(locator)
        ax2.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
        ax2.tick_params(axis="x", labelsize=5.3)
        fig.subplots_adjust(left=0.085, right=0.985, top=0.955, bottom=0.12)
    else:
        fig.subplots_adjust(left=0.09, right=0.985, top=0.93, bottom=0.17)
    return _save(fig)


def calendar_returns_chart(
    data: ReportData,
    width_pt: float,
    height_pt: float,
    *,
    show_excess: bool = True,
    max_years: int = 10,
) -> io.BytesIO | None:
    annual = [a for a in data.annual_returns if a.get("strategy") is not None]
    if not annual:
        return None
    if len(annual) > max_years:
        annual = annual[-max_years:]
    _apply_style()
    years = [a["year"] for a in annual]
    # Mark a partial final calendar year as YTD using the monthly matrix.
    labels: list[str] = []
    for y in years:
        partial = False
        if not data.monthly.empty and y in data.monthly.index:
            row = data.monthly.loc[y]
            partial = int(row.notna().sum()) < 12
        labels.append(f"{y} YTD" if partial else str(y))
    s_vals = [float(a["strategy"]) * 100.0 for a in annual]
    b_vals = [float(a["benchmark"]) * 100.0 if a.get("benchmark") is not None else np.nan for a in annual]
    has_bm = any(np.isfinite(v) for v in b_vals)
    active = [
        (float(a["active"]) * 100.0 if a.get("active") is not None else np.nan)
        for a in annual
    ]
    has_excess = show_excess and has_bm and any(np.isfinite(v) for v in active)

    fig = plt.figure(figsize=(width_pt / 72.0, height_pt / 72.0), dpi=_DPI)
    if has_excess:
        gs = fig.add_gridspec(2, 1, height_ratios=[3.1, 1.0], hspace=0.26)
        ax = fig.add_subplot(gs[0])
        ax_ex = fig.add_subplot(gs[1], sharex=ax)
    else:
        ax = fig.add_subplot(111)
        ax_ex = None

    x = np.arange(len(years))
    if has_bm:
        w = 0.34
        ax.bar(x - w / 2, s_vals, w, color=M_ORANGE, label="Strategy")
        ax.bar(x + w / 2, b_vals, w, color=M_PALE_BLUE, label="Benchmark")
    else:
        w = 0.46
        ax.bar(x, s_vals, w, color=M_ORANGE, label="Strategy")
    if len(years) <= 10:
        for i, v in enumerate(s_vals):
            ax.annotate(
                f"{v:.1f}", (i - (w / 2 if has_bm else 0), v), xytext=(0, 2.2 if v >= 0 else -7),
                textcoords="offset points", ha="center", fontsize=5.1, color="#17212B",
            )
        if has_bm:
            for i, v in enumerate(b_vals):
                if not np.isfinite(v):
                    continue
                ax.annotate(
                    f"{v:.1f}", (i + w / 2, v), xytext=(0, 2.2 if v >= 0 else -7),
                    textcoords="offset points", ha="center", fontsize=5.1, color="#5B6B7A",
                )
    ax.axhline(0, color="#8D98A3", lw=0.5)
    _clean_axis(ax)
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    vals_all = [v for v in s_vals + (b_vals if has_bm else []) if np.isfinite(v)]
    if vals_all:
        lo, hi = min(vals_all), max(vals_all)
        pad = max(1.2, (hi - lo) * 0.14)
        ax.set_ylim(lo - pad, hi + pad)
    ax.legend(loc="upper right", fontsize=5.2, ncol=2, handlelength=1.1, columnspacing=0.8)
    if ax_ex is not None:
        ax.tick_params(axis="x", labelbottom=False)
        ex = [v if np.isfinite(v) else 0.0 for v in active]
        ax_ex.bar(x, ex, color=[M_ORANGE if v >= 0 else "#C9A0A0" for v in ex], width=0.42)
        for i, v in enumerate(active):
            if not np.isfinite(v):
                continue
            ax_ex.annotate(
                f"{v:+.1f}", (i, v), xytext=(0, 2 if v >= 0 else -7), textcoords="offset points",
                ha="center", fontsize=4.9, color="#5B6B7A",
            )
        ax_ex.axhline(0, color="#9AA5AF", lw=0.4)
        ax_ex.set_xticks(x)
        ax_ex.set_xticklabels(labels, fontsize=5.3)
        ax_ex.tick_params(axis="y", labelsize=4.8, colors="#6B7885", length=0)
        ax_ex.grid(axis="y", color="#EDF0F3", lw=0.4)
        ax_ex.spines[["top", "right", "left"]].set_visible(False)
        ax_ex.spines["bottom"].set_color("#D6DEE6")
        ex_vals = [v for v in active if np.isfinite(v)]
        if ex_vals:
            pad = max(0.45, (max(ex_vals) - min(ex_vals)) * 0.25)
            ax_ex.set_ylim(min(ex_vals) - pad, max(ex_vals) + pad)
        fig.subplots_adjust(left=0.075, right=0.985, top=0.94, bottom=0.14)
    else:
        fig.subplots_adjust(left=0.075, right=0.985, top=0.93, bottom=0.17)
    return _save(fig)


def exposure_chart(data: ReportData, width_pt: float, height_pt: float) -> io.BytesIO | None:
    df = data.exposure
    if df is None or df.empty or "date" not in df.columns or "nav" not in df.columns:
        return None
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"]).sort_values("date")
    if df.empty:
        return None
    nav = pd.to_numeric(df["nav"], errors="coerce").replace(0, np.nan)
    plotted = False
    _apply_style()
    fig, ax = plt.subplots(figsize=(width_pt / 72.0, height_pt / 72.0), dpi=_DPI)
    series = [
        ("Long securities", pd.to_numeric(df.get("securities"), errors="coerce") / nav * 100.0, M_BLUE, "-"),
        ("Short securities", -pd.to_numeric(df.get("short_securities"), errors="coerce") / nav * 100.0, M_ORANGE, "-"),
        ("Futures notional", pd.to_numeric(df.get("futures_notional"), errors="coerce") / nav * 100.0, "#1D7A5C", "--"),
        ("Cash & equivalents", pd.to_numeric(df.get("cash"), errors="coerce") / nav * 100.0, M_GREY, "-"),
    ]
    for label, vals, color, ls in series:
        if vals.notna().any() and float(vals.abs().max()) > 1e-9:
            ax.plot(df["date"], vals, color=color, lw=1.3 if ls == "-" else 1.0, ls=ls, label=label)
            plotted = True
    if not plotted:
        plt.close(fig)
        return None
    ax.axhline(0, color="#8D98A3", lw=0.5)
    _clean_axis(ax)
    ax.xaxis.set_major_locator(mdates.AutoDateLocator(maxticks=6))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
    ax.legend(loc="upper left", fontsize=5.6, ncol=2, handlelength=1.3, columnspacing=0.8, borderaxespad=0.2)
    fig.subplots_adjust(left=0.09, right=0.985, top=0.95, bottom=0.16)
    return _save(fig)


def allocation_chart(data: ReportData, width_pt: float, height_pt: float) -> io.BytesIO | None:
    rows = [r for r in data.allocation_rows if abs(float(r.get("value_base") or 0.0)) > 1e-9]
    if not rows:
        return None
    rows = rows[:9]
    _apply_style()
    labels = [str(r["label"]) for r in rows][::-1]
    vals = [float(r["weight"]) * 100.0 for r in rows][::-1]
    colors = []
    for lab, v in zip(labels, vals):
        if "Cash" in lab:
            colors.append("#8FA1B1")
        elif v < 0:
            colors.append(M_ORANGE)
        elif "Short" in lab:
            colors.append("#B7791F")
        else:
            colors.append(M_BLUE)
    fig, ax = plt.subplots(figsize=(width_pt / 72.0, height_pt / 72.0), dpi=_DPI)
    y = np.arange(len(vals))
    ax.barh(y, vals, color=colors, height=0.56)
    ax.set_yticks(y)
    short_labels = [lab if len(lab) <= 30 else lab[:28] + "…" for lab in labels]
    ax.set_yticklabels(short_labels, fontsize=6.0)
    for i, v in enumerate(vals):
        ax.annotate(
            fmt_pct(v / 100.0, 1), (v, i), xytext=(4 if v >= 0 else -4, 0),
            textcoords="offset points", va="center", ha="left" if v >= 0 else "right",
            fontsize=5.7, color="#17212B",
        )
    ax.axvline(0, color="#8D98A3", lw=0.5)
    ax.grid(axis="x", color="#E4E8EC", lw=0.5)
    ax.tick_params(axis="x", labelsize=5.5, colors="#6B7885", length=0)
    ax.tick_params(axis="y", length=0)
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color("#C8CFD6")
    vals_abs = [abs(v) for v in vals]
    if vals_abs:
        lim = max(vals_abs) * 1.22 if max(vals_abs) > 0 else 1.0
        ax.set_xlim(min(0.0, min(vals)) - lim * 0.08, max(0.0, max(vals)) + lim * 0.22)
    fig.subplots_adjust(left=0.34, right=0.97, top=0.96, bottom=0.14)
    return _save(fig)
