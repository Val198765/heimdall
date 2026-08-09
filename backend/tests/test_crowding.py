from datetime import date

import pandas as pd

from app.analytics.crowding import factor_correlations


class _FakeFactorFeed:
    """MTUM moves in lockstep with `returns` (perfect correlation), VLUE is flat (no signal,
    correlation ~0/undefined), and QUAL isn't backed by any data at all (should be skipped)."""

    def __init__(self, close_dates: pd.DatetimeIndex, mtum_close: list[float]) -> None:
        self.close_dates = close_dates
        self.mtum_close = mtum_close

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        if symbol == "MTUM":
            return pd.DataFrame({"close": self.mtum_close}, index=self.close_dates)
        if symbol == "VLUE":
            return pd.DataFrame({"close": [100.0] * len(self.close_dates)}, index=self.close_dates)
        return pd.DataFrame()


def test_factor_correlations_perfect_correlation():
    dates = pd.date_range("2024-01-02", periods=10, freq="B")
    returns = pd.Series([0.01, -0.02, 0.015, 0.0, 0.03, -0.01, 0.02, -0.015, 0.005, 0.01], index=dates)
    # One extra leading close (the day before `dates[0]`) so `.diff()` produces a real (not
    # NaN-then-filled-to-0) return on `dates[0]` itself once reindexed -- otherwise the first
    # day's return gets zeroed out and the whole series is off by one, understating correlation.
    close_dates = pd.date_range(dates[0] - pd.offsets.BDay(1), periods=11, freq="B")
    mtum_close = [100.0]
    for r in returns:
        mtum_close.append(mtum_close[-1] * (1 + r))
    feed = _FakeFactorFeed(close_dates, mtum_close)

    results = factor_correlations(feed, returns, proxies={"MTUM": "Momentum", "VLUE": "Value", "QUAL": "Quality"})

    by_symbol = {r["symbol"]: r for r in results}
    assert "QUAL" not in by_symbol  # no data -> skipped, not a crash
    assert abs(by_symbol["MTUM"]["correlation"] - 1.0) < 1e-6
    assert by_symbol["VLUE"]["correlation"] is None or abs(by_symbol["VLUE"]["correlation"]) < 1e-9


def test_factor_correlations_empty_returns():
    feed = _FakeFactorFeed(pd.date_range("2024-01-02", periods=1, freq="B"), [100.0])
    assert factor_correlations(feed, pd.Series(dtype=float)) == []
