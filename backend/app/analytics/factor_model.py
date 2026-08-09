"""PCA statistical factor model -- the v2 ex-ante risk model sketched in
docs/FUTURE_IDEAS.md #5, a natural next step from the Ledoit-Wolf shrinkage covariance in
ex_ante.py. Decomposes return variance into a small number of systematic ("factor") components
plus per-asset idiosyncratic variance, instead of treating the full N x N covariance as one
undifferentiated estimate.

Chosen over a fundamental (sector/style) factor model as the starting point because it needs no
external classification data -- it's a mechanical decomposition of whatever returns_frame is
already in hand (sleeve returns, or a symbol-level returns frame), unlike a GICS-sector model
which needs the classification sync in attribution.py. A fundamental factor model remains a
natural v3 (see FUTURE_IDEAS.md #5).

Why PCA and not just more shrinkage: shrinkage improves the *conditioning* of a covariance
estimate but is still an undifferentiated N x N object -- it can't tell you "this portfolio's
risk is 80% driven by one common factor" the way a factor decomposition can. The two are
complementary, not competing: a factor model needs enough (T, N) to fit meaningfully, and
degrades gracefully to a nearly-diagonal (all-idiosyncratic) decomposition when there isn't a
real common factor to find -- shrinkage remains the right choice for small sleeve counts where
PCA has too few assets to say anything interesting.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class PCAFactorModel:
    """Result of fitting a PCA statistical factor model to a returns frame.

    `factor_returns`: T x k, the top-k principal-component scores (uncorrelated by
    construction). `loadings`: N x k, each asset's exposure to each factor (the corresponding
    eigenvectors). `factor_variance`: the k factors' own (diagonal, since PCs are orthogonal)
    variances -- the corresponding eigenvalues. `idiosyncratic_variance`: per-asset residual
    variance not explained by the top-k factors (diag(sample covariance) minus the systematic
    variance the loadings account for, floored at 0). `explained_variance_ratio`: what fraction
    of total variance each of the top-k factors explains, for deciding whether k factors is
    actually capturing something real."""

    factor_returns: pd.DataFrame
    loadings: pd.DataFrame
    factor_variance: pd.Series
    idiosyncratic_variance: pd.Series
    explained_variance_ratio: pd.Series


def fit_pca_factors(returns_frame: pd.DataFrame, n_factors: int) -> PCAFactorModel:
    """Fit a PCA statistical factor model: eigendecompose the sample covariance of
    `returns_frame` (T observations x N assets/sleeves) and keep the top `n_factors` principal
    components as the systematic factors.

    Requires `n_factors < min(T, N)` -- a PCA factor model needs strictly fewer factors than
    both observations and assets to be a genuine dimensionality reduction, not a rediscovery of
    the full sample covariance (which is what `n_factors == N` degenerates to)."""
    t, n = returns_frame.shape
    if n_factors < 1:
        raise ValueError("n_factors must be >= 1.")
    if n_factors >= min(t, n):
        raise ValueError(
            f"n_factors ({n_factors}) must be less than both the number of observations "
            f"({t}) and the number of assets ({n})."
        )

    x = returns_frame.to_numpy(dtype=float)
    means = x.mean(axis=0, keepdims=True)
    x_centered = x - means
    sample_cov = (x_centered.T @ x_centered) / t

    # Symmetric matrix -> eigh (faster and numerically more stable than a general eigen-solve,
    # and guarantees real eigenvalues/orthogonal eigenvectors). eigh returns ascending order.
    eigenvalues, eigenvectors = np.linalg.eigh(sample_cov)
    order = np.argsort(eigenvalues)[::-1]
    eigenvalues = eigenvalues[order]
    eigenvectors = eigenvectors[:, order]

    total_variance = float(np.sum(eigenvalues))
    top_eigenvalues = eigenvalues[:n_factors]
    top_eigenvectors = eigenvectors[:, :n_factors]

    # Factor scores: projecting each day's centered return vector onto each retained
    # eigenvector. Orthogonal by construction, so their sample covariance is (up to the T vs.
    # T-1 convention already baked into sample_cov above) exactly diag(top_eigenvalues).
    factor_scores = x_centered @ top_eigenvectors

    systematic_variance = np.sum((top_eigenvectors**2) * top_eigenvalues[np.newaxis, :], axis=1)
    idio_variance = np.clip(np.diag(sample_cov) - systematic_variance, a_min=0.0, a_max=None)

    assets = list(returns_frame.columns)
    factor_names = [f"PC{i + 1}" for i in range(n_factors)]

    return PCAFactorModel(
        factor_returns=pd.DataFrame(
            factor_scores, index=returns_frame.index, columns=factor_names
        ),
        loadings=pd.DataFrame(top_eigenvectors, index=assets, columns=factor_names),
        factor_variance=pd.Series(top_eigenvalues, index=factor_names),
        idiosyncratic_variance=pd.Series(idio_variance, index=assets),
        explained_variance_ratio=pd.Series(
            eigenvalues[:n_factors] / total_variance if total_variance > 0 else eigenvalues[:n_factors],
            index=factor_names,
        ),
    )


def pca_factor_covariance(model: PCAFactorModel) -> pd.DataFrame:
    """Reconstruct an N x N covariance matrix from a fitted PCA factor model: systematic risk
    (`loadings @ diag(factor_variance) @ loadings.T`) plus idiosyncratic risk on the diagonal
    only (off-diagonal idiosyncratic covariance is assumed zero -- the standard statistical
    factor model assumption that residuals are uncorrelated once the common factors are
    removed). This is the risk-model analogue to `ex_ante.shrinkage_covariance` -- both take a
    returns frame and produce an N x N covariance estimate usable anywhere the raw sample
    covariance is used today (`forecast_tracking_error`, `forecast_var`, `forecast_cvar`,
    `risk_budgeted_weights`)."""
    assets = list(model.loadings.index)
    loadings = model.loadings.to_numpy()
    factor_cov = np.diag(model.factor_variance.to_numpy())
    systematic = loadings @ factor_cov @ loadings.T
    reconstructed = systematic + np.diag(model.idiosyncratic_variance.to_numpy())
    return pd.DataFrame(reconstructed, index=assets, columns=assets)
