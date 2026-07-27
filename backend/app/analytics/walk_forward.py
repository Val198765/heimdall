"""Walk-forward analysis: roll a training window forward across sleeve return history,
re-solving portfolio weights on each window (via the same dispatch `/risk/optimize` uses — see
`engine/weighting.py::solve_sleeve_weights`) and holding those weights *fixed* while scoring the
next window out-of-sample, then advancing. Concatenating every out-of-sample segment gives one
continuous return series with no look-ahead at any point in it: a segment's weights are always
fit on data strictly before that segment. Per-segment metrics let you see whether the weighting
logic is trending better or worse as it re-fits over time, rather than only a single blended
number over the whole run — and the final segment is, by construction, the most recent genuine
out-of-sample test of the current weighting logic."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from app.analytics.ex_ante import shrinkage_covariance
from app.analytics.ex_post import compute_metrics
from app.engine.weighting import solve_sleeve_weights


@dataclass
class WalkForwardSegment:
    train_start: date
    train_end: date
    test_start: date
    test_end: date
    weights: dict[str, float]
    sharpe: float | None
    active_return_annualized: float | None


@dataclass
class WalkForwardResult:
    out_of_sample_returns: pd.Series = field(default_factory=pd.Series)
    segments: list[WalkForwardSegment] = field(default_factory=list)


def walk_forward_optimize(
    returns_frame: pd.DataFrame,
    benchmark_returns: pd.Series,
    mode: str,
    bounds: dict[str, tuple[float, float]],
    max_gross_leverage: float,
    train_window_days: int,
    test_window_days: int,
    *,
    risk_aversion: float = 3.0,
    target_tracking_error: float = 0.10,
    target_volatility: float = 0.10,
    weighting_code: str | None = None,
    risk_free: float = 0.0,
) -> WalkForwardResult:
    """Rolls a `train_window_days`-long training window across `returns_frame` in
    non-overlapping `test_window_days` steps. On each step: fit weights on the training window
    only, then apply those fixed weights to the following (unseen) test window to produce that
    segment's out-of-sample returns. Stops once there's no full test window left.

    Raises `ValueError`/`StrategyRunError` (propagated from `solve_sleeve_weights`) for a bad
    `mode` or a failing custom `weighting_code`, same as the single-shot optimizer."""
    dates = returns_frame.index
    n = len(dates)

    segments: list[WalkForwardSegment] = []
    oos_returns: dict[pd.Timestamp, float] = {}

    start_idx = 0
    while start_idx + train_window_days < n:
        train = returns_frame.iloc[start_idx : start_idx + train_window_days]
        test_start_idx = start_idx + train_window_days
        test_end_idx = min(test_start_idx + test_window_days, n)
        test = returns_frame.iloc[test_start_idx:test_end_idx]
        if test.empty:
            break

        mu = train.mean()
        sample_cov = train.cov()
        ex_ante_cov = shrinkage_covariance(train) if len(train) >= 2 else sample_cov

        weights = solve_sleeve_weights(
            mode, mu, sample_cov, ex_ante_cov, train, bounds, max_gross_leverage,
            risk_aversion=risk_aversion,
            target_tracking_error=target_tracking_error,
            target_volatility=target_volatility,
            weighting_code=weighting_code,
        )
        weights = weights.reindex(returns_frame.columns).fillna(0.0)

        segment_returns = (test * weights).sum(axis=1)
        for d, r in segment_returns.items():
            oos_returns[d] = float(r)

        segment_benchmark = benchmark_returns.reindex(segment_returns.index).fillna(0.0)
        metrics = compute_metrics(segment_returns, segment_benchmark, risk_free)
        segments.append(
            WalkForwardSegment(
                train_start=dates[start_idx].date(),
                train_end=dates[start_idx + train_window_days - 1].date(),
                test_start=test.index[0].date(),
                test_end=test.index[-1].date(),
                weights=weights.to_dict(),
                sharpe=metrics.get("sharpe"),
                active_return_annualized=metrics.get("active_return_annualized"),
            )
        )

        start_idx += test_window_days

    out_of_sample_returns = pd.Series(oos_returns, dtype=float).sort_index()
    return WalkForwardResult(out_of_sample_returns=out_of_sample_returns, segments=segments)
