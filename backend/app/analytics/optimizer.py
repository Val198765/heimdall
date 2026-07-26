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
) -> pd.Series:
    names = list(mu.index)
    mu_arr = mu.reindex(names).to_numpy()
    cov_arr = cov.reindex(index=names, columns=names).to_numpy()
    bounds_list = [bounds.get(name, (0.0, 1.0)) for name in names]

    def objective(w: np.ndarray) -> float:
        variance = w @ cov_arr @ w
        expected_return = mu_arr @ w
        return risk_aversion * variance - expected_return

    x0 = np.array([(lo + hi) / 2 for lo, hi in bounds_list])
    gross = np.abs(x0).sum()
    if gross > max_gross_leverage and gross > 0:
        x0 = x0 * (max_gross_leverage / gross)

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


def portfolio_stats(weights: pd.Series, mu: pd.Series, cov: pd.DataFrame) -> tuple[float, float]:
    names = list(weights.index)
    w = weights.reindex(names).to_numpy()
    mu_arr = mu.reindex(names).to_numpy()
    cov_arr = cov.reindex(index=names, columns=names).to_numpy()
    expected_return = float(mu_arr @ w)
    volatility = float(np.sqrt(max(w @ cov_arr @ w, 0.0)))
    return expected_return, volatility


def risk_budgeted_weights(
    mu: pd.Series,
    ex_ante_cov: pd.DataFrame,
    bounds: dict[str, tuple[float, float]],
    max_gross_leverage: float,
    target_tracking_error: float,
) -> pd.Series:
    """Institutional risk-budgeting mode: maximize expected return subject to forecasted
    (ex ante) tracking error <= `target_tracking_error` (annualized), per-sleeve weight bounds,
    and a gross leverage cap -- replacing the abstract `risk_aversion` scalar with an actual
    risk *budget* a PM would set (e.g. "150bps of ex-ante active risk"), sized against the
    Ledoit-Wolf shrinkage covariance in `analytics/ex_ante.py` rather than the raw sample
    covariance `mean_variance_weights` uses.

    Falls back to the tightest feasible point (scaled toward zero) if even a fully-conservative
    allocation can't hit the tracking-error budget -- SLSQP with a good starting point almost
    always succeeds here since the constraint set is convex-ish and the feasible region always
    contains zero."""
    names = list(mu.index)
    mu_arr = mu.reindex(names).to_numpy()
    cov_arr = ex_ante_cov.reindex(index=names, columns=names).to_numpy()
    bounds_list = [bounds.get(name, (0.0, 1.0)) for name in names]

    def neg_expected_return(w: np.ndarray) -> float:
        return -float(mu_arr @ w)

    def tracking_error_slack(w: np.ndarray) -> float:
        variance = float(w @ cov_arr @ w)
        te = (max(variance, 0.0) ** 0.5) * (252**0.5)
        return target_tracking_error - te

    def leverage_slack(w: np.ndarray) -> float:
        return max_gross_leverage - float(np.sum(np.abs(w)))

    x0 = np.array([(lo + hi) / 2 for lo, hi in bounds_list])
    # Shrink the starting point until it's feasible on both constraints -- SLSQP needs a
    # starting point inside (or near) the feasible region to converge reliably.
    for _ in range(50):
        if tracking_error_slack(x0) >= 0 and leverage_slack(x0) >= 0:
            break
        x0 = x0 * 0.9

    constraints = [
        {"type": "ineq", "fun": tracking_error_slack},
        {"type": "ineq", "fun": leverage_slack},
    ]
    result = minimize(
        neg_expected_return,
        x0=x0,
        method="SLSQP",
        bounds=bounds_list,
        constraints=constraints,
        options={"maxiter": 300, "ftol": 1e-10},
    )
    weights = result.x if result.success else x0
    return pd.Series(weights, index=names)


def efficient_frontier(
    mu: pd.Series,
    cov: pd.DataFrame,
    bounds: dict[str, tuple[float, float]],
    max_gross_leverage: float,
    n_points: int = 12,
) -> list[dict]:
    """Sweeps risk_aversion across a wide range and solves at each point, tracing out the
    (volatility, expected_return) frontier this bound/leverage-constrained problem can reach."""

    points = []
    for risk_aversion in np.geomspace(0.1, 50, n_points):
        weights = mean_variance_weights(mu, cov, bounds, max_gross_leverage, risk_aversion)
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
