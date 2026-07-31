"""Analytics needed for the PDF/Excel tear-sheet export that don't fit `ex_post.py`'s
per-return-series shape -- these need price/weights history, not just a returns Series.
Modeled on the stats JMTL's `Master_Backtest.py` (github.com/Val198765/JMTL-Index-Series)
computes for its own fact sheet/workbook export, adapted to this codebase's data shapes."""

from __future__ import annotations

import numpy as np
import pandas as pd

TRAILING_HORIZONS: dict[str, pd.DateOffset | None] = {
    "1m": pd.DateOffset(months=1),
    "3m": pd.DateOffset(months=3),
    "6m": pd.DateOffset(months=6),
    "1y": pd.DateOffset(years=1),
    "3y": pd.DateOffset(years=3),
    "5y": pd.DateOffset(years=5),
    "10y": pd.DateOffset(years=10),
}
ANNUALIZE_HORIZONS = {"3y": 3, "5y": 5, "10y": 10}  # years -> CAGR exponent for multi-year horizons


def trailing_horizon_returns(value_series: pd.Series) -> dict[str, float | None]:
    """`value_series` is any monotonically-dated cumulative value (NAV or `(1+returns).cumprod()`
    equity curve) -- returns 1M/3M/6M/YTD/1Y/3Y/5Y/10Y (multi-year ones annualized) plus SI
    (since-inception, annualized), `None` where the series doesn't go back far enough. Same
    date-offset + `searchsorted`-to-nearest-available-date approach JMTL's script uses."""
    if value_series.empty:
        return {k: None for k in (*TRAILING_HORIZONS, "ytd", "si")}
    value_series = value_series.sort_index()
    cutoff_date = value_series.index[-1]
    cutoff_value = float(value_series.iloc[-1])
    first_date = value_series.index[0]

    out: dict[str, float | None] = {}
    for name, offset in TRAILING_HORIZONS.items():
        target = cutoff_date - offset
        if target < first_date:
            out[name] = None
            continue
        pos = value_series.index.searchsorted(target)
        pos = min(pos, len(value_series) - 1)
        base_value = float(value_series.iloc[pos])
        simple_return = (cutoff_value / base_value) - 1.0 if base_value else None
        years = ANNUALIZE_HORIZONS.get(name)
        if simple_return is not None and years:
            out[name] = (1.0 + simple_return) ** (1.0 / years) - 1.0
        else:
            out[name] = simple_return

    ytd_boundary = pd.Timestamp(year=cutoff_date.year, month=1, day=1)
    prior_year = value_series.index[value_series.index < ytd_boundary]
    ytd_base_idx = prior_year[-1] if len(prior_year) > 0 else value_series.index[0]
    ytd_base = float(value_series.loc[ytd_base_idx])
    out["ytd"] = (cutoff_value / ytd_base) - 1.0 if ytd_base else None

    total_years = max((cutoff_date - first_date).days / 365.25, 1e-9)
    out["si"] = (cutoff_value / float(value_series.iloc[0])) ** (1.0 / total_years) - 1.0 if len(value_series) > 1 else None
    return out


def monthly_returns_table(returns: pd.Series) -> dict[str, dict[str, float]]:
    """Year -> month ("1".."12") -> that month's return, for a monthly-returns heatmap. The
    first calendar month's "return" is the cumulative return from series start to that month's
    end (there's no prior month-end to diff against), matching JMTL's convention."""
    if returns.empty:
        return {}
    equity = (1 + returns).cumprod()
    monthly_equity = equity.resample("ME").last()
    monthly_returns = monthly_equity.pct_change()
    if len(monthly_returns) > 0:
        monthly_returns.iloc[0] = monthly_equity.iloc[0] - 1.0
    table: dict[str, dict[str, float]] = {}
    for date, value in monthly_returns.items():
        year = str(date.year)
        table.setdefault(year, {})[str(date.month)] = float(value)
    return table


def ttm_dividend_yield(
    weights_history: pd.DataFrame, bars_by_symbol: dict[str, pd.DataFrame], window: int = 252
) -> float:
    """Trailing-year sum of `weight * dividend / price` across every held symbol -- the
    portfolio's own realized dividend income as a fraction of NAV over the last ~252 trading
    days, not a forward-looking yield estimate."""
    if weights_history.empty:
        return 0.0
    trailing = weights_history.tail(window)
    total = 0.0
    for symbol in trailing.columns:
        bars = bars_by_symbol.get(symbol)
        if bars is None or bars.empty or "dividend" not in bars.columns:
            continue
        dividend = bars["dividend"].reindex(trailing.index).fillna(0.0)
        price = bars["close"].reindex(trailing.index).replace(0.0, np.nan)
        contribution = (trailing[symbol] * dividend / price).fillna(0.0)
        total += float(contribution.sum())
    return total


def top_holdings(weights_history: pd.DataFrame, n: int = 10) -> list[dict]:
    """The final rebalance's largest positions by absolute weight -- an as-of-now concentration
    snapshot, same "final row of weights_history" convention `compute_liquidity` uses."""
    if weights_history.empty:
        return []
    final = weights_history.iloc[-1]
    final = final[final != 0]
    if final.empty:
        return []
    ranked_index = final.abs().sort_values(ascending=False).index
    ranked = final.reindex(ranked_index).head(n)
    return [{"symbol": str(symbol), "weight": float(weight)} for symbol, weight in ranked.items()]


def daily_contribution(
    weights_history: pd.DataFrame, bars_by_symbol: dict[str, pd.DataFrame]
) -> pd.DataFrame:
    """Per-symbol daily return contribution (`weight * that day's total return`) -- which names
    drove the portfolio's return, and when. Deliberately simpler than the engine's own N -> N+1
    -> N+2 execution-lag timing model (see `engine/backtest.py`'s docstring): this scores each
    signal day's weight against that *same* day's price move, a reporting-level approximation
    good enough for "which names mattered" attribution, not a claim of bit-exact P&L replay."""
    if weights_history.empty:
        return pd.DataFrame(index=weights_history.index)
    symbols = list(weights_history.columns)
    close_df = pd.DataFrame(
        {s: bars_by_symbol[s]["close"] for s in symbols if s in bars_by_symbol and not bars_by_symbol[s].empty}
    ).reindex(weights_history.index)
    dividend_df = pd.DataFrame(
        {
            s: (bars_by_symbol[s]["dividend"] if "dividend" in bars_by_symbol[s].columns else pd.Series(0.0, index=bars_by_symbol[s].index))
            for s in symbols
            if s in bars_by_symbol and not bars_by_symbol[s].empty
        }
    ).reindex(weights_history.index).fillna(0.0)
    period_returns = (close_df.diff() + dividend_df) / close_df.shift(1)
    aligned_returns = period_returns.reindex(columns=symbols).fillna(0.0)
    return weights_history.fillna(0.0) * aligned_returns
