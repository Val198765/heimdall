"""Shared helper: run each of several strategy "sleeves" through the backtest engine and
collect their full results. Used by both the portfolio blend endpoint and the optimizer, so a
sleeve's returns/turnover/leverage are computed identically in both places."""

from __future__ import annotations

from datetime import date

import pandas as pd

from app.data.feed import DataFeed
from app.engine.backtest import BacktestEngine, BacktestResult
from app.engine.runner import CodeStrategy, StrategyRunError, compile_on_rebalance


class SleeveSpec:
    """Exactly one of `symbols`/`universe_index` should be set — a fixed symbol list, or a
    dynamic point-in-time index universe (see BacktestEngine.run)."""

    def __init__(
        self,
        name: str,
        code: str,
        symbols: list[str] | None = None,
        universe_index: str | None = None,
        lookback_days: int = 0,
        enforce_membership_eligibility: bool = False,
    ) -> None:
        self.name = name
        self.code = code
        self.symbols = symbols
        self.universe_index = universe_index
        self.lookback_days = lookback_days
        self.enforce_membership_eligibility = enforce_membership_eligibility


def compute_sleeve_returns(
    sleeves: list[SleeveSpec],
    benchmark_symbol: str,
    start: date,
    end: date,
    feed: DataFeed,
    rebalance_frequency: str = "daily",
) -> tuple[dict[str, BacktestResult], pd.Series]:
    """Returns ({sleeve_name: BacktestResult}, benchmark_daily_returns), all aligned to the
    same date index. Each sleeve is run gross of costs — the caller applies the cost model
    once at the blended portfolio level (a fund has one MER and one financing line, not one
    per sleeve). Raises StrategyRunError (with the offending sleeve's name prefixed) on a bad
    strategy or missing data."""

    engine = BacktestEngine(feed)
    sleeve_results: dict[str, BacktestResult] = {}
    benchmark_returns: pd.Series | None = None
    # Shared across every sleeve in this call -- sleeves on the same universe/benchmark/window
    # (common: several signals over the same index) reuse one bulk price fetch and membership
    # matrix instead of each sleeve independently refetching and rebuilding them.
    data_cache: dict = {}

    for sleeve in sleeves:
        try:
            on_rebalance, code_warmup_days, code_rebalance_frequency = compile_on_rebalance(sleeve.code)
            strategy = CodeStrategy(on_rebalance)
            result = engine.run(
                strategy,
                universe=sleeve.symbols,
                benchmark_symbol=benchmark_symbol,
                start=start,
                end=end,
                universe_index=sleeve.universe_index,
                # Each sleeve's own `REBALANCE_FREQUENCY` declaration (if any) wins over the
                # caller's default -- lets sleeves with different natural cadences (e.g. a
                # monthly 12-1 momentum sleeve blended with a daily reversal sleeve) each run at
                # their own pace within one blend, see `compile_on_rebalance`.
                rebalance_frequency=code_rebalance_frequency or rebalance_frequency,
                lookback_days=max(sleeve.lookback_days, code_warmup_days),
                data_cache=data_cache,
                enforce_membership_eligibility=sleeve.enforce_membership_eligibility,
            )
        except StrategyRunError as exc:
            raise StrategyRunError(f"[{sleeve.name}] {exc}") from exc
        except Exception as exc:
            raise StrategyRunError(f"[{sleeve.name}] {exc}") from exc

        sleeve_results[sleeve.name] = result
        if benchmark_returns is None:
            benchmark_returns = result.benchmark_returns

    assert benchmark_returns is not None
    return sleeve_results, benchmark_returns


def sleeve_returns_frame(sleeve_results: dict[str, BacktestResult]) -> pd.DataFrame:
    """Gross daily returns per sleeve, aligned into one DataFrame (missing days -> 0)."""
    return pd.DataFrame({name: r.portfolio_returns for name, r in sleeve_results.items()}).fillna(0)


def blend_sleeves(
    sleeve_results: dict[str, BacktestResult], weights: pd.Series
) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series, pd.Series]:
    """Combines each sleeve's gross returns, turnover, leverage, and long/short exposure into
    one blended series, weighted by capital allocation. Turnover/leverage use `abs(weight)` —
    a short allocation to a sleeve still consumes capital and trades, so it still contributes
    to the fund's overall turnover and gross exposure.

    Long/short exposure needs the *sign* of the sleeve weight, not just its magnitude: a
    negative weight (shorting an entire sleeve) flips that sleeve's own longs into fund-level
    shorts and vice versa -- e.g. weight -0.2 on a sleeve that's 100% long AAPL contributes a
    0.2x *short* AAPL position to the fund, not a long one. Returns
    `(returns, turnover, leverage, long_exposure, short_exposure)`; the last two are what
    `apply_cost_model` needs for short-sale collateral financing (see its docstring).

    The blended series are what the cost model (MER, financing, short borrow, trading costs)
    is applied to — once, at the fund level, not per sleeve."""

    returns_frame = sleeve_returns_frame(sleeve_results)
    turnover_frame = pd.DataFrame({name: r.turnover for name, r in sleeve_results.items()}).fillna(0)
    leverage_frame = pd.DataFrame({name: r.leverage_ratio for name, r in sleeve_results.items()}).fillna(0)
    long_frame = pd.DataFrame({name: r.long_exposure for name, r in sleeve_results.items()}).fillna(0)
    short_frame = pd.DataFrame({name: r.short_exposure for name, r in sleeve_results.items()}).fillna(0)

    w = weights.reindex(returns_frame.columns).fillna(0)
    blended_returns = (returns_frame * w).sum(axis=1)
    blended_turnover = (turnover_frame * w.abs()).sum(axis=1)
    blended_leverage = (leverage_frame * w.abs()).sum(axis=1)

    pos_w = w.clip(lower=0)
    neg_w = (-w).clip(lower=0)
    blended_long = (long_frame * pos_w).sum(axis=1) + (short_frame * neg_w).sum(axis=1)
    blended_short = (short_frame * pos_w).sum(axis=1) + (long_frame * neg_w).sum(axis=1)

    return blended_returns, blended_turnover, blended_leverage, blended_long, blended_short
