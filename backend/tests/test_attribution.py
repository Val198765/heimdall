import pandas as pd

from app.analytics.attribution import brinson_fachler, brinson_fachler_over_time, sector_exposure_over_time

SECTOR_MAP = {"AAPL": "Technology", "MSFT": "Technology", "XOM": "Energy", "CVX": "Energy"}


def test_brinson_fachler_totals_sum_to_active_return():
    portfolio_weights = pd.Series({"AAPL": 0.6, "MSFT": 0.0, "XOM": 0.2, "CVX": 0.2})
    benchmark_weights = pd.Series({"AAPL": 0.25, "MSFT": 0.25, "XOM": 0.25, "CVX": 0.25})
    symbol_returns = pd.Series({"AAPL": 0.05, "MSFT": 0.02, "XOM": -0.01, "CVX": 0.00})

    result = brinson_fachler(portfolio_weights, benchmark_weights, symbol_returns, SECTOR_MAP)

    portfolio_return = float((portfolio_weights * symbol_returns).sum())
    benchmark_return = float((benchmark_weights * symbol_returns).sum())
    active_return = portfolio_return - benchmark_return

    total_of_totals = sum(effects["total"] for effects in result.values())
    assert abs(total_of_totals - active_return) < 1e-9


def test_brinson_fachler_zero_active_weight_and_return_gives_zero_effects():
    # Portfolio identical to benchmark -> no allocation or selection effect anywhere.
    weights = pd.Series({"AAPL": 0.5, "XOM": 0.5})
    returns = pd.Series({"AAPL": 0.03, "XOM": -0.02})

    result = brinson_fachler(weights, weights, returns, SECTOR_MAP)

    for effects in result.values():
        assert abs(effects["total"]) < 1e-12


def test_brinson_fachler_groups_unmapped_symbols_as_unclassified():
    weights = pd.Series({"AAPL": 0.5, "UNKNOWN": 0.5})
    returns = pd.Series({"AAPL": 0.01, "UNKNOWN": 0.02})

    result = brinson_fachler(weights, weights, returns, SECTOR_MAP)

    assert "Unclassified" in result
    assert "Technology" in result


def test_brinson_fachler_over_time_sums_per_period_effects():
    dates = pd.date_range("2024-01-01", periods=2, freq="B")
    weights_history = pd.DataFrame(
        {"AAPL": [1.0, 0.5], "XOM": [0.0, 0.5]}, index=dates
    )
    benchmark_weights_history = pd.DataFrame(
        {"AAPL": [0.5, 0.5], "XOM": [0.5, 0.5]}, index=dates
    )
    returns_frame = pd.DataFrame(
        {"AAPL": [0.02, 0.01], "XOM": [-0.01, 0.00]}, index=dates
    )

    totals = brinson_fachler_over_time(
        weights_history, benchmark_weights_history, returns_frame, SECTOR_MAP
    )

    day_1 = brinson_fachler(
        weights_history.loc[dates[0]], benchmark_weights_history.loc[dates[0]],
        returns_frame.loc[dates[0]], SECTOR_MAP,
    )
    day_2 = brinson_fachler(
        weights_history.loc[dates[1]], benchmark_weights_history.loc[dates[1]],
        returns_frame.loc[dates[1]], SECTOR_MAP,
    )
    for sector in totals:
        expected = day_1.get(sector, {}).get("total", 0.0) + day_2.get(sector, {}).get("total", 0.0)
        assert abs(totals[sector]["total"] - expected) < 1e-9


def test_sector_exposure_over_time_reports_per_day_sector_weights():
    dates = pd.date_range("2024-01-01", periods=2, freq="B")
    weights_history = pd.DataFrame(
        {"AAPL": [0.6, 0.2], "XOM": [0.4, 0.8]}, index=dates
    )

    exposure = sector_exposure_over_time(weights_history, SECTOR_MAP)

    day_1, day_2 = str(dates[0].date()), str(dates[1].date())
    assert exposure[day_1]["Technology"] == 0.6
    assert exposure[day_1]["Energy"] == 0.4
    assert exposure[day_2]["Technology"] == 0.2
    assert exposure[day_2]["Energy"] == 0.8


def test_sector_exposure_over_time_empty_history():
    assert sector_exposure_over_time(pd.DataFrame(), SECTOR_MAP) == {}
