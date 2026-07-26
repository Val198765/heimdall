import pandas as pd

from app.analytics.ex_post import active_return, information_ratio, sharpe_ratio, tracking_error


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
