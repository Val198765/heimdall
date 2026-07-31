import numpy as np
import pandas as pd
import pytest

from app.analytics.optimizer import risk_budgeted_weights
from app.analytics.treynor_black import (
    core_allocation,
    factor_adjusted_alpha,
    optimal_active_weights,
    residual_covariance,
)


def test_factor_adjusted_alpha_recovers_known_alpha_and_beta():
    dates = pd.date_range("2024-01-01", periods=60, freq="B")
    rng = np.random.default_rng(0)
    market = pd.Series(rng.normal(0, 0.01, len(dates)), index=dates)
    style = pd.Series(rng.normal(0, 0.01, len(dates)), index=dates)
    factor_returns = pd.DataFrame({"market": market, "Momentum": style})

    # Noise-free: sleeve-a is pure alpha + 0.5 market beta (no style exposure); sleeve-b has no
    # alpha, pure 1.0 market beta plus 0.3 style beta.
    daily_alpha = 0.0005
    sleeve_a = daily_alpha + 0.5 * market
    sleeve_b = 1.0 * market + 0.3 * style
    sleeve_returns = pd.DataFrame({"sleeve-a": sleeve_a, "sleeve-b": sleeve_b})

    alpha, betas, residuals = factor_adjusted_alpha(sleeve_returns, factor_returns)

    assert alpha["sleeve-a"] == pytest.approx(daily_alpha)
    assert alpha["sleeve-b"] == pytest.approx(0.0)
    assert betas.loc["sleeve-a", "market"] == pytest.approx(0.5)
    assert betas.loc["sleeve-a", "Momentum"] == pytest.approx(0.0)
    assert betas.loc["sleeve-b", "market"] == pytest.approx(1.0)
    assert betas.loc["sleeve-b", "Momentum"] == pytest.approx(0.3)
    assert residuals.abs().to_numpy().max() < 1e-9


def test_residual_covariance_matches_shrinkage_covariance():
    from app.analytics.ex_ante import shrinkage_covariance

    residuals = pd.DataFrame(
        {"sleeve-a": [0.01, -0.02, 0.005, 0.0], "sleeve-b": [-0.005, 0.01, 0.0, 0.02]}
    )
    pd.testing.assert_frame_equal(residual_covariance(residuals), shrinkage_covariance(residuals))


def test_optimal_active_weights_matches_risk_budgeted_weights():
    alpha = pd.Series({"sleeve-a": 0.001, "sleeve-b": 0.0002})
    cov = pd.DataFrame({"sleeve-a": [0.0004, 0.0], "sleeve-b": [0.0, 0.0009]}, index=["sleeve-a", "sleeve-b"])
    bounds = {"sleeve-a": (0.0, 1.0), "sleeve-b": (0.0, 1.0)}

    active = optimal_active_weights(alpha, cov, bounds, max_gross_leverage=1.0, target_tracking_error=0.05)
    expected = risk_budgeted_weights(alpha, cov, bounds, 1.0, 0.05)

    pd.testing.assert_series_equal(active, expected)


def test_core_allocation_neutralizes_aggregate_market_beta():
    active_weights = pd.Series({"sleeve-a": 0.6, "sleeve-b": 0.4})
    market_betas = pd.Series({"sleeve-a": 0.5, "sleeve-b": 1.0})

    core = core_allocation(active_weights, market_betas)

    assert core == pytest.approx(1.0 - (0.6 * 0.5 + 0.4 * 1.0))


def test_core_allocation_zero_beta_sleeves_keep_full_core():
    active_weights = pd.Series({"sleeve-a": 0.3, "sleeve-b": 0.3})
    market_betas = pd.Series({"sleeve-a": 0.0, "sleeve-b": 0.0})

    assert core_allocation(active_weights, market_betas) == pytest.approx(1.0)

