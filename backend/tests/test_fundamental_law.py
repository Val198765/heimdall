import pandas as pd

from app.analytics.fundamental_law import (
    breadth,
    fundamental_law_ir,
    information_coefficient,
    transfer_coefficient,
)


def test_information_coefficient_is_high_for_a_perfect_signal():
    dates = pd.date_range("2024-01-01", periods=5, freq="B")
    # Weights on day t perfectly rank-predict the forward return on day t: whichever name
    # gets the bigger tilt also gets the bigger subsequent return. Three names, since a
    # meaningful cross-sectional rank correlation needs more than two points.
    weights = pd.DataFrame({"A": [0.5] * 5, "B": [0.3] * 5, "C": [0.2] * 5}, index=dates)
    forward_returns = pd.DataFrame(
        {"A": [0.03] * 5, "B": [0.02] * 5, "C": [0.01] * 5}, index=dates
    )

    ic = information_coefficient(weights, forward_returns)
    assert ic is not None
    assert ic == 1.0


def test_information_coefficient_is_none_without_overlap():
    weights = pd.DataFrame({"A": [0.5]}, index=pd.date_range("2024-01-01", periods=1))
    forward_returns = pd.DataFrame({"A": [0.01]}, index=pd.date_range("2025-01-01", periods=1))
    assert information_coefficient(weights, forward_returns) is None


def test_breadth_counts_nonzero_positions_and_annualizes():
    dates = pd.date_range("2024-01-01", periods=2, freq="B")
    weights = pd.DataFrame({"A": [1.0, 1.0], "B": [0.0, 1.0], "C": [0.0, 0.0]}, index=dates)
    # Day 1: 1 active name, day 2: 2 active names -> mean 1.5, x252.
    assert breadth(weights) == 1.5 * 252


def test_transfer_coefficient_is_one_for_identical_weights():
    w = pd.Series({"A": 0.5, "B": 0.3, "C": 0.2})
    assert transfer_coefficient(w, w) == 1.0


def test_fundamental_law_ir_matches_grinold_kahn_formula():
    ir = fundamental_law_ir(ic=0.1, br=100, tc=1.0)
    assert ir is not None
    assert abs(ir - 1.0) < 1e-9  # 0.1 * sqrt(100) = 1.0
