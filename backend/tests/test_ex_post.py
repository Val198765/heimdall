import numpy as np
import pandas as pd
import pytest

from app.analytics.ex_post import (
    active_return,
    appraisal_ratio,
    calmar_ratio,
    capture_ratios,
    compute_metrics,
    correlation_to_benchmark,
    historical_cvar,
    historical_var,
    information_ratio,
    jensens_alpha_beta,
    kurtosis,
    m2_measure,
    max_drawdown_duration_days,
    net_exposure_scaled_benchmark_return,
    omega_ratio,
    r_squared,
    sharpe_ratio,
    skewness,
    sortino_ratio,
    tracking_error,
    treynor_ratio,
    ulcer_index,
)


def test_active_return_is_zero_when_portfolio_tracks_benchmark():
    idx = pd.date_range("2024-01-01", periods=5)
    returns = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01], index=idx)
    assert (active_return(returns, returns) == 0).all()


def test_information_ratio_is_nan_with_zero_tracking_error():
    idx = pd.date_range("2024-01-01", periods=5)
    returns = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01], index=idx)
    assert pd.isna(information_ratio(returns, returns))


def test_tracking_error_positive_when_returns_diverge():
    idx = pd.date_range("2024-01-01", periods=5)
    portfolio = pd.Series([0.02, -0.01, 0.01, 0.0, 0.015], index=idx)
    benchmark = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01], index=idx)
    assert tracking_error(portfolio, benchmark) > 0


def test_net_exposure_scaled_benchmark_return_is_zero_at_zero_net_exposure():
    idx = pd.date_range("2024-01-01", periods=5)
    benchmark = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01], index=idx)
    net_exposure = pd.Series([0.0, 0.0, 0.0, 0.0, 0.0], index=idx)
    scaled = net_exposure_scaled_benchmark_return(net_exposure, benchmark)
    assert (scaled == 0).all()


def test_net_exposure_scaled_benchmark_return_matches_full_benchmark_at_unit_exposure():
    idx = pd.date_range("2024-01-01", periods=5)
    benchmark = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01], index=idx)
    net_exposure = pd.Series([1.0] * 5, index=idx)
    scaled = net_exposure_scaled_benchmark_return(net_exposure, benchmark)
    pd.testing.assert_series_equal(scaled, benchmark, check_names=False)


def test_net_exposure_scaled_benchmark_return_scales_proportionally():
    idx = pd.date_range("2024-01-01", periods=3)
    benchmark = pd.Series([0.02, -0.04, 0.01], index=idx)
    net_exposure = pd.Series([0.1, -0.2, 0.0], index=idx)
    scaled = net_exposure_scaled_benchmark_return(net_exposure, benchmark)
    np.testing.assert_allclose(scaled.to_numpy(), [0.002, 0.008, 0.0])


def test_net_exposure_scaled_benchmark_return_fills_missing_exposure_days_with_zero():
    idx = pd.date_range("2024-01-01", periods=3)
    benchmark = pd.Series([0.02, -0.04, 0.01], index=idx)
    net_exposure = pd.Series([0.5], index=idx[:1])
    scaled = net_exposure_scaled_benchmark_return(net_exposure, benchmark)
    np.testing.assert_allclose(scaled.to_numpy(), [0.01, 0.0, 0.0])


def test_sharpe_ratio_nan_when_no_variance():
    idx = pd.date_range("2024-01-01", periods=5)
    returns = pd.Series([0.01] * 5, index=idx)
    assert pd.isna(sharpe_ratio(returns))


def test_sharpe_ratio_accepts_a_daily_risk_free_series():
    idx = pd.date_range("2024-01-01", periods=4)
    returns = pd.Series([0.001, 0.002, -0.001, 0.0015], index=idx)

    flat = sharpe_ratio(returns, risk_free=0.05)
    # A date-indexed series with the same constant rate everywhere should match the flat scalar.
    as_series = pd.Series([0.05] * 4, index=idx)
    from_series = sharpe_ratio(returns, risk_free=as_series)
    assert from_series == flat


def test_sharpe_ratio_series_uses_the_rate_prevailing_on_each_date():
    idx = pd.date_range("2024-01-01", periods=4)
    returns = pd.Series([0.001, 0.002, -0.001, 0.0015], index=idx)
    # A much higher rate mid-series should pull the Sharpe below the flat-0% baseline.
    varying_rate = pd.Series([0.0, 0.0, 0.20, 0.0], index=idx)

    baseline = sharpe_ratio(returns, risk_free=0.0)
    with_spike = sharpe_ratio(returns, risk_free=varying_rate)
    assert with_spike < baseline


def test_sortino_ratio_nan_when_no_downside():
    idx = pd.date_range("2024-01-01", periods=5)
    returns = pd.Series([0.01, 0.02, 0.005, 0.03, 0.01], index=idx)
    assert pd.isna(sortino_ratio(returns))


def test_sortino_ratio_positive_with_mixed_returns():
    idx = pd.date_range("2024-01-01", periods=5)
    returns = pd.Series([0.02, -0.01, 0.015, -0.005, 0.01], index=idx)
    assert sortino_ratio(returns) > 0


def test_calmar_ratio_uses_max_drawdown():
    idx = pd.date_range("2024-01-01", periods=5)
    returns = pd.Series([0.01, -0.05, 0.02, 0.01, 0.01], index=idx)
    assert calmar_ratio(returns) != 0


def test_omega_ratio_above_one_when_gains_dominate():
    idx = pd.date_range("2024-01-01", periods=5)
    returns = pd.Series([0.02, -0.005, 0.02, -0.005, 0.02], index=idx)
    assert omega_ratio(returns) > 1


def test_skewness_and_kurtosis_are_finite_floats():
    idx = pd.date_range("2024-01-01", periods=20)
    rng = np.random.default_rng(0)
    returns = pd.Series(rng.normal(0, 0.01, 20), index=idx)
    assert np.isfinite(skewness(returns))
    assert np.isfinite(kurtosis(returns))


def test_historical_var_and_cvar_are_negative_for_losses():
    idx = pd.date_range("2024-01-01", periods=20)
    rng = np.random.default_rng(1)
    returns = pd.Series(rng.normal(-0.001, 0.02, 20), index=idx)
    var = historical_var(returns, confidence=0.95)
    cvar = historical_cvar(returns, confidence=0.95)
    assert cvar <= var


def test_jensens_alpha_beta_of_benchmark_against_itself_is_zero_alpha_unit_beta():
    idx = pd.date_range("2024-01-01", periods=10)
    returns = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01, 0.02, -0.01, 0.015, 0.0, -0.005], index=idx)
    alpha, beta = jensens_alpha_beta(returns, returns)
    assert alpha == pytest.approx(0.0, abs=1e-9)
    assert beta == pytest.approx(1.0)


def test_capture_ratios_of_benchmark_against_itself_are_one():
    idx = pd.date_range("2024-01-01", periods=10)
    returns = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01, 0.02, -0.01, 0.015, 0.0, -0.005], index=idx)
    up, down = capture_ratios(returns, returns)
    assert up == pytest.approx(1.0)
    assert down == pytest.approx(1.0)


def test_appraisal_ratio_is_nan_when_benchmark_has_no_variance():
    idx = pd.date_range("2024-01-01", periods=5)
    portfolio = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01], index=idx)
    benchmark = pd.Series([0.0] * 5, index=idx)
    assert pd.isna(appraisal_ratio(portfolio, benchmark))


def test_compute_metrics_includes_new_keys():
    idx = pd.date_range("2024-01-01", periods=10)
    portfolio = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01, 0.02, -0.01, 0.015, 0.0, -0.005], index=idx)
    benchmark = pd.Series([0.008, -0.015, 0.004, 0.001, 0.009, 0.018, -0.008, 0.012, 0.001, -0.004], index=idx)
    metrics = compute_metrics(portfolio, benchmark)
    for key in [
        "sortino", "calmar", "omega", "skewness", "kurtosis",
        "historical_var_95", "historical_cvar_95", "jensens_alpha", "beta",
        "up_capture", "down_capture", "appraisal_ratio", "correlation", "r_squared",
        "ulcer_index", "treynor_ratio", "m2_absolute", "m2_alpha", "max_drawdown_duration_days",
    ]:
        assert key in metrics


def test_treynor_ratio_of_benchmark_against_itself_equals_excess_return():
    idx = pd.date_range("2024-01-01", periods=10)
    returns = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01, 0.02, -0.01, 0.015, 0.0, -0.005], index=idx)
    # beta == 1 against itself, so Treynor collapses to (ann. return - rf) / 1.
    tr = treynor_ratio(returns, returns, risk_free=0.0)
    assert tr == pytest.approx(returns.mean() * 252)


def test_treynor_ratio_is_nan_when_beta_is_zero():
    idx = pd.date_range("2024-01-01", periods=5)
    portfolio = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01], index=idx)
    benchmark = pd.Series([0.0] * 5, index=idx)  # no variance -> beta undefined (NaN)
    assert pd.isna(treynor_ratio(portfolio, benchmark))


def test_m2_measure_of_benchmark_against_itself_has_zero_alpha():
    idx = pd.date_range("2024-01-01", periods=10)
    returns = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01, 0.02, -0.01, 0.015, 0.0, -0.005], index=idx)
    m2_absolute, m2_alpha = m2_measure(returns, returns, risk_free=0.0)
    assert m2_alpha == pytest.approx(0.0, abs=1e-9)
    assert m2_absolute == pytest.approx(returns.mean() * 252)


def test_max_drawdown_duration_is_zero_for_monotonically_rising_series():
    idx = pd.date_range("2024-01-01", periods=5)
    returns = pd.Series([0.01, 0.01, 0.01, 0.01, 0.01], index=idx)
    assert max_drawdown_duration_days(returns) == 0


def test_max_drawdown_duration_counts_days_until_recovery():
    idx = pd.date_range("2024-01-01", periods=6)
    # New peak, then 3 days underwater, then a 4th day that fully recovers past the prior peak.
    returns = pd.Series([0.10, -0.05, -0.02, -0.01, 0.02, 0.10], index=idx)
    duration = max_drawdown_duration_days(returns)
    assert duration > 0
    assert duration <= 4


def test_ulcer_index_is_zero_for_a_monotonically_rising_series():
    idx = pd.date_range("2024-01-01", periods=5)
    returns = pd.Series([0.01, 0.01, 0.01, 0.01, 0.01], index=idx)
    assert ulcer_index(returns) == pytest.approx(0.0)


def test_ulcer_index_is_positive_for_a_drawdown_path():
    idx = pd.date_range("2024-01-01", periods=4)
    # Up 10%, then down ~9.1% twice in a row -- a real, sustained drawdown below the peak.
    returns = pd.Series([0.10, -0.05, -0.05, 0.0], index=idx)
    ui = ulcer_index(returns)
    assert ui > 0
    # RMS drawdown should be less severe than the single worst-point max drawdown.
    cumulative = (1 + returns).cumprod()
    max_dd = abs((cumulative / cumulative.cummax() - 1).min())
    assert ui < max_dd


def test_correlation_to_benchmark_is_one_against_itself():
    idx = pd.date_range("2024-01-01", periods=10)
    returns = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01, 0.02, -0.01, 0.015, 0.0, -0.005], index=idx)
    assert correlation_to_benchmark(returns, returns) == pytest.approx(1.0)


def test_correlation_to_benchmark_is_nan_with_no_variance():
    idx = pd.date_range("2024-01-01", periods=5)
    portfolio = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01], index=idx)
    benchmark = pd.Series([0.0] * 5, index=idx)
    assert pd.isna(correlation_to_benchmark(portfolio, benchmark))


def test_r_squared_is_one_against_itself():
    idx = pd.date_range("2024-01-01", periods=10)
    returns = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01, 0.02, -0.01, 0.015, 0.0, -0.005], index=idx)
    assert r_squared(returns, returns) == pytest.approx(1.0)


def test_r_squared_is_near_zero_for_uncorrelated_series():
    idx = pd.date_range("2024-01-01", periods=200)
    rng = np.random.default_rng(2)
    portfolio = pd.Series(rng.normal(0, 0.01, 200), index=idx)
    benchmark = pd.Series(rng.normal(0, 0.01, 200), index=idx)
    assert r_squared(portfolio, benchmark) < 0.05


def test_r_squared_equals_correlation_squared():
    idx = pd.date_range("2024-01-01", periods=10)
    portfolio = pd.Series([0.01, -0.02, 0.005, 0.0, 0.01, 0.02, -0.01, 0.015, 0.0, -0.005], index=idx)
    benchmark = pd.Series([0.008, -0.015, 0.004, 0.001, 0.009, 0.018, -0.008, 0.012, 0.001, -0.004], index=idx)
    corr = correlation_to_benchmark(portfolio, benchmark)
    assert r_squared(portfolio, benchmark) == pytest.approx(corr**2)
