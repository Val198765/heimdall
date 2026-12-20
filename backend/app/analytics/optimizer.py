"""Mean-variance allocation across strategy sleeves, subject to per-sleeve weight bounds
and a gross leverage cap.

Objective: maximize `mu . w - risk_aversion * (w' Sigma w)` — a standard risk-aversion
trade-off. Higher `risk_aversion` pulls weights toward the min-variance corner (conservative);
lower values chase expected return more aggressively. This is intentionally simple (no
transaction costs, no factor model) — a starting point for "what allocation would have
worked, given these bounds," not a production risk model.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize


def mean_variance_weights(
    mu: pd.Series,
    cov: pd.DataFrame,
    bounds: dict[str, tuple[float, float]],
    max_gross_leverage: float,
    risk_aversion: float,
    full_investment: bool = False,
) -> pd.Series:
    """Solve `maximize mu.w - risk_aversion * w'Sigma w` subject to per-sleeve bounds and a
    gross leverage constraint.

    `full_investment=False` (default, used for the "solve me one allocation" endpoints) treats
    `max_gross_leverage` as a cap (`sum(abs(w)) <= max_gross_leverage`) -- deliberately loose,
    since a sleeve mix need not sum to 1 here (supports cash/leverage). That same looseness makes
    the objective scale-invariant in `w` (`return(t*w) = t*return(w)`, `vol(t*w) = t*vol(w)`), so
    sweeping `risk_aversion` alone just traces a ray from the origin at different distances, not a
    curve -- see ENGINE_ISSUES.md §6. `full_investment=True` (used only by `efficient_frontier`)
    instead pins `sum(w) == max_gross_leverage` as an equality, breaking that scale-invariance so
    the sweep traces an actual Markowitz-style curve, at the cost of no longer matching the exact
    constraint set `/risk/optimize` solves for on a single allocation.
    """
    names = list(mu.index)
    mu_arr = mu.reindex(names).to_numpy()
    cov_arr = cov.reindex(index=names, columns=names).to_numpy()
    bounds_list = [bounds.get(name, (0.0, 1.0)) for name in names]

    def objective(w: np.ndarray) -> float:
        variance = w @ cov_arr @ w
        expected_return = mu_arr @ w
        return risk_aversion * variance - expected_return

    x0 = np.array([(lo + hi) / 2 for lo, hi in bounds_list])
    if full_investment:
        total = x0.sum()
        if abs(total) > 1e-12:
            x0 = x0 * (max_gross_leverage / total)
        else:
            x0 = np.full(len(names), max_gross_leverage / len(names)) if names else x0
    else:
        gross = np.abs(x0).sum()
        if gross > max_gross_leverage and gross > 0:
            x0 = x0 * (max_gross_leverage / gross)

    if full_investment:
        constraints = [
            {"type": "eq", "fun": lambda w: np.sum(w) - max_gross_leverage},
        ]
    else:
        constraints = [
            {"type": "ineq", "fun": lambda w: max_gross_leverage - np.sum(np.abs(w))},
        ]

    result = minimize(
        objective,
        x0=x0,
        method="SLSQP",
        bounds=bounds_list,
        constraints=constraints,
        options={"maxiter": 200, "ftol": 1e-10},
    )

    weights = result.x if result.success else x0
    return pd.Series(weights, index=names)


def min_variance_weights(
    cov: pd.DataFrame,
    bounds: dict[str, tuple[float, float]],
    max_gross_leverage: float = 1.0,
) -> pd.Series:
    """Markowitz minimum-variance portfolio: minimize `w' Sigma w` alone, with no expected-return
    term at all, subject to per-sleeve weight bounds and *full investment* -- `sum(w) ==
    max_gross_leverage` (an equality, not just a cap). Minimizing variance with no such
    constraint is degenerate: all-cash (every weight at 0) has zero variance and is always
    "optimal" otherwise, which is why `mean_variance_weights` gets away with a bare leverage
    *cap* (its return term pulls weights away from zero on its own) but a pure variance
    objective can't. `max_gross_leverage` doubles as the full-investment target here (1.0 ->
    the classic fully-invested minimum-variance portfolio; >1.0 -> the same idea run at a
    leveraged scale) rather than a slack inequality.
    """
    names = list(cov.index)
    cov_arr = cov.reindex(index=names, columns=names).to_numpy()
    bounds_list = [bounds.get(name, (0.0, 1.0)) for name in names]

    def objective(w: np.ndarray) -> float:
        return float(w @ cov_arr @ w)

    n = len(names)
    lo = np.array([b[0] for b in bounds_list])
    hi = np.array([b[1] for b in bounds_list])
    x0 = np.clip(np.full(n, max_gross_leverage / n if n else 0.0), lo, hi)

    constraints = [
        {"type": "eq", "fun": lambda w: np.sum(w) - max_gross_leverage},
    ]

    result = minimize(
        objective,
        x0=x0,
        method="SLSQP",
        bounds=bounds_list,
        constraints=constraints,
        options={"maxiter": 200, "ftol": 1e-10},
    )

    weights = result.x if result.success else x0
    return pd.Series(weights, index=names)


def portfolio_stats(weights: pd.Series, mu: pd.Series, cov: pd.DataFrame) -> tuple[float, float]:
    names = list(weights.index)
    w = weights.reindex(names).to_numpy()
    mu_arr = mu.reindex(names).to_numpy()
    cov_arr = cov.reindex(index=names, columns=names).to_numpy()
    expected_return = float(mu_arr @ w)
    volatility = float(np.sqrt(max(w @ cov_arr @ w, 0.0)))
    return expected_return, volatility


def active_tracking_error_annualized(
    weights: pd.Series,
    ex_ante_cov: pd.DataFrame,
    *,
    benchmark_name: str | None = None,
    periods_per_year: int = 252,
) -> float:
    """Annualized forecasted tracking error from a *daily* covariance matrix.

    When `benchmark_name` is provided, `ex_ante_cov` must include that column/row and the
    active return is `sum(w_i * R_i) - R_benchmark` (cash/residual capital earns zero), i.e. the
    active weights are `[w_sleeves..., -1]` against the joint covariance. When `benchmark_name`
    is None this reduces to total portfolio volatility relative to zero/cash.
    """
    names = list(weights.index)
    w = weights.reindex(names).fillna(0.0).to_numpy(dtype=float)
    if benchmark_name is not None:
        if benchmark_name not in ex_ante_cov.index or benchmark_name not in ex_ante_cov.columns:
            raise ValueError(f"benchmark {benchmark_name!r} is missing from the covariance matrix")
        joint_names = [*names, benchmark_name]
        cov_arr = ex_ante_cov.reindex(index=joint_names, columns=joint_names).to_numpy(dtype=float)
        active = np.concatenate([w, np.array([-1.0])])
        variance = float(active @ cov_arr @ active)
    else:
        cov_arr = ex_ante_cov.reindex(index=names, columns=names).to_numpy(dtype=float)
        variance = float(w @ cov_arr @ w)
    return float(np.sqrt(max(variance, 0.0)) * np.sqrt(periods_per_year))


def risk_budgeted_weights(
    mu: pd.Series,
    ex_ante_cov: pd.DataFrame,
    bounds: dict[str, tuple[float, float]],
    max_gross_leverage: float,
    target_tracking_error: float,
    *,
    benchmark_name: str | None = None,
) -> pd.Series:
    """Institutional risk-budgeting mode: maximize expected return subject to forecasted
    (ex ante) tracking error <= `target_tracking_error` (annualized), per-sleeve weight bounds,
    and a gross leverage cap -- replacing the abstract `risk_aversion` scalar with an actual
    risk *budget* a PM would set (e.g. "150bps of ex-ante active risk"), sized against the
    Ledoit-Wolf shrinkage covariance in `analytics/ex_ante.py` rather than the raw sample
    covariance `mean_variance_weights` uses.

    `ex_ante_cov` is a **daily** covariance matrix (the function annualizes internally; passing
    an annualized matrix would overstate risk by sqrt(252)). When `benchmark_name` is supplied,
    the constraint is true benchmark-relative tracking error of `sum(w_i * R_i) - R_benchmark`
    rather than total portfolio volatility; the covariance matrix must include the benchmark
    column/row. The solver first finds the minimum-tracking-error feasible allocation, then
    maximizes expected return inside the tracking-error budget starting from that feasible
    point, falling back to the minimum-risk allocation if the budget cannot be met.
    """
    names = list(mu.index)
    mu_arr = mu.reindex(names).to_numpy(dtype=float)
    bounds_list = {name: bounds.get(name, (0.0, 1.0)) for name in names}
    if benchmark_name is not None:
        if benchmark_name not in ex_ante_cov.index or benchmark_name not in ex_ante_cov.columns:
            raise ValueError(f"benchmark {benchmark_name!r} is missing from the covariance matrix")
        joint_names = [*names, benchmark_name]
        cov_arr = ex_ante_cov.reindex(index=joint_names, columns=joint_names).to_numpy(dtype=float)

        def active_variance(w: np.ndarray) -> float:
            active = np.concatenate([w, np.array([-1.0])])
            return float(active @ cov_arr @ active)

    else:
        cov_arr = ex_ante_cov.reindex(index=names, columns=names).to_numpy(dtype=float)

        def active_variance(w: np.ndarray) -> float:
            return float(w @ cov_arr @ w)

    def neg_expected_return(w: np.ndarray) -> float:
        return -float(mu_arr @ w)

    def tracking_error(w: np.ndarray) -> float:
        return (max(active_variance(w), 0.0) ** 0.5) * (252**0.5)

    def tracking_error_slack(w: np.ndarray) -> float:
        return target_tracking_error - tracking_error(w)

    def leverage_slack(w: np.ndarray) -> float:
        return max_gross_leverage - float(np.sum(np.abs(w)))

    lo = np.array([float(bounds_list[name][0]) for name in names], dtype=float)
    hi = np.array([float(bounds_list[name][1]) for name in names], dtype=float)
    x0 = np.clip(np.array([(lo_i + hi_i) / 2.0 for lo_i, hi_i in zip(lo, hi)]), lo, hi)
    # Keep the starting point inside the gross leverage cap.
    for _ in range(60):
        if leverage_slack(x0) >= -1e-9:
            break
        x0 = x0 * 0.9
    x0 = np.clip(x0, lo, hi)

    # Stage 1: find the minimum-tracking-error feasible allocation. Starting the return-
    # maximizing solve from a feasible point avoids SLSQP returning an infeasible near-zero
    # guess (which previously made a 10% target look like an all-cash portfolio).
    min_result = minimize(
        active_variance,
        x0=x0,
        method="SLSQP",
        bounds=[(lo_i, hi_i) for lo_i, hi_i in zip(lo, hi)],
        constraints=[{"type": "ineq", "fun": leverage_slack}],
        options={"maxiter": 200, "ftol": 1e-10},
    )
    w_min = min_result.x if min_result.success else x0
    w_min = np.clip(w_min, lo, hi)
    if tracking_error(w_min) > target_tracking_error + 1e-6:
        # Budget infeasible given bounds/leverage: return the closest achievable allocation.
        return pd.Series(w_min, index=names)

    # Stage 2: maximize expected return inside the tracking-error budget.
    result = minimize(
        neg_expected_return,
        x0=w_min,
        method="SLSQP",
        bounds=[(lo_i, hi_i) for lo_i, hi_i in zip(lo, hi)],
        constraints=[
            {"type": "ineq", "fun": tracking_error_slack},
            {"type": "ineq", "fun": leverage_slack},
        ],
        options={"maxiter": 300, "ftol": 1e-10},
    )
    if result.success and tracking_error_slack(result.x) >= -1e-4 and leverage_slack(result.x) >= -1e-4:
        weights = np.clip(result.x, lo, hi)
    else:
        weights = w_min
    return pd.Series(weights, index=names)


def resampled_frontier(
    returns_frame: pd.DataFrame,
    bounds: dict[str, tuple[float, float]],
    max_gross_leverage: float,
    risk_aversion: float,
    n_resamples: int = 500,
    seed: int | None = None,
) -> tuple[pd.Series, pd.Series]:
    """Michaud & Michaud resampling: bootstrap-resample `returns_frame`'s rows (with
    replacement) `n_resamples` times, re-solve `mean_variance_weights` on each resample's own
    mu/Sigma at a fixed `risk_aversion`, and average the resulting weights -- a robustness check
    against the current single-point-estimate frontier, which is well known to be highly
    sensitive to estimation error in `mu` and `Sigma` (small input changes can swing optimal
    weights wildly). Returns `(mean_weights, weight_std)` -- the average allocation across
    resamples and the per-sleeve standard deviation, the latter being a direct measure of how
    much any one sleeve's weight is estimation noise vs. a stable conclusion.

    Deliberately synchronous/offline -- each resample re-solves a small SLSQP problem (one per
    sleeve set, not per asset), so `n_resamples=500` is a few hundred solves, not a heavy
    background job, for the sleeve counts this terminal actually runs with."""
    rng = np.random.default_rng(seed)
    names = list(returns_frame.columns)
    values = returns_frame.to_numpy()
    n_obs = values.shape[0]
    if n_obs == 0:
        zero = pd.Series(0.0, index=names)
        return zero, zero.copy()

    draws = np.empty((n_resamples, len(names)))
    for i in range(n_resamples):
        idx = rng.integers(0, n_obs, size=n_obs)
        sample = pd.DataFrame(values[idx], columns=names)
        mu = sample.mean()
        cov = sample.cov()
        weights = mean_variance_weights(mu, cov, bounds, max_gross_leverage, risk_aversion)
        draws[i] = weights.reindex(names).to_numpy()

    mean_weights = pd.Series(draws.mean(axis=0), index=names)
    weight_std = pd.Series(draws.std(axis=0), index=names)
    return mean_weights, weight_std


def efficient_frontier(
    mu: pd.Series,
    cov: pd.DataFrame,
    bounds: dict[str, tuple[float, float]],
    max_gross_leverage: float,
    n_points: int = 12,
) -> list[dict]:
    """Sweeps risk_aversion across a wide range and solves at each point under a full-investment
    equality constraint (`sum(w) == max_gross_leverage`), tracing out a true Markowitz-style
    (volatility, expected_return) curve.

    This intentionally solves a *different* constraint set than a single `/risk/optimize` call
    (which allows `sum(abs(w)) <= max_gross_leverage` as a cap, not an equality, so cash/leverage
    flexibility is preserved for an actual allocation decision). Under the looser inequality, the
    objective is scale-invariant in `w` and sweeping `risk_aversion` alone traces a straight ray
    from the origin, not a curve -- see ENGINE_ISSUES.md §6 for the full diagnosis. Pinning full
    investment here is fix direction #1 from that writeup: the frontier is a distinct "what's the
    best risk/return trade-off at each investment level" chart, not a literal preview of what
    `/risk/optimize` would pick for a given `risk_aversion`."""

    points = []
    for risk_aversion in np.geomspace(0.1, 50, n_points):
        weights = mean_variance_weights(
            mu, cov, bounds, max_gross_leverage, risk_aversion, full_investment=True
        )
        expected_return, volatility = portfolio_stats(weights, mu, cov)
        points.append(
            {
                "risk_aversion": float(risk_aversion),
                "expected_return_annualized": expected_return * 252,
                "volatility_annualized": volatility * (252**0.5),
                "weights": weights.to_dict(),
            }
        )
    return points
