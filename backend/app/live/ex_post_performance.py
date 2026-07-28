"""Ex post (realized) performance of the live paper account against a benchmark -- what
*actually* happened, from the NAV history log (`core/nav_history_store.py`), not a simulation.

This can only ever cover the period since NAV snapshots started being recorded (no backfill is
possible -- see that module's docstring). A short history is a real, honest limitation, not a
bug: this deliberately refuses to compute anything from fewer than 2 daily returns rather than
report a misleadingly precise-looking Sharpe ratio off one or two data points.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
from pydantic import BaseModel

from app.analytics.ex_post import compute_metrics
from app.api.schemas import Metrics
from app.core.nav_history_store import NavSnapshot
from app.data.feed import DataFeed

MIN_OBSERVATIONS = 2


class ExPostSeriesPoint(BaseModel):
    date: str
    portfolio_cum_return: float
    benchmark_cum_return: float


class ExPostPerformanceResult(BaseModel):
    ok: bool
    tracking_since: str | None = None
    n_days: int = 0
    series: list[ExPostSeriesPoint] = []
    metrics: Metrics | None = None
    error: str | None = None


def compute_ex_post_performance(
    history: list[NavSnapshot],
    benchmark_symbol: str,
    feed: DataFeed,
    risk_free: float = 0.0,
) -> ExPostPerformanceResult:
    if len(history) < MIN_OBSERVATIONS + 1:
        return ExPostPerformanceResult(
            ok=False,
            n_days=len(history),
            tracking_since=history[0].date if history else None,
            error=(
                f"Only {len(history)} day(s) of NAV history recorded so far -- need at least "
                f"{MIN_OBSERVATIONS + 1} (tracking started {history[0].date if history else 'today'}; "
                "there is no way to backfill history from before tracking began)."
            ),
        )

    nav = pd.Series(
        {h.date: h.net_liquidation for h in history}, dtype=float
    ).sort_index()
    nav.index = pd.to_datetime(nav.index)
    portfolio_returns = nav.pct_change(fill_method=None).dropna()

    start = date.fromisoformat(history[0].date)
    end = date.fromisoformat(history[-1].date)
    bench_bars = feed.get_eod_bars(benchmark_symbol, start, end)
    if bench_bars is None or bench_bars.empty:
        return ExPostPerformanceResult(
            ok=False, n_days=len(history), tracking_since=history[0].date,
            error=f"No price data available for benchmark {benchmark_symbol!r}.",
        )
    benchmark_returns = bench_bars["close"].pct_change(fill_method=None).dropna()

    # Align to trading days both series actually have -- NAV snapshots are calendar-day
    # (whenever the page happened to poll), benchmark bars are trading-day only.
    common_index = portfolio_returns.index.intersection(benchmark_returns.index)
    portfolio_returns = portfolio_returns.reindex(common_index)
    benchmark_returns = benchmark_returns.reindex(common_index)
    if len(common_index) < MIN_OBSERVATIONS:
        return ExPostPerformanceResult(
            ok=False, n_days=len(history), tracking_since=history[0].date,
            error="Not enough overlapping trading days between NAV history and benchmark data yet.",
        )

    portfolio_cum = (1 + portfolio_returns).cumprod() - 1
    benchmark_cum = (1 + benchmark_returns).cumprod() - 1
    series = [
        ExPostSeriesPoint(
            date=str(d.date()), portfolio_cum_return=float(p), benchmark_cum_return=float(b),
        )
        for d, p, b in zip(portfolio_cum.index, portfolio_cum.to_numpy(), benchmark_cum.to_numpy())
    ]

    metrics = Metrics(**compute_metrics(portfolio_returns, benchmark_returns, risk_free))

    return ExPostPerformanceResult(
        ok=True, tracking_since=history[0].date, n_days=len(history), series=series, metrics=metrics,
    )
