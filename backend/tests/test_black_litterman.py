import numpy as np
import pandas as pd

from app.analytics.black_litterman import blend_views, equilibrium_returns


def test_equilibrium_returns_matches_reverse_optimization_formula():
    cov = pd.DataFrame({"A": [0.04, 0.01], "B": [0.01, 0.09]}, index=["A", "B"])
    market_weights = pd.Series({"A": 0.6, "B": 0.4})
    risk_aversion = 2.5

    pi = equilibrium_returns(cov, market_weights, risk_aversion)

    expected = risk_aversion * cov.to_numpy() @ market_weights.to_numpy()
    np.testing.assert_allclose(pi.reindex(["A", "B"]).to_numpy(), expected)


def test_blend_views_no_views_returns_equilibrium_unchanged():
    equilibrium = pd.Series({"A": 0.05, "B": 0.03})
    cov = pd.DataFrame({"A": [0.04, 0.0], "B": [0.0, 0.09]}, index=["A", "B"])

    posterior = blend_views(equilibrium, {}, {}, cov)

    pd.testing.assert_series_equal(posterior, equilibrium)


def test_blend_views_pulls_posterior_toward_a_confident_view():
    equilibrium = pd.Series({"A": 0.05, "B": 0.03})
    cov = pd.DataFrame({"A": [0.04, 0.0], "B": [0.0, 0.09]}, index=["A", "B"])

    # A high-confidence view that A returns 20% should pull A's posterior mean well above its
    # 5% equilibrium prior, without materially disturbing B (no view on B).
    posterior = blend_views(equilibrium, {"A": 0.20}, {"A": 0.95}, cov)

    assert posterior["A"] > equilibrium["A"]
    assert posterior["A"] < 0.20  # blended, not fully overwritten
    assert abs(posterior["B"] - equilibrium["B"]) < 1e-9


def test_blend_views_low_confidence_stays_close_to_equilibrium():
    equilibrium = pd.Series({"A": 0.05, "B": 0.03})
    cov = pd.DataFrame({"A": [0.04, 0.0], "B": [0.0, 0.09]}, index=["A", "B"])

    posterior_low_conf = blend_views(equilibrium, {"A": 0.20}, {"A": 0.01}, cov)
    posterior_high_conf = blend_views(equilibrium, {"A": 0.20}, {"A": 0.95}, cov)

    assert abs(posterior_low_conf["A"] - equilibrium["A"]) < abs(posterior_high_conf["A"] - equilibrium["A"])
