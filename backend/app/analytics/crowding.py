"""Correlation & crowding risk: how correlated is a strategy's realized return stream to a
basket of widely-held factor/style indices (Momentum, Value, Quality, Low-Vol, Size)? A
manager with a strong standalone Sharpe that turns out to be highly correlated with a factor
everyone already owns adds far less diversification value than the headline number suggests,
and crowded factor trades are also the ones most prone to synchronized unwinds. See
docs/FUTURE_IDEAS.md #13.

Distinct from `ex_post.py`'s `correlation`/`r_squared` (which are always against whichever
single `benchmark_symbol` a run happens to specify) -- this checks against a fixed basket of
factor proxies, independent of the chosen benchmark."""

from __future__ import annotations

from datetime import date

import pandas as pd

from app.data.feed import DataFeed

# Liquid, widely-tracked single-factor ETF proxies -- not an attempt at a "true" academic factor
# construction (that would need a long/short, rebalanced-monthly portfolio), just the standard,
# readily-available real-world proxies an allocator would actually compare a manager against.
DEFAULT_FACTOR_PROXIES: dict[str, str] = {
    "MTUM": "Momentum",
    "VLUE": "Value",
    "QUAL": "Quality",
    "USMV": "Low Volatility",
    "IWM": "Size (small-cap)",
}

DEFAULT_ROLLING_WINDOW_DAYS = 63  # ~1 quarter of trading days


def factor_correlations(
    feed: DataFeed,
    returns: pd.Series,
    proxies: dict[str, str] | None = None,
    rolling_window: int = DEFAULT_ROLLING_WINDOW_DAYS,
) -> list[dict]:
    """For each factor proxy symbol, computes the full-window correlation of `returns` (the
    strategy's own daily net returns) against the proxy's daily returns, plus a rolling
    correlation series -- a static full-window number can hide a strategy that only recently
    became crowded into a factor. Silently skips a proxy with no overlapping price data, same
    convention `compute_benchmark_comparisons` uses for a bad extra benchmark symbol.

    Returns a list of `{symbol, factor_name, correlation, rolling_correlation: [{date, value}]}`."""
    proxies = proxies if proxies is not None else DEFAULT_FACTOR_PROXIES
    if returns.empty:
        return []
    start = returns.index.min().date()
    end = returns.index.max().date()

    results: list[dict] = []
    for symbol, factor_name in proxies.items():
        bars = feed.get_eod_bars(symbol, start, end)
        if bars is None or bars.empty or "close" not in bars.columns:
            continue
        dividend = bars["dividend"] if "dividend" in bars.columns else 0.0
        proxy_returns = ((bars["close"].diff() + dividend) / bars["close"].shift(1)).reindex(
            returns.index
        )
        if proxy_returns.dropna().empty:
            continue
        proxy_returns = proxy_returns.fillna(0.0)

        full_window_corr = returns.corr(proxy_returns)
        rolling_corr = returns.rolling(rolling_window).corr(proxy_returns).dropna()

        results.append(
            {
                "symbol": symbol,
                "factor_name": factor_name,
                "correlation": float(full_window_corr) if pd.notna(full_window_corr) else None,
                "rolling_correlation": [
                    {"date": str(d.date()), "value": float(v)} for d, v in rolling_corr.items()
                ],
            }
        )
    return results
