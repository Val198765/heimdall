import numpy as np
import pandas as pd
import pytest

from app.analytics.factor_model import fit_pca_factors, pca_factor_covariance


def _single_factor_returns(n_assets=6, n_obs=200, seed=11) -> pd.DataFrame:
    """Synthetic returns with one dominant common factor plus small idiosyncratic noise --
    a case where PCA should cleanly recover a one-factor structure explaining most variance."""
    rng = np.random.default_rng(seed)
    common = rng.normal(scale=0.02, size=n_obs)
    betas = rng.uniform(0.5, 1.5, size=n_assets)
    idio = rng.normal(scale=0.002, size=(n_obs, n_assets))
    data = common[:, np.newaxis] * betas[np.newaxis, :] + idio
    return pd.DataFrame(data, columns=[f"A{i}" for i in range(n_assets)])


def _random_returns(n_assets=5, n_obs=60, seed=3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    data = rng.normal(scale=0.01, size=(n_obs, n_assets))
    return pd.DataFrame(data, columns=[f"A{i}" for i in range(n_assets)])


def test_single_dominant_factor_explains_most_variance():
    returns = _single_factor_returns()
    model = fit_pca_factors(returns, n_factors=1)

    assert model.explained_variance_ratio.iloc[0] > 0.8
    assert model.factor_returns.shape == (200, 1)
    assert model.loadings.shape == (6, 1)
    assert (model.idiosyncratic_variance >= 0).all()


def test_factor_returns_are_uncorrelated_across_factors():
    returns = _random_returns(n_assets=6, n_obs=100)
    model = fit_pca_factors(returns, n_factors=3)

    corr = model.factor_returns.corr().to_numpy()
    off_diagonal = corr[~np.eye(3, dtype=bool)]
    np.testing.assert_allclose(off_diagonal, 0.0, atol=1e-8)


def test_rejects_n_factors_not_strictly_less_than_min_dimension():
    returns = _random_returns(n_assets=4, n_obs=60)
    with pytest.raises(ValueError, match="n_factors"):
        fit_pca_factors(returns, n_factors=4)
    with pytest.raises(ValueError, match="n_factors"):
        fit_pca_factors(returns, n_factors=0)


def test_reconstructed_covariance_is_symmetric_psd_and_matches_diagonal():
    returns = _random_returns(n_assets=5, n_obs=80)
    model = fit_pca_factors(returns, n_factors=2)
    cov = pca_factor_covariance(model)

    assert cov.shape == (5, 5)
    np.testing.assert_allclose(cov.to_numpy(), cov.to_numpy().T, atol=1e-12)
    eigenvalues = np.linalg.eigvalsh(cov.to_numpy())
    assert (eigenvalues >= -1e-10).all()

    sample_cov = returns.cov(ddof=0)
    # Systematic + idiosyncratic diagonal must reconstruct each asset's own variance exactly --
    # only off-diagonal covariance is approximated by dropping unretained components.
    np.testing.assert_allclose(
        np.diag(cov.to_numpy()), np.diag(sample_cov.to_numpy()), atol=1e-10
    )


def test_more_factors_explain_more_variance():
    returns = _random_returns(n_assets=6, n_obs=100)
    model_1 = fit_pca_factors(returns, n_factors=1)
    model_3 = fit_pca_factors(returns, n_factors=3)

    assert model_3.explained_variance_ratio.sum() > model_1.explained_variance_ratio.sum()
