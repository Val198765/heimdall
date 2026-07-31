import pandas as pd

from app.analytics.liquidity import days_to_liquidate


def _bars(volume: float, close: float, n: int = 30) -> pd.DataFrame:
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    return pd.DataFrame({"close": [close] * n, "volume": [volume] * n}, index=dates)


def test_days_to_liquidate_basic_math():
    # NAV=1,000,000, weight=0.30 -> $300,000 position. Price=$100 -> 3,000 shares.
    # ADV=100,000 shares, 3% participation -> 3,000 shares/day cap -> 1 day to liquidate.
    bars_by_symbol = {"AAPL": _bars(volume=100_000, close=100.0)}
    result = days_to_liquidate({"AAPL": 0.30}, nav=1_000_000, bars_by_symbol=bars_by_symbol)
    assert abs(result["AAPL"] - 1.0) < 1e-9


def test_days_to_liquidate_uses_only_trailing_window():
    # 60 days of thin volume followed by no override -- tail(30) should only see the last 30.
    dates = pd.date_range("2024-01-01", periods=60, freq="B")
    volume = [1_000] * 30 + [100_000] * 30
    bars = pd.DataFrame({"close": [50.0] * 60, "volume": volume}, index=dates)
    result = days_to_liquidate({"AAPL": 0.1}, nav=1_000_000, bars_by_symbol={"AAPL": bars}, adv_window=30)
    # ADV over the trailing 30 days is 100,000, not blended with the older thin volume.
    expected_adv = 100_000
    position_shares = (0.1 * 1_000_000) / 50.0
    assert abs(result["AAPL"] - position_shares / (0.03 * expected_adv)) < 1e-9


def test_days_to_liquidate_none_when_no_volume_data():
    bars = pd.DataFrame({"close": [100.0] * 5}, index=pd.date_range("2024-01-01", periods=5, freq="B"))
    result = days_to_liquidate({"AAPL": 0.2}, nav=1_000_000, bars_by_symbol={"AAPL": bars})
    assert result["AAPL"] is None


def test_days_to_liquidate_none_when_symbol_missing():
    result = days_to_liquidate({"AAPL": 0.2}, nav=1_000_000, bars_by_symbol={})
    assert result["AAPL"] is None


def test_days_to_liquidate_skips_zero_weight_positions():
    bars_by_symbol = {"AAPL": _bars(volume=100_000, close=100.0)}
    result = days_to_liquidate({"AAPL": 0.0}, nav=1_000_000, bars_by_symbol=bars_by_symbol)
    assert "AAPL" not in result


def test_days_to_liquidate_handles_short_positions_by_magnitude():
    bars_by_symbol = {"AAPL": _bars(volume=100_000, close=100.0)}
    result = days_to_liquidate({"AAPL": -0.30}, nav=1_000_000, bars_by_symbol=bars_by_symbol)
    assert abs(result["AAPL"] - 1.0) < 1e-9
