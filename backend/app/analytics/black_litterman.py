"""Black-Litterman view-based allocation.

The optimizer elsewhere in this codebase (`analytics/optimizer.py`) infers expected returns
purely from historical sleeve performance (`mu = returns_frame.mean()`) -- a single noisy point
estimate. Black-Litterman lets a PM express *views* ("I think Tech will outperform by 3%, with
this much confidence") and blends them with a market-implied equilibrium return via Bayesian
combination, rather than trusting the sample mean blindly or the PM's view in isolation.

This terminal already separates alpha sleeves from a beta benchmark architecturally, so the
natural mapping is: "market-implied equilibrium" = the reverse-optimized return implied by the
sleeves' own (equal, absent a better prior) weighting, with sleeve-level views as the active
tilts on top of it -- see `app/api/risk.py` for how this plugs into `/risk/optimize`.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def equilibrium_returns(
    covariance: pd.DataFrame, market_weights: pd.Series, risk_aversion: float
) -> pd.Series:
    """Reverse optimization: the expected return implied by `market_weights` being the
    (risk_aversion)-optimal mean-variance portfolio under `covariance` -- `pi = delta * Sigma *
    w_mkt`, the standard Black-Litterman starting point (He & Litterman, 1999)."""
    names = list(covariance.index)
    w = market_weights.reindex(names).fillna(0.0).to_numpy()
    sigma = covariance.to_numpy()
    pi = risk_aversion * sigma @ w
    return pd.Series(pi, index=names)


def blend_views(
    equilibrium: pd.Series,
    views: dict[str, float],
    view_confidence: dict[str, float],
    covariance: pd.DataFrame,
    tau: float = 0.05,
) -> pd.Series:
    """Standard Black-Litterman posterior mean, restricted to absolute per-asset views (each
    view is "asset X's expected return is Q", not a relative spread view) -- `P` is therefore a
    0/1 selection matrix, one row per view.

    `view_confidence[name]` is on (0, 1]: higher means more confident, which the standard
    formula expresses as a *smaller* view-uncertainty variance in `Omega`. A confidence of 1.0
    treats the view as (numerically, near-)certain; omitting a name from `views` leaves its
    return exactly at the equilibrium prior -- no view means no tilt.

    `Black-Litterman: Asset Allocation Combining Investor Views with Market Equilibrium`,
    Black & Litterman, 1992; posterior formula per He & Litterman (1999)."""
    names = list(equilibrium.index)
    if not views:
        return equilibrium.copy()

    pi = equilibrium.reindex(names).to_numpy()
    sigma = covariance.reindex(index=names, columns=names).to_numpy()
    view_names = [n for n in names if n in views]
    if not view_names:
        return equilibrium.copy()

    k = len(view_names)
    n = len(names)
    p = np.zeros((k, n))
    q = np.zeros(k)
    omega_diag = np.zeros(k)
    for i, name in enumerate(view_names):
        j = names.index(name)
        p[i, j] = 1.0
        q[i] = views[name]
        confidence = view_confidence.get(name, 0.5)
        confidence = max(min(confidence, 1.0 - 1e-6), 1e-6)
        prior_var = tau * sigma[j, j]
        # confidence -> 1 shrinks Omega toward 0 (view treated as near-certain); confidence -> 0
        # blows it up (view is effectively ignored, posterior stays at the prior).
        omega_diag[i] = prior_var * (1.0 / confidence - 1.0)

    omega = np.diag(omega_diag)
    tau_sigma = tau * sigma
    tau_sigma_inv = np.linalg.inv(tau_sigma)
    omega_inv = np.linalg.inv(omega)

    posterior_precision = tau_sigma_inv + p.T @ omega_inv @ p
    posterior_rhs = tau_sigma_inv @ pi + p.T @ omega_inv @ q
    posterior_mean = np.linalg.solve(posterior_precision, posterior_rhs)
    return pd.Series(posterior_mean, index=names)
