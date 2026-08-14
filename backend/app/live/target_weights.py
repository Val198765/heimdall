"""Turns a `SavedPortfolio` (a named blend of sleeves) into today's target weights for live
rebalancing, using the exact same signal logic a backtest would -- no parallel weight-generation
path to drift out of sync with what's been validated in Strategy Console/Portfolio Builder.

`engine/sleeves.py`'s `compute_sleeve_returns` already runs each sleeve's strategy code through
`BacktestEngine` and returns a `BacktestResult` per sleeve, including `weights_history` (one row
per rebalance day, columns = symbols). For a backtest that whole history gets blended into a
return series (`blend_sleeves`); for a live rebalance we only need the *last* row -- the most
recent signal -- combined by each sleeve's capital weight, the same way `blend_sleeves` combines
return series by weight.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from app.core.portfolio_store import SavedPortfolio
from app.data.feed import DataFeed
from app.engine.sleeves import SleeveSpec, compute_sleeve_returns

# Norgate's point-in-time membership convention appends `-YYYYMM` to a symbol for a delisted,
# renamed, or gone-private instrument (e.g. "EA-202608") so a *backtest* over `universe_index`
# can still see and correctly attribute that history. Those shell tickers are never valid,
# currently-tradable IBKR contracts -- a strategy whose most recent rebalance signal still
# includes one (typical right before/around a delisting event) must not have it reach the
# live order pipeline. Confirmed the hard way: `IBKRClient.qualify` silently echoes back an
# unqualified contract for an unrecognized symbol, which then crashes deep inside `ib_async`
# (`AttributeError: 'NoneType' object has no attribute 'secIdType'`) instead of a clean error.
_DELISTED_SHELL_SUFFIX_RE = re.compile(r"-\d{6}$")

# How far back to fetch when looking for each sleeve's most recent rebalance signal. Only the
# last row of `weights_history` is used, but a sleeve on a monthly `rebalance_frequency` may not
# have rebalanced in the last few days -- 45 calendar days safely covers a monthly cadence with
# room to spare, while staying a small, fast window compared to a full backtest fetch.
DEFAULT_LOOKBACK_DAYS = 45


def compute_live_target_weights(
    portfolio: SavedPortfolio,
    feed: DataFeed,
    as_of: date,
    rebalance_frequency: str = "daily",
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
) -> dict[str, float]:
    """Target weights {symbol: weight} as of the most recent rebalance signal on or before
    `as_of`, for each sleeve in `portfolio`, blended by each sleeve's capital `weight`. Raises
    `StrategyRunError` (propagated from `compute_sleeve_returns`) on a bad strategy or missing
    data -- the same failure mode a backtest run would hit."""

    sleeves = [
        SleeveSpec(
            s.name, s.code, s.symbols, s.universe_index, 0, s.enforce_membership_eligibility
        )
        for s in portfolio.sleeves
    ]
    start = as_of - timedelta(days=lookback_days)

    sleeve_results, _benchmark_returns = compute_sleeve_returns(
        sleeves, portfolio.benchmark_symbol, start, as_of, feed,
        rebalance_frequency=rebalance_frequency,
        # This runs inside the same process as the live ib_async.IB() connection (a persistent
        # asyncio event loop + open socket) -- forking a worker process here (what multi-sleeve
        # auto-parallelization does) is unsafe alongside that. See compute_sleeve_returns's
        # `allow_parallel` docstring for the confirmed SystemExit this caused before it was set.
        allow_parallel=False,
    )

    target_weights: dict[str, float] = {}
    for sleeve in portfolio.sleeves:
        weights_history = sleeve_results[sleeve.name].weights_history
        if weights_history.empty:
            continue
        last_signal = weights_history.iloc[-1].dropna()
        for symbol, weight in last_signal.items():
            if _DELISTED_SHELL_SUFFIX_RE.search(symbol):
                continue
            target_weights[symbol] = target_weights.get(symbol, 0.0) + sleeve.weight * float(weight)

    return target_weights


def latest_close_prices(feed: DataFeed, symbols: set[str], as_of: date) -> dict[str, float]:
    """Most recent close on or before `as_of` for each symbol -- the same EOD close the
    strategy's own signal was computed from, so the trade list's dollar sizing is consistent
    with the data that produced `target_weights`, not a separate live-quote source."""
    start = as_of - timedelta(days=DEFAULT_LOOKBACK_DAYS)
    prices: dict[str, float] = {}
    for symbol in symbols:
        bars = feed.get_eod_bars(symbol, start, as_of)
        if bars is not None and not bars.empty:
            prices[symbol] = float(bars["close"].iloc[-1])
    return prices
