"""Executes user-submitted portfolio-weighting scripts against sleeve-level statistics -- the
same sandboxed-code mechanism `engine/runner.py` uses for `on_rebalance`, one level up: a script
here decides capital allocation *across* sleeves given each sleeve's own return history, instead
of picking a fixed preset (risk aversion / risk budget / min variance) from the API. This is
what lets a "portfolio weights maker" be arbitrarily complex -- call straight into one of the
built-in optimizers, blend several, add a constraint none of them expose, or ignore them
entirely and write a custom objective -- the same escape hatch Strategy Console gives a single
sleeve's signal logic.

Trust model identical to `engine/runner.py` (see its module docstring) -- this is a
trusted-operator research console, not a hard sandbox for untrusted code."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from app.analytics.optimizer import (
    mean_variance_weights,
    min_variance_weights,
    portfolio_stats,
    risk_budgeted_weights,
)
from app.engine.runner import _SAFE_BUILTINS, StrategyRunError


def compile_compute_weights(code: str):
    """Compiles `code` (must define `compute_weights(mu, cov, sleeve_returns, bounds,
    max_gross_leverage) -> dict[str, float]`) with the same trimmed builtins namespace
    `compile_on_rebalance` uses for strategy code, plus numpy/pandas and every built-in
    optimizer helper pre-injected as names -- so a script can call `min_variance_weights(...)`
    or `mean_variance_weights(...)` directly without an `import` statement (imports aren't in
    the trimmed builtins, same restriction `on_rebalance` code operates under).

    `mu` (sleeve name -> daily mean return) and `sleeve_returns` (date x sleeve daily gross
    returns) are both indexed/columned by sleeve name; `cov` is a sleeve x sleeve covariance
    DataFrame; `bounds` is `{sleeve_name: (min_weight, max_weight)}`."""
    namespace: dict[str, Any] = {
        "__builtins__": _SAFE_BUILTINS,
        "pd": pd,
        "np": np,
        "mean_variance_weights": mean_variance_weights,
        "min_variance_weights": min_variance_weights,
        "risk_budgeted_weights": risk_budgeted_weights,
        "portfolio_stats": portfolio_stats,
    }
    try:
        exec(compile(code, "<weighting-script>", "exec"), namespace)
    except SyntaxError as exc:
        raise StrategyRunError(f"Syntax error in weighting script: {exc}") from exc

    compute_weights = namespace.get("compute_weights")
    if compute_weights is None or not callable(compute_weights):
        raise StrategyRunError(
            "Weighting script must define a function `compute_weights(mu, cov, "
            "sleeve_returns, bounds, max_gross_leverage)`."
        )
    return compute_weights


VALID_OPTIMIZE_MODES = {"risk_aversion", "risk_budget", "volatility_target", "min_variance", "custom"}


def solve_sleeve_weights(
    mode: str,
    mu: pd.Series,
    sample_cov: pd.DataFrame,
    ex_ante_cov: pd.DataFrame,
    returns_frame: pd.DataFrame,
    bounds: dict[str, tuple[float, float]],
    max_gross_leverage: float,
    *,
    risk_aversion: float = 3.0,
    target_tracking_error: float = 0.10,
    target_volatility: float = 0.10,
    weighting_code: str | None = None,
) -> pd.Series:
    """One dispatch point for every sleeve-weighting mode `/risk/optimize` and the walk-forward
    endpoint both need -- factored out so a rolling walk-forward re-fit (re-solving on each
    training window) and the single-shot optimizer call the exact same logic, instead of two
    copies drifting apart. Raises `ValueError` for an unrecognized `mode` and `StrategyRunError`
    for a bad/erroring `weighting_code` under `mode="custom"`."""
    if mode not in VALID_OPTIMIZE_MODES:
        raise ValueError(f"Unknown optimize_mode: {mode!r}")
    if mode == "custom":
        if not weighting_code:
            raise StrategyRunError("optimize_mode 'custom' requires `weighting_code`.")
        return run_compute_weights(weighting_code, mu, sample_cov, returns_frame, bounds, max_gross_leverage)
    if mode == "min_variance":
        return min_variance_weights(sample_cov, bounds, max_gross_leverage)
    if mode == "volatility_target":
        return risk_budgeted_weights(mu, sample_cov, bounds, max_gross_leverage, target_volatility)
    if mode == "risk_budget":
        return risk_budgeted_weights(mu, ex_ante_cov, bounds, max_gross_leverage, target_tracking_error)
    return mean_variance_weights(mu, sample_cov, bounds, max_gross_leverage, risk_aversion)


def run_compute_weights(
    code: str,
    mu: pd.Series,
    cov: pd.DataFrame,
    sleeve_returns: pd.DataFrame,
    bounds: dict[str, tuple[float, float]],
    max_gross_leverage: float,
) -> pd.Series:
    """Compiles and calls `compute_weights` once, validating its return shape. Raises
    `StrategyRunError` on a syntax error, a missing/wrong-shaped function, or an exception the
    script itself raises -- same failure contract as `run_strategy_code`."""
    compute_weights = compile_compute_weights(code)
    try:
        weights = compute_weights(mu, cov, sleeve_returns, bounds, max_gross_leverage)
    except Exception as exc:  # noqa: BLE001 - surface script errors to the caller
        raise StrategyRunError(f"Weighting script raised an error: {exc}") from exc
    if not isinstance(weights, dict):
        raise StrategyRunError(
            f"compute_weights must return a dict[str, float], got {type(weights).__name__}"
        )
    names = list(mu.index)
    return pd.Series({name: float(weights.get(name, 0.0)) for name in names})
