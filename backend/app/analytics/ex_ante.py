"""Ex ante (forecasted, before-the-fact) risk analytics.

Unlike ex_post (realized-return math), this requires an actual risk model: forecasted
covariances/factor exposures used to project tracking error, VaR, and expected IR *before*
the strategy has traded. Stub pending a choice of risk model (factor model vs. sample
covariance vs. shrinkage estimator).
"""

from __future__ import annotations

import pandas as pd


def forecast_tracking_error(target_weights: dict[str, float], benchmark_weights: dict[str, float], covariance: pd.DataFrame) -> float:
    raise NotImplementedError("Requires a covariance/risk model — not yet wired up.")


def forecast_var(target_weights: dict[str, float], covariance: pd.DataFrame, confidence: float = 0.95) -> float:
    raise NotImplementedError("Requires a covariance/risk model — not yet wired up.")
