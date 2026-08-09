"""Per-strategy-parameter Walk-Forward: rolls a training window forward across one strategy's
own price-driven backtest, searching a declared parameter grid on each window for the best
in-sample Sharpe, locking that choice, and scoring it on the following (unseen) test window --
the same no-lookahead discipline `analytics/walk_forward.py` already applies to *sleeve
allocation weights*, extended here to a strategy's own tunable constants (lookback length,
fast/slow windows, etc.) instead of assuming a single hand-picked value is right for the whole
backtest. See ENGINE_ISSUES.md §7 for the original design sketch.

A strategy opts in by declaring two module-level names alongside its `on_rebalance`:
  PARAMS = {"FAST": 12, "SLOW": 26}          # the defaults `on_rebalance` reads at call time,
                                              # e.g. `PARAMS["FAST"]` rather than a hardcoded
                                              # local constant -- see `compile_on_rebalance`.
  PARAM_GRID = {"FAST": [8, 12, 16], "SLOW": [21, 26, 30]}   # candidate values to search.

Efficiency note (why this is cheaper than the original sketch): a strategy's decision on day N
only depends on data up to N, regardless of how a walk-forward loop later carves up the date
range into train/test windows. So a fixed parameter combination's daily returns over the *whole*
[start, end] span can be computed with a single `BacktestEngine.run` call and then sliced into
as many rolling windows as needed, rather than re-running the backtest once per
(window, combination) pair. Total cost here is `len(combinations)` backtest runs, not
`len(combinations) * window_count`.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from app.analytics.ex_post import compute_metrics
from app.data.feed import DataFeed
from app.engine.backtest import BacktestEngine
from app.engine.runner import CodeStrategy, StrategyRunError, compile_on_rebalance


@dataclass
class ParamWalkForwardSegment:
    train_start: date
    train_end: date
    test_start: date
    test_end: date
    params: dict[str, object]
    in_sample_sharpe: float | None
    out_of_sample_sharpe: float | None
    out_of_sample_active_return_annualized: float | None


@dataclass
class ParamWalkForwardResult:
    out_of_sample_returns: pd.Series = field(default_factory=pd.Series)
    benchmark_returns: pd.Series = field(default_factory=pd.Series)
    segments: list[ParamWalkForwardSegment] = field(default_factory=list)
    param_grid: dict[str, list] = field(default_factory=dict)


def _param_combinations(param_grid: dict[str, list]) -> list[dict[str, object]]:
    keys = list(param_grid)
    value_lists = [param_grid[k] for k in keys]
    return [dict(zip(keys, combo)) for combo in itertools.product(*value_lists)]


def param_grid_walk_forward(
    code: str,
    feed: DataFeed,
    benchmark_symbol: str,
    start: date,
    end: date,
    train_window_days: int,
    test_window_days: int,
    *,
    symbols: list[str] | None = None,
    universe_index: str | None = None,
    lookback_days: int = 0,
    enforce_membership_eligibility: bool = False,
    rebalance_frequency: str = "daily",
    risk_free: float = 0.0,
    progress_cb: Callable[[int, int], None] | None = None,
) -> ParamWalkForwardResult:
    """Rolls a `train_window_days`-long training window across the strategy's own backtest
    history in non-overlapping `test_window_days` steps -- same windowing convention as
    `analytics/walk_forward.py::walk_forward_optimize` (row counts over the resulting daily
    series, not calendar days). On each step: pick the parameter combination with the best
    in-sample Sharpe on the training window, then apply that *fixed* combination's own
    precomputed daily returns to the following (unseen) test window.

    Raises `StrategyRunError` if the code declares no `PARAM_GRID` (nothing to search) or on a
    bad strategy/missing data, same as the single-shot engine entry points. `progress_cb`, when
    supplied, is called once per parameter combination as its full-span backtest completes."""
    if bool(symbols) == bool(universe_index):
        raise ValueError("Provide exactly one of `symbols` or `universe_index`.")

    _on_rebalance, code_warmup_days, code_rebalance_frequency, param_grid, _code_margin_mode = (
        compile_on_rebalance(code)
    )
    if not param_grid:
        raise StrategyRunError(
            "Strategy code has no PARAM_GRID declared -- nothing to optimize. Declare a "
            'module-level `PARAM_GRID = {"NAME": [v1, v2, ...]}` alongside a '
            '`PARAMS = {"NAME": default}` dict the strategy reads from at call time (e.g. '
            '`PARAMS["FAST"]` rather than a hardcoded local constant).'
        )
    combos = _param_combinations(param_grid)
    effective_lookback = max(lookback_days, code_warmup_days)
    effective_rebalance_frequency = code_rebalance_frequency or rebalance_frequency

    engine = BacktestEngine(feed)
    data_cache: dict = {}
    combo_returns: list[pd.Series] = []
    benchmark_returns: pd.Series | None = None
    total = len(combos)
    for i, combo in enumerate(combos):
        try:
            on_rebalance, _wd, _rf, _pg, _mm = compile_on_rebalance(code, param_overrides=combo)
            strategy = CodeStrategy(on_rebalance)
            result = engine.run(
                strategy,
                universe=symbols,
                benchmark_symbol=benchmark_symbol,
                start=start,
                end=end,
                universe_index=universe_index,
                rebalance_frequency=effective_rebalance_frequency,
                lookback_days=effective_lookback,
                data_cache=data_cache,
                enforce_membership_eligibility=enforce_membership_eligibility,
            )
        except StrategyRunError as exc:
            raise StrategyRunError(f"[params={combo}] {exc}") from exc
        except Exception as exc:
            raise StrategyRunError(f"[params={combo}] {exc}") from exc
        combo_returns.append(result.portfolio_returns)
        if benchmark_returns is None:
            benchmark_returns = result.benchmark_returns
        if progress_cb is not None:
            progress_cb(i + 1, total)

    assert benchmark_returns is not None
    dates = combo_returns[0].index
    combo_returns = [r.reindex(dates).fillna(0.0) for r in combo_returns]
    benchmark_returns = benchmark_returns.reindex(dates).fillna(0.0)

    n = len(dates)
    segments: list[ParamWalkForwardSegment] = []
    oos_returns: dict[pd.Timestamp, float] = {}

    start_idx = 0
    while start_idx + train_window_days < n:
        train_start_idx, train_end_idx = start_idx, start_idx + train_window_days
        test_start_idx = train_end_idx
        test_end_idx = min(test_start_idx + test_window_days, n)
        if test_end_idx <= test_start_idx:
            break

        train_bench = benchmark_returns.iloc[train_start_idx:train_end_idx]
        best_combo_i = 0
        best_sharpe: float | None = None
        for i, r in enumerate(combo_returns):
            train_r = r.iloc[train_start_idx:train_end_idx]
            sharpe = compute_metrics(train_r, train_bench, risk_free).get("sharpe")
            if sharpe is not None and (best_sharpe is None or sharpe > best_sharpe):
                best_sharpe = sharpe
                best_combo_i = i

        chosen_returns = combo_returns[best_combo_i]
        test_returns = chosen_returns.iloc[test_start_idx:test_end_idx]
        test_bench = benchmark_returns.iloc[test_start_idx:test_end_idx]
        for d, r in test_returns.items():
            oos_returns[d] = float(r)

        test_metrics = compute_metrics(test_returns, test_bench, risk_free)
        segments.append(
            ParamWalkForwardSegment(
                train_start=dates[train_start_idx].date(),
                train_end=dates[train_end_idx - 1].date(),
                test_start=dates[test_start_idx].date(),
                test_end=dates[test_end_idx - 1].date(),
                params=combos[best_combo_i],
                in_sample_sharpe=best_sharpe,
                out_of_sample_sharpe=test_metrics.get("sharpe"),
                out_of_sample_active_return_annualized=test_metrics.get("active_return_annualized"),
            )
        )
        start_idx += test_window_days

    out_of_sample_returns = pd.Series(oos_returns, dtype=float).sort_index()
    return ParamWalkForwardResult(
        out_of_sample_returns=out_of_sample_returns,
        benchmark_returns=benchmark_returns,
        segments=segments,
        param_grid=param_grid,
    )
