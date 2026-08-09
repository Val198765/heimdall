"""Forward-looking (ex ante) risk metrics for a live portfolio's current target weights --
Norgate historical data only, no IBKR connection needed at all. Reuses the same shrinkage-
covariance risk model `/risk/optimize` already trusts (see analytics/ex_ante.py), just scoped to
one saved portfolio's target weights instead of a sleeve-allocation search.

Deliberately independent of the account's actual holdings/broker state -- this is "how risky is
the *target* book," not "how risky is the trade to get there" (that's `rebalance.RebalanceStats`
territory). Keeping it IBKR-free means it's safe to compute as often as wanted without adding to
the account's connection/request load.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from pydantic import BaseModel

from app.analytics.ex_ante import (
    forecast_cvar,
    forecast_tracking_error,
    forecast_var,
    shrinkage_covariance,
)
from app.data.feed import DataFeed, get_eod_bars_bulk

# Trading-day lookback windows -- roughly 1M/3M/6M/1Y. 1Y is close to this account's ~2yr
# Norgate history cap already documented elsewhere (docs/DATA.md); shown side by side since a
# recent-vol-regime estimate (1M) and a longer-run one (1Y) can meaningfully disagree.
LOOKBACK_WINDOWS: dict[str, int] = {"1M": 21, "3M": 63, "6M": 126, "1Y": 252}


class ExAnteRiskMetrics(BaseModel):
    window: str
    lookback_days: int
    observations: int
    forecast_volatility_annualized: float
    benchmark_volatility_annualized: float
    forecast_tracking_error_annualized: float
    forecast_beta: float | None
    forecast_var_95: float
    forecast_cvar_95: float


def compute_ex_ante_risk(
    target_weights: dict[str, float],
    benchmark_symbol: str,
    feed: DataFeed,
    as_of: date,
) -> list[ExAnteRiskMetrics]:
    """One `ExAnteRiskMetrics` per window in `LOOKBACK_WINDOWS` that has enough clean history --
    a window is silently skipped (not errored) if too few symbols have a full, gap-free return
    series over it, e.g. a very short lookback right after a new listing."""
    symbols = sorted(set(target_weights) | {benchmark_symbol})
    results: list[ExAnteRiskMetrics] = []

    for window_name, lookback_days in LOOKBACK_WINDOWS.items():
        # Calendar-day buffer over the trading-day count so weekends/holidays don't shortchange
        # the window once non-trading days are filtered out.
        start = as_of - timedelta(days=int(lookback_days * 1.6) + 10)
        bars = get_eod_bars_bulk(feed, symbols, start, as_of)
        close = pd.DataFrame(
            {s: df["close"] for s, df in bars.items() if df is not None and not df.empty}
        )
        if close.empty:
            continue

        returns = close.pct_change(fill_method=None).dropna(how="all").tail(lookback_days)
        returns = returns.dropna(axis=1, how="any")
        if len(returns) < 2 or benchmark_symbol not in returns.columns:
            continue

        cov = shrinkage_covariance(returns)
        w = pd.Series(target_weights).reindex(cov.columns).fillna(0.0)
        b = pd.Series(0.0, index=cov.columns)
        b[benchmark_symbol] = 1.0
        active = w - b

        beta = None
        cov_pb = float(w.to_numpy() @ cov[benchmark_symbol].to_numpy())
        var_b = float(cov.loc[benchmark_symbol, benchmark_symbol])
        if var_b > 0:
            beta = cov_pb / var_b

        results.append(
            ExAnteRiskMetrics(
                window=window_name,
                lookback_days=lookback_days,
                observations=len(returns),
                forecast_volatility_annualized=forecast_tracking_error(w, cov),
                benchmark_volatility_annualized=forecast_tracking_error(b, cov),
                forecast_tracking_error_annualized=forecast_tracking_error(active, cov),
                forecast_beta=beta,
                forecast_var_95=forecast_var(w, cov, confidence=0.95),
                forecast_cvar_95=forecast_cvar(w, cov, confidence=0.95),
            )
        )

    return results
