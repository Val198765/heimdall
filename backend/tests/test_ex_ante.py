import numpy as np
import pandas as pd
import pytest

from app.analytics.ex_ante import forecast_cvar, forecast_tracking_error, forecast_var, shrinkage_covariance


def _random_returns(n_assets=4, n_obs=60, seed=7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    data = rng.normal(scale=0.01, size=(n_obs, n_assets))
    return pd.DataFrame(data, columns=[f"A{i}" for i in range(n_assets)])


def test_shrinkage_covariance_is_symmetric_and_psd():
    returns = _random_returns()
    cov = shrinkage_covariance(returns)

    assert cov.shape == (4, 4)
    np.testing.assert_allclose(cov.to_numpy(), cov.to_numpy().T, atol=1e-12)
    eigenvalues = np.linalg.eigvalsh(cov.to_numpy())
    assert (eigenvalues >= -1e-10).all()


def test_shrinkage_covariance_handles_zero_variance_without_dividing_by_zero():
    # All-identical daily returns -> sample covariance is exactly zero everywhere.
    returns = pd.DataFrame({"A": [0.01] * 10, "B": [0.01] * 10})
    cov = shrinkage_covariance(returns)
    np.testing.assert_allclose(cov.to_numpy(), 0.0, atol=1e-20)


def test_shrinkage_covariance_requires_at_least_two_observations():
    returns = pd.DataFrame({"A": [0.01]})
    with pytest.raises(ValueError, match="at least 2"):
        shrinkage_covariance(returns)


def test_forecast_tracking_error_scales_with_weight_and_is_annualized():
    cov = pd.DataFrame({"A": [0.0001, 0.0], "B": [0.0, 0.0001]}, index=["A", "B"])
    w_small = pd.Series({"A": 0.1, "B": 0.0})
    w_large = pd.Series({"A": 1.0, "B": 0.0})

    te_small = forecast_tracking_error(w_small, cov)
    te_large = forecast_tracking_error(w_large, cov)

    assert te_large == pytest.approx(te_small * 10, rel=1e-6)
    # sqrt(0.0001) * sqrt(252) at w=1.0
    assert te_large == pytest.approx(0.01 * (252**0.5), rel=1e-6)


def test_forecast_var_and_cvar_are_positive_and_cvar_exceeds_var():
    cov = pd.DataFrame({"A": [0.0004, 0.0], "B": [0.0, 0.0004]}, index=["A", "B"])
    w = pd.Series({"A": 0.5, "B": 0.5})

    var95 = forecast_var(w, cov, confidence=0.95)
    cvar95 = forecast_cvar(w, cov, confidence=0.95)

    assert var95 > 0
    assert cvar95 > var95
