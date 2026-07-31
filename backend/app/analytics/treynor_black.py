"""Generalized (multi-sleeve) Treynor-Black active/passive combination.

Classical single-asset Treynor-Black breaks the moment there's more than one active sleeve
(the normal case here): it assumes sleeve residuals are uncorrelated, and it can't tell genuine
stock-picking skill apart from an unhedged style tilt (a "high-alpha" sleeve that's secretly just
an unhedged small-cap momentum bet). This module generalizes it:

1. `factor_adjusted_alpha` regresses each sleeve's daily returns on a factor basket (the
   benchmark as the market factor, plus liquid style proxies) instead of reading
   `mu = returns_frame.mean()` at face value -- alpha is what's left after both market beta and
   known style exposures are stripped out.
2. `residual_covariance` reuses `ex_ante.shrinkage_covariance` on the regression residuals
   (instead of raw returns) -- the correlation structure genuine stock-picking skill still shares
   across sleeves, after the shared factor exposure is already removed.
3. `optimal_active_weights` solves for the tracking-error-budgeted active allocation via the
   same closed-form-then-constrained machinery `optimizer.risk_budgeted_weights` already
   implements (alpha plays the role of `mu`, residual covariance the role of `ex_ante_cov`).
4. `core_allocation` neutralizes the resulting aggregate active market beta against the passive
   core, `w_core = 1 - sum(w_k * beta_k)`.

This replaces `black_litterman.py`: no market-cap equilibrium workaround needed (this terminal's
alpha/beta architecture already maps the passive core onto the benchmark and each sleeve onto an
active bet), and unlike Black-Litterman it produces weights and diagnostics (alpha, beta,
residual risk), not just an alternate expected-return estimate. See docs/FUTURE_IDEAS.md #16.

Scope note: `core_allocation` is reported as a diagnostic number, not invested -- this engine has
no synthetic "core"/benchmark holding slot in the sleeve weights dict."""

from __future__ import annotations

import numpy as np
import pandas as pd

from app.analytics.ex_ante import shrinkage_covariance
from app.analytics.optimizer import risk_budgeted_weights

MARKET_FACTOR_NAME = "market"


def factor_adjusted_alpha(
    sleeve_returns: pd.DataFrame, factor_returns: pd.DataFrame
) -> tuple[pd.Series, pd.DataFrame, pd.DataFrame]:
    """OLS-regresses each sleeve's daily returns on `factor_returns` (expected to include a
    `MARKET_FACTOR_NAME` column plus any style proxies), one sleeve at a time:
    `sleeve_return = alpha + beta . factors + residual`.

    Returns `(alpha, betas, residuals)`: `alpha` is a daily (not annualized) per-sleeve Series;
    `betas` is a sleeve x factor DataFrame; `residuals` is a date x sleeve DataFrame of the
    regression's leftover returns, aligned to `sleeve_returns`'s index.

    Uses `numpy.linalg.lstsq` (not a plain normal-equations solve) so a collinear or
    zero-variance factor column -- possible with a short/thin history -- degrades to a
    minimum-norm solution instead of raising on a singular matrix."""
    sleeves = list(sleeve_returns.columns)
    factors = list(factor_returns.columns)
    aligned = sleeve_returns.join(factor_returns, how="inner", rsuffix="__factor")
    factor_matrix = aligned[factors].to_numpy(dtype=float)
    design = np.column_stack([np.ones(len(aligned)), factor_matrix])

    alpha = pd.Series(0.0, index=sleeves)
    betas = pd.DataFrame(0.0, index=sleeves, columns=factors)
    residuals = pd.DataFrame(0.0, index=aligned.index, columns=sleeves)

    for name in sleeves:
        y = aligned[name].to_numpy(dtype=float)
        coeffs, *_ = np.linalg.lstsq(design, y, rcond=None)
        fitted = design @ coeffs
        alpha[name] = float(coeffs[0])
        betas.loc[name] = coeffs[1:]
        residuals[name] = y - fitted

    return alpha, betas, residuals


def residual_covariance(residuals: pd.DataFrame) -> pd.DataFrame:
    """Ledoit-Wolf shrinkage covariance of factor-regression residuals -- the risk model the
    active-weight solve should size against, since the shared factor exposure is already
    stripped out and residual correlation is what's left of genuine cross-sleeve skill overlap."""
    return shrinkage_covariance(residuals)


def optimal_active_weights(
    alpha: pd.Series,
    residual_cov: pd.DataFrame,
    bounds: dict[str, tuple[float, float]],
    max_gross_leverage: float,
    target_tracking_error: float,
) -> pd.Series:
    """Active-sleeve weights maximizing alpha subject to a residual (active) tracking-error
    budget, per-sleeve bounds, and the gross leverage cap -- the unconstrained optimum of this
    objective is the classical Treynor-Black `w_A = Sigma_eps^-1 . alpha`, and
    `risk_budgeted_weights` already implements exactly this "maximize expected return subject to
    a forecasted-tracking-error cap" solve, so it's reused directly with `alpha` as the return
    estimate and `residual_cov` as the risk model."""
    return risk_budgeted_weights(alpha, residual_cov, bounds, max_gross_leverage, target_tracking_error)


def core_allocation(active_weights: pd.Series, market_betas: pd.Series) -> float:
    """`w_core = 1 - sum(w_k * beta_k)`: the passive-core weight that neutralizes the active
    sleeves' aggregate market-beta exposure, so the fund's overall market exposure stays ~1.0
    regardless of how much beta the active sleeves happen to carry."""
    names = list(active_weights.index)
    w = active_weights.reindex(names).to_numpy()
    beta = market_betas.reindex(names).fillna(0.0).to_numpy()
    return float(1.0 - np.sum(w * beta))
