"""Performance, benchmark and monthly-return analytics for accounting backtests.

Reuses the existing ex-post analytics (`app.analytics.ex_post`) so the accounting path,
live trading and the fact sheet share the same metric definitions.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from app.analytics import ex_post

PERIODS_PER_YEAR = 252


def _clean_returns(returns: pd.Series | list[float]) -> pd.Series:
    s = pd.Series(returns, dtype=float) if not isinstance(returns, pd.Series) else returns.astype(float)
    s = s.replace([np.inf, -np.inf], np.nan).dropna()
    if isinstance(s.index, pd.DatetimeIndex):
        s = s[~s.index.duplicated(keep="last")].sort_index()
    return s


def compute_return_metrics(
    returns: pd.Series | list[float], periods_per_year: int = PERIODS_PER_YEAR
) -> dict[str, Any]:
    """Standalone return/risk summary for one return stream (no benchmark required)."""
    r = _clean_returns(returns)
    n = len(r)
    if n == 0:
        return {
            "total_return": None,
            "annualized_return": None,
            "annualized_vol": None,
            "sharpe": None,
            "sortino": None,
            "calmar": None,
            "omega": None,
            "max_drawdown": None,
            "max_drawdown_duration_days": 0,
            "ulcer_index": None,
            "historical_var_95": None,
            "historical_cvar_95": None,
            "skewness": None,
            "kurtosis": None,
            "positive_day_rate": None,
            "best_day": None,
            "worst_day": None,
            "trading_days": 0,
        }
    total = float((1.0 + r).prod() - 1.0)
    ann_return = None
    if n > 0 and (1.0 + total) > 0:
        try:
            ann_return = float((1.0 + total) ** (periods_per_year / n) - 1.0)
        except (OverflowError, ValueError):
            ann_return = None
    ann_vol = float(r.std(ddof=1) * math.sqrt(periods_per_year)) if n > 1 else None
    return {
        "total_return": ex_post.safe_float(total),
        "annualized_return": ex_post.safe_float(ann_return) if ann_return is not None else None,
        "annualized_vol": ex_post.safe_float(ann_vol) if ann_vol is not None else None,
        "sharpe": ex_post.safe_float(ex_post.sharpe_ratio(r, 0.0, periods_per_year)),
        "sortino": ex_post.safe_float(ex_post.sortino_ratio(r, 0.0, periods_per_year)),
        "calmar": ex_post.safe_float(ex_post.calmar_ratio(r, periods_per_year)),
        "omega": ex_post.safe_float(ex_post.omega_ratio(r)),
        "max_drawdown": ex_post.safe_float(ex_post.max_drawdown(r)),
        "max_drawdown_duration_days": ex_post.max_drawdown_duration_days(r),
        "ulcer_index": ex_post.safe_float(ex_post.ulcer_index(r)),
        "historical_var_95": ex_post.safe_float(ex_post.historical_var(r)),
        "historical_cvar_95": ex_post.safe_float(ex_post.historical_cvar(r)),
        "skewness": ex_post.safe_float(ex_post.skewness(r)),
        "kurtosis": ex_post.safe_float(ex_post.kurtosis(r)),
        "positive_day_rate": ex_post.safe_float((r > 0).mean()),
        "best_day": float(r.max()),
        "worst_day": float(r.min()),
        "trading_days": n,
    }


def compute_benchmark_comparison(
    portfolio_returns: pd.Series, benchmark_returns: pd.Series
) -> dict[str, Any]:
    """Ex-post portfolio-vs-benchmark metrics (IR, tracking error, alpha/beta, capture, etc.)."""
    aligned = pd.concat(
        [
            _clean_returns(portfolio_returns).rename("portfolio"),
            _clean_returns(benchmark_returns).rename("benchmark"),
        ],
        axis=1,
    ).dropna()
    if len(aligned) < 2:
        return {}
    p = aligned["portfolio"]
    b = aligned["benchmark"]
    try:
        return ex_post.compute_metrics(p, b, risk_free=0.0)
    except Exception:  # noqa: BLE001 - never fail a report over a degenerate metric
        return {}


def monthly_returns_frame(returns: pd.Series) -> pd.DataFrame:
    """Calendar-month returns as a year x month (1..12) DataFrame; empty if no data."""
    r = _clean_returns(returns)
    if r.empty or not isinstance(r.index, pd.DatetimeIndex):
        return pd.DataFrame()
    grouped = (1.0 + r).groupby([r.index.year, r.index.month]).prod() - 1.0
    frame = grouped.unstack(level=1)
    frame = frame.reindex(columns=range(1, 13))
    frame.index.name = "year"
    return frame


def ytd_from_monthly(frame: pd.DataFrame) -> pd.Series:
    if frame.empty:
        return pd.Series(dtype=float)
    return (1.0 + frame).prod(axis=1, min_count=1) - 1.0


def build_benchmark_payload(
    *,
    portfolio_nav: pd.Series,
    portfolio_returns: pd.Series,
    benchmark_bars: pd.DataFrame,
    symbol: str,
    name: str,
    kind: str,
) -> dict[str, Any]:
    """Align an index price series to the portfolio's NAV dates and compute comparison stats."""
    if benchmark_bars is None or benchmark_bars.empty or "close" not in benchmark_bars.columns:
        return {}
    nav = portfolio_nav.astype(float)
    if nav.empty:
        return {}
    idx = pd.DatetimeIndex(nav.index).normalize()
    closes = pd.to_numeric(benchmark_bars["close"], errors="coerce").dropna().astype(float)
    if closes.empty:
        return {}
    closes.index = pd.to_datetime(closes.index).normalize()
    closes = closes[~closes.index.duplicated(keep="last")].sort_index()
    aligned = closes.reindex(closes.index.union(idx)).ffill().reindex(idx)
    if aligned.isna().all():
        return {}
    if (aligned.dropna() <= 0).any():
        return {}

    # Causal returns only: leading benchmark gaps map to 0 return (never backfill a future
    # benchmark price into earlier portfolio dates).
    bm_returns = aligned.pct_change().fillna(0.0)
    bm_returns.index = pd.DatetimeIndex(bm_returns.index).normalize()
    port_returns = portfolio_returns.copy()
    port_returns.index = pd.DatetimeIndex(port_returns.index).normalize()
    aligned_returns = pd.concat(
        [port_returns.rename("portfolio"), bm_returns.rename("benchmark")], axis=1
    ).dropna()
    comparison = (
        compute_benchmark_comparison(aligned_returns["portfolio"], aligned_returns["benchmark"])
        if len(aligned_returns) >= 2
        else {}
    )
    bm_metrics = compute_return_metrics(bm_returns)
    bm_nav = float(nav.iloc[0]) * (1.0 + bm_returns).cumprod()
    bm_nav.index = nav.index
    return {
        "symbol": symbol,
        "name": name,
        "kind": kind,
        "nav": [
            {"date": ts.date().isoformat(), "nav": float(v)} for ts, v in bm_nav.items()
        ],
        "returns": [
            {"date": ts.date().isoformat(), "return": float(v)} for ts, v in bm_returns.items()
        ],
        "metrics": bm_metrics,
        "comparison": comparison,
    }
