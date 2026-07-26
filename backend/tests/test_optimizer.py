import numpy as np
import pandas as pd

from app.analytics.optimizer import risk_budgeted_weights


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
