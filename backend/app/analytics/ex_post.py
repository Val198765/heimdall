"""Ex post (realized, after-the-fact) performance analytics.

All functions here compare a strategy's realized returns against its beta benchmark's
realized returns over the same period — alpha is only ever measured relative to beta.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def active_return(portfolio_returns: pd.Series, benchmark_returns: pd.Series) -> pd.Series:
    return portfolio_returns - benchmark_returns


def tracking_error(portfolio_returns: pd.Series, benchmark_returns: pd.Series, periods_per_year: int = 252) -> float:
    return active_return(portfolio_returns, benchmark_returns).std() * np.sqrt(periods_per_year)


def information_ratio(portfolio_returns: pd.Series, benchmark_returns: pd.Series, periods_per_year: int = 252) -> float:
    active = active_return(portfolio_returns, benchmark_returns)
    te = active.std()
    if te == 0:
        return float("nan")
    return (active.mean() / te) * np.sqrt(periods_per_year)


def hit_rate(portfolio_returns: pd.Series, benchmark_returns: pd.Series) -> float:
    active = active_return(portfolio_returns, benchmark_returns)
    return float((active > 0).mean())


def max_drawdown(returns: pd.Series) -> float:
    cumulative = (1 + returns).cumprod()
    running_max = cumulative.cummax()
    drawdown = cumulative / running_max - 1
    return float(drawdown.min())


def sharpe_ratio(
    returns: pd.Series, risk_free: float | pd.Series = 0.0, periods_per_year: int = 252
) -> float:
    """`risk_free` is an *annual decimal* rate (0.03 = 3%) — either a flat scalar (the whole
    period uses one rate, e.g. `EngineSettings.risk_free_rate`) or a date-indexed daily Series
    (each day uses the rate actually prevailing on that date — see
    `core/risk_free_rates.py::load_daily_risk_free_rate`), reindexed/forward-filled onto
    `returns`' own dates so gaps (a date the rate series doesn't have) don't drop return
    observations."""
    if isinstance(risk_free, pd.Series):
        daily_rate = risk_free.reindex(returns.index, method="ffill") / periods_per_year
    else:
        daily_rate = risk_free / periods_per_year
    excess = returns - daily_rate
    if excess.std() == 0:
        return float("nan")
    return (excess.mean() / excess.std()) * np.sqrt(periods_per_year)


def safe_float(value: float) -> float | None:
    """NaN doesn't survive JSON — collapse it to None so API responses stay valid JSON."""
    return None if value != value else float(value)  # NaN != NaN


def compute_metrics(
    portfolio_returns: pd.Series,
    benchmark_returns: pd.Series,
    risk_free: float | pd.Series = 0.0,
) -> dict[str, float | None]:
    """`risk_free` is an annual decimal rate — a flat scalar from Settings
    (`EngineSettings.risk_free_rate`), or the historical daily series from
    `core/risk_free_rates.py::load_daily_risk_free_rate` when available (see `sharpe_ratio`)."""
    return {
        "information_ratio": safe_float(information_ratio(portfolio_returns, benchmark_returns)),
        "tracking_error": safe_float(tracking_error(portfolio_returns, benchmark_returns)),
        "active_return_annualized": safe_float(
            active_return(portfolio_returns, benchmark_returns).mean() * 252
        ),
        "hit_rate": safe_float(hit_rate(portfolio_returns, benchmark_returns)),
        "max_drawdown": safe_float(max_drawdown(portfolio_returns)),
        "sharpe": safe_float(sharpe_ratio(portfolio_returns, risk_free)),
        "benchmark_sharpe": safe_float(sharpe_ratio(benchmark_returns, risk_free)),
    }
