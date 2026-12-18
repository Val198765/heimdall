"""Data preparation for the PDF report engine.

All report pages consume a single `ReportData` object derived from the latest persisted run, so
metrics, tables, charts and narrative copy stay consistent across templates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from app.accounting import run_store
from app.accounting.attribution import build_pnl_attribution_from_serialized
from app.accounting.performance import (
    compute_benchmark_comparison,
    compute_return_metrics,
    monthly_returns_frame,
    ytd_from_monthly,
)
from app.accounting.pdf_report.formatting import (
    label_for_event,
    safe_float,
)


@dataclass
class ReportData:
    run_id: str
    name: str
    kind: str
    created_at: str
    generated_at: str
    base_currency: str
    period_start: str
    period_end: str
    universe: str
    benchmark_label: str
    benchmark_short: str
    has_benchmark: bool
    rebalance_frequency: str
    overrides_text: str
    initial_capital: float | None
    final_nav: float | None
    summary: dict[str, Any]
    costs: dict[str, Any]
    pnl_attribution: dict[str, Any]
    nav: pd.Series
    returns: pd.Series
    benchmark_nav: pd.Series | None
    benchmark_returns: pd.Series | None
    benchmark: dict[str, Any] | None
    bm_metrics: dict[str, Any]
    comparison: dict[str, Any]
    monthly: pd.DataFrame
    benchmark_monthly: pd.DataFrame
    period_returns: list[dict[str, Any]]
    annual_returns: list[dict[str, Any]]
    exposure: pd.DataFrame
    exposure_stats: dict[str, Any]
    latest_holdings: pd.DataFrame
    latest_holdings_date: str | None
    holdings_count: int
    allocation_rows: list[dict[str, Any]]
    concentration: dict[str, Any]
    cash_latest: pd.DataFrame
    cash_latest_date: str | None
    cash_subaccounts: list[dict[str, Any]]
    latest_exposure: dict[str, Any]
    events: list[dict[str, Any]]
    event_counts: list[tuple[str, int]]
    fills: list[dict[str, Any]]
    rejected: list[dict[str, Any]]
    rejected_by_reason: dict[str, int]
    activity: dict[str, Any]
    trial_balanced: bool
    accounting_identity_error: float | None
    result: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    request: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)

    @property
    def ccy(self) -> str:
        return self.base_currency

    @property
    def bm_short(self) -> str:
        return self.benchmark_short

    def metric(self, key: str) -> float | None:
        return safe_float(self.summary.get(key))


def _series_from_rows(rows: list[dict], value_key: str, name: str) -> pd.Series:
    if not rows:
        return pd.Series(dtype=float, name=name)
    dates = pd.to_datetime([r.get("date") for r in rows], errors="coerce")
    vals = [safe_float(r.get(value_key)) for r in rows]
    pairs = [(d, v) for d, v in zip(dates, vals) if pd.notna(d) and v is not None]
    if not pairs:
        return pd.Series(dtype=float, name=name)
    idx, data = zip(*pairs)
    s = pd.Series(data, index=pd.DatetimeIndex(idx), dtype=float, name=name)
    return s[~s.index.duplicated(keep="last")].sort_index()


def _period_returns(
    returns: pd.Series, benchmark_returns: pd.Series | None
) -> list[dict[str, Any]]:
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
        try:
            return float((1.0 + s).prod() - 1.0)
        except Exception:
            return None

    periods = [
        ("1 Month", 21, False),
        ("3 Months", 63, False),
        ("6 Months", 126, False),
        ("Year to date", None, True),
        ("1 Year", 252, False),
        ("Since inception", None, False),
    ]
    out: list[dict[str, Any]] = []
    bm = benchmark_returns if benchmark_returns is not None else pd.Series(dtype=float)
    for label, n, ytd_flag in periods:
        p = cum(returns, n, ytd_flag)
        b = cum(bm, n, ytd_flag) if not bm.empty else None
        active = p - b if p is not None and b is not None else None
        out.append({"label": label, "strategy": p, "benchmark": b, "active": active})
    return out


def _annual_returns(
    monthly: pd.DataFrame, bm_monthly: pd.DataFrame | None
) -> list[dict[str, Any]]:
    if monthly.empty:
        return []
    ytd = ytd_from_monthly(monthly)
    bm_ytd = ytd_from_monthly(bm_monthly) if bm_monthly is not None and not bm_monthly.empty else pd.Series(dtype=float)
    years = sorted({int(y) for y in monthly.index} | {int(y) for y in bm_ytd.index})
    out = []
    for year in years:
        s = safe_float(ytd.loc[year]) if year in ytd.index else None
        b = safe_float(bm_ytd.loc[year]) if year in bm_ytd.index else None
        out.append({
            "year": year, "strategy": s, "benchmark": b,
            "active": (s - b) if s is not None and b is not None else None,
        })
    return out


def _exposure_stats(exposure: pd.DataFrame) -> dict[str, Any]:
    if exposure is None or exposure.empty or "nav" not in exposure.columns:
        return {}
    df = exposure.copy()
    df["nav"] = pd.to_numeric(df["nav"], errors="coerce")
    nav = df["nav"].replace(0, np.nan).abs()

    def pct(col: str) -> pd.Series:
        if col not in df.columns:
            return pd.Series(dtype=float)
        return pd.to_numeric(df[col], errors="coerce") / nav

    long_pct = pct("securities")
    short_pct = pct("short_securities")
    fut_pct = pct("futures_notional")
    cash_pct = pct("cash")
    free_pct = pct("free_cash")
    gross_pct = pct("gross_exposure")
    if gross_pct.dropna().empty and not long_pct.empty:
        gross_pct = long_pct.fillna(0) + short_pct.fillna(0) + fut_pct.fillna(0)
    net_pct = long_pct.fillna(0) - short_pct.fillna(0)
    out = {
        "avg_gross": safe_float(gross_pct.mean()),
        "max_gross": safe_float(gross_pct.max()),
        "min_gross": safe_float(gross_pct.min()),
        "avg_long": safe_float(long_pct.mean()),
        "max_long": safe_float(long_pct.max()),
        "avg_short": safe_float(short_pct.mean()),
        "max_short": safe_float(short_pct.max()),
        "avg_net": safe_float(net_pct.mean()),
        "max_net": safe_float(net_pct.max()),
        "min_net": safe_float(net_pct.min()),
        "avg_cash": safe_float(cash_pct.mean()),
        "min_free_cash": safe_float(free_pct.min()) if not free_pct.empty else None,
        "avg_futures": safe_float(fut_pct.mean()) if not fut_pct.empty else None,
        "max_futures": safe_float(fut_pct.max()) if not fut_pct.empty else None,
    }
    if "margin_loan" in df.columns:
        loan = pd.to_numeric(df["margin_loan"], errors="coerce")
        out["max_margin_loan"] = safe_float(loan.max())
        out["avg_margin_loan"] = safe_float(loan.mean())
    if "futures_margin_deposit" in df.columns:
        fm = pd.to_numeric(df["futures_margin_deposit"], errors="coerce")
        out["max_futures_margin"] = safe_float(fm.max())
    return out


def _allocation_rows(
    holdings: pd.DataFrame, cash_total: float | None, final_nav: float | None
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    nav = final_nav or 0.0
    if holdings is not None and not holdings.empty and nav > 0:
        grouped = holdings.groupby(
            [holdings["asset_class"].astype(str).str.title(), holdings["side"].astype(str).str.title()]
        )["market_value_base"].sum()
        for (asset_class, side), mv in grouped.items():
            mv_f = safe_float(mv) or 0.0
            if abs(mv_f) <= 1e-9:
                continue
            rows.append({
                "label": f"{asset_class} — {side}",
                "value_base": mv_f,
                "weight": mv_f / nav,
            })
    if cash_total is not None and abs(cash_total) > 1e-9 and nav > 0:
        rows.append({
            "label": "Cash & equivalents (incl. restricted)",
            "value_base": float(cash_total),
            "weight": float(cash_total) / nav,
        })
    rows.sort(key=lambda r: abs(r["value_base"]), reverse=True)
    return rows


def _concentration(holdings: pd.DataFrame, final_nav: float | None, exposure_last: dict) -> dict[str, Any]:
    if holdings is None or holdings.empty:
        return {}
    frame = holdings.copy()
    frame["abs_value"] = pd.to_numeric(frame["market_value_base"], errors="coerce").abs()
    total_abs = float(frame["abs_value"].sum())
    top10 = float(frame.sort_values("abs_value", ascending=False).head(10)["abs_value"].sum())
    nav = final_nav or 0.0
    out = {
        "positions": int(len(frame)),
        "long_positions": int((frame["side"].astype(str).str.lower() == "long").sum()),
        "short_positions": int((frame["side"].astype(str).str.lower() == "short").sum()),
        "top10_pct_gross": top10 / total_abs if total_abs > 0 else None,
        "largest_position_pct_nav": float(frame["abs_value"].max() / nav) if nav else None,
    }
    if exposure_last:
        gross = safe_float(exposure_last.get("gross_exposure"))
        cash = safe_float(exposure_last.get("cash"))
        out["gross_exposure_pct_nav"] = gross / nav if (gross is not None and nav) else None
        out["net_cash_pct_nav"] = cash / nav if (cash is not None and nav) else None
    return out


def build_report_data(run_id: str) -> ReportData:
    run = run_store.get_run(run_id)
    if run is None:
        raise KeyError(f"unknown run {run_id!r}")
    frames = run_store.export_frames(run_id)
    result = run.get("result") or {}
    summary = {**(run.get("summary") or {}), **(result.get("summary") or {})}
    request = run.get("request") or {}
    settings = run.get("settings") or {}
    diagnostics = result.get("diagnostics") or run.get("diagnostics") or {}

    nav = _series_from_rows(result.get("nav") or [], "nav", "nav")
    if nav.empty and isinstance(frames.get("nav"), pd.DataFrame) and not frames["nav"].empty:
        nav = _series_from_rows(frames["nav"].to_dict("records"), "nav", "nav")
    returns = _series_from_rows(result.get("returns") or [], "return", "return")
    if returns.empty and len(nav) > 1:
        returns = nav.pct_change().fillna(0.0)
        returns.name = "return"
    if returns.empty and not nav.empty:
        initial = safe_float(summary.get("initial_capital")) or float(nav.iloc[0])
        first = (float(nav.iloc[0]) / initial - 1.0) if initial else 0.0
        returns = pd.Series([first], index=nav.index[:1], dtype=float, name="return")

    benchmark = result.get("benchmark") or None
    benchmark_nav = None
    benchmark_returns = None
    bm_metrics: dict[str, Any] = {}
    comparison: dict[str, Any] = {}
    if isinstance(benchmark, dict) and benchmark:
        benchmark_nav = _series_from_rows(benchmark.get("nav") or [], "nav", "benchmark")
        benchmark_returns = _series_from_rows(benchmark.get("returns") or [], "return", "benchmark_return")
        if benchmark_nav is not None and benchmark_nav.empty:
            benchmark_nav = None
        if benchmark_returns is not None and benchmark_returns.empty:
            benchmark_returns = None
        bm_metrics = dict(benchmark.get("metrics") or {})
        if benchmark_returns is not None and not benchmark_returns.empty and not bm_metrics:
            bm_metrics = compute_return_metrics(benchmark_returns)
        comparison = dict(benchmark.get("comparison") or {})
        if not comparison and benchmark_returns is not None and not benchmark_returns.empty and not returns.empty:
            comparison = compute_benchmark_comparison(returns, benchmark_returns)

    monthly = monthly_returns_frame(returns) if not returns.empty else pd.DataFrame()
    bm_monthly = (
        monthly_returns_frame(benchmark_returns)
        if benchmark_returns is not None and not benchmark_returns.empty
        else pd.DataFrame()
    )

    # Exposure / holdings / cash
    exposure = pd.DataFrame(result.get("exposure") or [])
    if exposure.empty and isinstance(frames.get("exposure"), pd.DataFrame):
        exposure = frames["exposure"].copy()
    exposure_stats = _exposure_stats(exposure)
    latest_exposure = exposure.iloc[-1].to_dict() if not exposure.empty else {}

    holdings_raw = frames.get("holdings") if isinstance(frames.get("holdings"), pd.DataFrame) else pd.DataFrame()
    latest_holdings = pd.DataFrame()
    latest_holdings_date = None
    if not holdings_raw.empty:
        holdings = holdings_raw.copy()
        holdings["date"] = holdings["date"].astype(str)
        latest_holdings_date = holdings["date"].max()
        latest_holdings = holdings[holdings["date"] == latest_holdings_date].copy()
        latest_holdings["abs_value"] = pd.to_numeric(
            latest_holdings.get("market_value_base"), errors="coerce"
        ).abs()
        latest_holdings = latest_holdings.sort_values("abs_value", ascending=False)

    cash_df = frames.get("cash_history") if isinstance(frames.get("cash_history"), pd.DataFrame) else pd.DataFrame()
    cash_latest = pd.DataFrame()
    cash_latest_date = None
    if not cash_df.empty:
        cash = cash_df.copy()
        cash["date"] = cash["date"].astype(str)
        cash_latest_date = cash["date"].max()
        cash_latest = cash[cash["date"] == cash_latest_date].copy()
    cash_total = None
    if not cash_latest.empty and "total_base" in cash_latest.columns:
        vals = pd.to_numeric(cash_latest["total_base"], errors="coerce")
        if vals.notna().any():
            cash_total = float(vals.sum())
    if cash_total is None and latest_exposure:
        cash_total = safe_float(latest_exposure.get("cash"))

    try:
        holdings_payload = run_store.get_holdings(run_id)
        subaccounts = list(holdings_payload.get("cash_subaccounts") or [])
    except Exception:  # noqa: BLE001 - report should never fail because ancillary detail is absent
        subaccounts = []

    final_nav = safe_float(summary.get("final_nav"))
    if final_nav is None and not nav.empty:
        final_nav = float(nav.iloc[-1])
    initial_capital = safe_float(summary.get("initial_capital"))
    if initial_capital is None:
        initial_capital = safe_float(settings.get("aum"))

    allocation_rows = _allocation_rows(latest_holdings, cash_total, final_nav)
    concentration = _concentration(latest_holdings, final_nav, latest_exposure)

    # Events / activity
    try:
        events = run_store.get_events(run_id)
    except Exception:  # noqa: BLE001
        events = list(result.get("events") or [])
    counts: dict[str, int] = {}
    for e in events:
        key = str(e.get("event") or "event")
        counts[key] = counts.get(key, 0) + 1
    event_counts = sorted(
        [(label_for_event(k), v) for k, v in counts.items()],
        key=lambda kv: (-kv[1], kv[0]),
    )

    fills = list(result.get("fills") or [])
    rejected = list(result.get("rejected") or [])
    raw_reason_counts = (
        summary.get("rejected_by_reason")
        or result.get("rejected_by_reason")
        or {}
    )
    rejected_by_reason: dict[str, int] = {}
    if isinstance(raw_reason_counts, dict) and raw_reason_counts:
        for key, value in raw_reason_counts.items():
            try:
                rejected_by_reason[str(key)] = int(value)
            except (TypeError, ValueError):
                continue
    if not rejected_by_reason:
        for item in rejected:
            key = str(item.get("reason") or "unknown")
            rejected_by_reason[key] = rejected_by_reason.get(key, 0) + 1
    rejected_by_reason = dict(
        sorted(rejected_by_reason.items(), key=lambda kv: (-kv[1], kv[0]))
    )
    trading_days = summary.get("trading_days")
    if trading_days is None:
        trading_days = len(nav)
    trial = result.get("trial_balance") or {}
    identity = result.get("accounting_identity") or {}
    activity = {
        "fills": summary.get("fills", len(fills)),
        "rejected": summary.get("rejected", len(rejected)),
        "residuals": summary.get("residuals", 0),
        "trading_days": trading_days,
        "trial_balanced": bool(trial.get("balanced")),
        "accounting_identity_error": safe_float(identity.get("accounting_identity_error")),
    }

    period_start = nav.index[0].date().isoformat() if len(nav) else (
        str(request.get("start") or "—")
    )
    period_end = nav.index[-1].date().isoformat() if len(nav) else (
        str(request.get("end") or "—")
    )
    universe = request.get("universe_index") or request.get("symbols") or "—"
    if isinstance(universe, (list, tuple)):
        universe = ", ".join(str(x) for x in universe)
    universe = str(universe)
    if len(universe) > 150:
        universe = universe[:147] + "..."

    if isinstance(benchmark, dict) and benchmark:
        benchmark_name = str(benchmark.get("name") or "Benchmark")
        benchmark_symbol = str(benchmark.get("symbol") or "")
        benchmark_label = f"{benchmark_name} ({benchmark_symbol})" if benchmark_symbol else benchmark_name
        benchmark_short = benchmark_symbol or benchmark_name
    else:
        benchmark_name = "No benchmark attached"
        benchmark_symbol = ""
        benchmark_label = "No benchmark attached (fixed-symbol universe)"
        benchmark_short = "—"

    override_freq = (diagnostics.get("strategy_settings_overrides") or {}).get("rebalance_frequency")
    rebalance_frequency = str(
        request.get("rebalance_frequency") or override_freq or settings.get("rebalance_frequency") or "—"
    ).title()
    overrides = diagnostics.get("strategy_settings_overrides") or {}
    overrides_text = (
        ", ".join(f"{k}={v}" for k, v in overrides.items())
        if isinstance(overrides, dict) and overrides else "None"
    )

    period_returns = _period_returns(returns, benchmark_returns)
    annual_returns = _annual_returns(monthly, bm_monthly)
    costs = dict(result.get("cost_totals") or summary.get("cost_totals") or {})
    avg_nav_pdf = float(nav.mean()) if len(nav) else None
    pnl_attribution = result.get("pnl_attribution")
    if (
        not isinstance(pnl_attribution, dict)
        or not pnl_attribution.get("components")
        or "assets" not in pnl_attribution
    ):
        pnl_attribution = build_pnl_attribution_from_serialized(
            {**result, "base_currency": run.get("base_currency") or settings.get("base_currency")},
            avg_nav=avg_nav_pdf,
            summary=summary,
        )

    return ReportData(
        run_id=run_id,
        name=str(run.get("name") or "Unnamed Strategy"),
        kind=str(run.get("kind") or "backtest").title(),
        created_at=str(run.get("created_at") or ""),
        generated_at=datetime.now(timezone.utc).strftime("%d %B %Y, %H:%M UTC"),
        base_currency=str(run.get("base_currency") or settings.get("base_currency") or "USD").upper(),
        period_start=period_start,
        period_end=period_end,
        universe=universe,
        benchmark_label=benchmark_label,
        benchmark_short=benchmark_short,
        has_benchmark=bool(benchmark),
        rebalance_frequency=rebalance_frequency,
        overrides_text=overrides_text,
        initial_capital=initial_capital,
        final_nav=final_nav,
        summary=summary,
        costs=costs,
        pnl_attribution=pnl_attribution,
        nav=nav,
        returns=returns,
        benchmark_nav=benchmark_nav,
        benchmark_returns=benchmark_returns,
        benchmark=benchmark,
        bm_metrics=bm_metrics,
        comparison=comparison,
        monthly=monthly,
        benchmark_monthly=bm_monthly,
        period_returns=period_returns,
        annual_returns=annual_returns,
        exposure=exposure,
        exposure_stats=exposure_stats,
        latest_holdings=latest_holdings,
        latest_holdings_date=latest_holdings_date,
        holdings_count=len(latest_holdings),
        allocation_rows=allocation_rows,
        concentration=concentration,
        cash_latest=cash_latest,
        cash_latest_date=cash_latest_date,
        cash_subaccounts=subaccounts,
        latest_exposure=latest_exposure,
        events=events,
        event_counts=event_counts,
        fills=fills,
        rejected=rejected,
        rejected_by_reason=rejected_by_reason,
        activity=activity,
        trial_balanced=bool(trial.get("balanced")),
        accounting_identity_error=safe_float(identity.get("accounting_identity_error")),
        result=result,
        settings=settings,
        request=request,
        diagnostics=diagnostics,
    )
