import pandas as pd
import pytest

from app.analytics.stress_testing import StressScenario, apply_scenario, built_in_scenarios, run_stress_tests


def test_equity_shock_scales_with_net_exposure():
    weights = pd.Series({"A": 0.6, "B": 0.4})
    cov = pd.DataFrame({"A": [0.04, 0.0], "B": [0.0, 0.04]}, index=["A", "B"])
    scenario = StressScenario("Equity -20%", "equity_shock", -0.20)

    result = apply_scenario(weights, cov, scenario)

    assert result["projected_loss_pct"] == -0.20 * 1.0  # net exposure sums to 1.0


def test_equity_shock_reflects_net_short_exposure():
    weights = pd.Series({"A": 0.6, "B": -0.4})
    cov = pd.DataFrame({"A": [0.04, 0.0], "B": [0.0, 0.04]}, index=["A", "B"])
    scenario = StressScenario("Equity -20%", "equity_shock", -0.20)

    result = apply_scenario(weights, cov, scenario)

    assert result["projected_loss_pct"] == pytest.approx(-0.20 * 0.2)  # net exposure sums to 0.2


def test_vol_spike_rescales_to_target_volatility():
    weights = pd.Series({"A": 1.0})
    cov = pd.DataFrame({"A": [0.01**2]}, index=["A"])  # 1% daily vol -> ~15.9% annualized
    scenario = StressScenario("Vol spike to 40%", "vol_spike", 0.40)

    result = apply_scenario(weights, cov, scenario)

    assert result["projected_loss_pct"] < 0


def test_rate_shock_only_bites_when_leveraged():
    weights = pd.Series({"A": 1.0})
    cov = pd.DataFrame({"A": [0.0001]}, index=["A"])
    scenario = StressScenario("Rate +100bp", "rate_shock", 0.01)

    unlevered = apply_scenario(weights, cov, scenario, gross_leverage=1.0)
    levered = apply_scenario(weights, cov, scenario, gross_leverage=2.0)

    assert unlevered["projected_loss_pct"] == 0.0
    assert levered["projected_loss_pct"] == -0.01 * 1.0


def test_run_stress_tests_covers_all_built_ins():
    weights = pd.Series({"A": 0.5, "B": 0.5})
    cov = pd.DataFrame({"A": [0.0004, 0.0], "B": [0.0, 0.0004]}, index=["A", "B"])

    results = run_stress_tests(weights, cov, gross_leverage=1.2)

    assert len(results) == len(built_in_scenarios())
    assert {r["scenario"] for r in results} == {s.name for s in built_in_scenarios()}
