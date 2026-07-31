import pandas as pd
import pytest

from app.analytics.tear_sheet_extras import (
    daily_contribution,
    monthly_returns_table,
    top_holdings,
    trailing_horizon_returns,
    ttm_dividend_yield,
)


def _bars(closes: list[float], dividends: list[float] | None, idx: pd.DatetimeIndex) -> pd.DataFrame:
    return pd.DataFrame(
        {"close": closes, "dividend": dividends or [0.0] * len(closes)}, index=idx
    )


def test_trailing_horizon_returns_computes_1m_from_value_series():
    idx = pd.date_range("2024-01-01", periods=400, freq="D")
    value = pd.Series(range(1, 401), index=idx, dtype=float)  # linear ramp: value == day number
    out = trailing_horizon_returns(value)
    # ~30 days back should be well within range and give a positive return (later > earlier).
    assert out["1m"] is not None
    assert out["1m"] > 0
    # 10y horizon is far beyond this ~400-day series -> None (insufficient history).
    assert out["10y"] is None
    assert out["si"] is not None


def test_trailing_horizon_returns_ytd_uses_prior_year_end():
    idx = pd.date_range("2023-06-01", periods=300, freq="D")
    value = pd.Series(range(1, 301), index=idx, dtype=float)
    out = trailing_horizon_returns(value)
    assert out["ytd"] is not None


def test_trailing_horizon_returns_empty_series_returns_all_none():
    out = trailing_horizon_returns(pd.Series(dtype=float))
    assert all(v is None for v in out.values())


def test_monthly_returns_table_buckets_by_year_and_month():
    idx = pd.date_range("2024-01-01", periods=70, freq="D")
    returns = pd.Series(0.001, index=idx)
    table = monthly_returns_table(returns)
    assert "2024" in table
    assert "1" in table["2024"]
    assert "2" in table["2024"]
    # A steady positive daily return should produce positive monthly returns.
    assert table["2024"]["1"] > 0


def test_monthly_returns_table_empty_returns_empty_dict():
    assert monthly_returns_table(pd.Series(dtype=float)) == {}


def test_ttm_dividend_yield_sums_weighted_dividend_income():
    idx = pd.date_range("2024-01-01", periods=5, freq="D")
    weights = pd.DataFrame({"AAA": [1.0, 1.0, 1.0, 1.0, 1.0]}, index=idx)
    bars = {"AAA": _bars([100.0, 100.0, 100.0, 100.0, 100.0], [0.0, 1.0, 0.0, 0.0, 0.0], idx)}
    yield_ = ttm_dividend_yield(weights, bars)
    # One $1 dividend on a $100 stock held at 100% weight -> 1% contribution.
    assert yield_ == pytest.approx(0.01)


def test_ttm_dividend_yield_empty_weights_is_zero():
    assert ttm_dividend_yield(pd.DataFrame(), {}) == 0.0


def test_top_holdings_ranks_by_absolute_weight_descending():
    idx = pd.date_range("2024-01-01", periods=2)
    weights = pd.DataFrame({"AAA": [0.1, 0.2], "BBB": [0.1, -0.5], "CCC": [0.1, 0.0]}, index=idx)
    holdings = top_holdings(weights, n=10)
    assert [h["symbol"] for h in holdings] == ["BBB", "AAA"]  # CCC excluded (zero final weight)
    assert holdings[0]["weight"] == pytest.approx(-0.5)


def test_top_holdings_respects_n_limit():
    idx = pd.date_range("2024-01-01", periods=1)
    weights = pd.DataFrame({s: [0.1] for s in ["A", "B", "C", "D"]}, index=idx)
    assert len(top_holdings(weights, n=2)) == 2


def test_top_holdings_empty_weights_returns_empty_list():
    assert top_holdings(pd.DataFrame()) == []


def test_daily_contribution_scales_weight_by_price_return():
    idx = pd.date_range("2024-01-01", periods=3, freq="D")
    weights = pd.DataFrame({"AAA": [1.0, 1.0, 1.0]}, index=idx)
    bars = {"AAA": _bars([100.0, 110.0, 99.0], None, idx)}
    contrib = daily_contribution(weights, bars)
    # Day 2: +10% price move at 100% weight -> +0.10 contribution.
    assert contrib["AAA"].iloc[1] == pytest.approx(0.10)
    # Day 3: -10% price move at 100% weight -> -0.10 contribution.
    assert contrib["AAA"].iloc[2] == pytest.approx(-0.10)


def test_daily_contribution_empty_weights_returns_empty_frame():
    result = daily_contribution(pd.DataFrame(), {})
    assert result.empty
