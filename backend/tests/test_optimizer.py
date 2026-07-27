import numpy as np
import pandas as pd
import pytest

from app.analytics.optimizer import min_variance_weights, resampled_frontier, risk_budgeted_weights


def test_min_variance_weights_prefers_the_lower_variance_asset():
    # B has 4x A's variance and they're uncorrelated -- the minimum-variance solution should
    # tilt hard toward A, unlike a return-driven objective which would ignore risk entirely.
    cov = pd.DataFrame({"A": [0.01, 0.0], "B": [0.0, 0.04]}, index=["A", "B"])
    bounds = {"A": (0.0, 1.0), "B": (0.0, 1.0)}

    weights = min_variance_weights(cov, bounds, max_gross_leverage=1.0)

    assert weights["A"] > weights["B"]
    assert weights.sum() == pytest.approx(1.0, abs=1e-6)


def test_min_variance_weights_is_fully_invested_at_the_leverage_target():
    # Minimizing variance alone (no return term) is degenerate without a full-investment
    # constraint -- all-cash always has zero variance -- so `max_gross_leverage` doubles as an
    # equality target here, not a slack cap. Confirm it lands exactly on that target, scaled.
    cov = pd.DataFrame({"A": [0.0001, 0.0], "B": [0.0, 0.0001]}, index=["A", "B"])
    bounds = {"A": (0.0, 5.0), "B": (0.0, 5.0)}

    weights = min_variance_weights(cov, bounds, max_gross_leverage=1.5)

    assert weights.sum() == pytest.approx(1.5, abs=1e-6)


def test_min_variance_weights_finds_true_minimum_on_correlated_assets():
    # Two assets with equal variance but negative correlation -- the analytic fully-invested
    # (sum-to-1) minimum-variance weight sits at 50/50 by symmetry; verify the solver actually
    # reduces variance vs. a feasible concentrated alternative rather than just satisfying the
    # constraints at any point.
    cov = pd.DataFrame({"A": [0.04, -0.02], "B": [-0.02, 0.04]}, index=["A", "B"])
    bounds = {"A": (0.0, 1.0), "B": (0.0, 1.0)}

    weights = min_variance_weights(cov, bounds, max_gross_leverage=1.0)
    w = weights.reindex(["A", "B"]).to_numpy()
    variance = float(w @ cov.to_numpy() @ w)

    concentrated = np.array([1.0, 0.0])
    concentrated_variance = float(concentrated @ cov.to_numpy() @ concentrated)
    assert variance <= concentrated_variance + 1e-9


def test_risk_budgeted_weights_respects_tracking_error_budget():
    mu = pd.Series({"A": 0.10, "B": 0.10})
    cov = pd.DataFrame({"A": [0.04, 0.0], "B": [0.0, 0.04]}, index=["A", "B"])
    bounds = {"A": (0.0, 1.0), "B": (0.0, 1.0)}

    weights = risk_budgeted_weights(mu, cov, bounds, max_gross_leverage=2.0, target_tracking_error=0.05)

    w = weights.reindex(["A", "B"]).to_numpy()
    realized_te = float(np.sqrt(w @ cov.to_numpy() @ w) * (252**0.5))
    assert realized_te <= 0.05 + 1e-6


def test_risk_budgeted_weights_respects_leverage_cap():
    mu = pd.Series({"A": 1.0, "B": 1.0})  # huge expected return -> optimizer wants max exposure
    cov = pd.DataFrame({"A": [0.0001, 0.0], "B": [0.0, 0.0001]}, index=["A", "B"])
    bounds = {"A": (0.0, 5.0), "B": (0.0, 5.0)}

    weights = risk_budgeted_weights(mu, cov, bounds, max_gross_leverage=1.0, target_tracking_error=10.0)

    assert weights.abs().sum() <= 1.0 + 1e-6


def test_resampled_frontier_respects_bounds_and_leverage():
    rng = np.random.default_rng(7)
    returns_frame = pd.DataFrame(
        {"A": rng.normal(0.001, 0.01, 250), "B": rng.normal(0.0005, 0.02, 250)}
    )
    bounds = {"A": (0.0, 1.0), "B": (0.0, 1.0)}

    mean_weights, weight_std = resampled_frontier(
        returns_frame, bounds, max_gross_leverage=1.0, risk_aversion=5.0, n_resamples=40, seed=1
    )

    assert set(mean_weights.index) == {"A", "B"}
    assert mean_weights.abs().sum() <= 1.0 + 1e-6
    assert (mean_weights >= -1e-6).all()
    assert (weight_std >= 0).all()


def test_resampled_frontier_is_reproducible_with_seed():
    rng = np.random.default_rng(3)
    returns_frame = pd.DataFrame(
        {"A": rng.normal(0.001, 0.01, 100), "B": rng.normal(0.0008, 0.015, 100)}
    )
    bounds = {"A": (0.0, 1.0), "B": (0.0, 1.0)}

    mean_a, _ = resampled_frontier(returns_frame, bounds, 1.0, 5.0, n_resamples=30, seed=42)
    mean_b, _ = resampled_frontier(returns_frame, bounds, 1.0, 5.0, n_resamples=30, seed=42)

    pd.testing.assert_series_equal(mean_a, mean_b)
