from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.live.ex_ante_risk import LOOKBACK_WINDOWS, compute_ex_ante_risk


class RandomReturnsFeed:
    """Real (correlated, nonzero-variance) synthetic daily returns -- unlike the shared
    `FakeFeed` (deterministic/flat prices, zero variance by construction), which would make
    every risk figure here trivially zero and never actually exercise the covariance math."""

    def __init__(self, symbols: list[str], n_days: int = 400, seed: int = 11):
        rng = np.random.default_rng(seed)
        dates = pd.bdate_range(end=date.today(), periods=n_days)
        # A shared market factor plus idiosyncratic noise -- gives nonzero, plausible
        # correlation/beta rather than independent noise for every symbol.
        market = rng.normal(scale=0.01, size=n_days)
        self._closes: dict[str, pd.Series] = {}
        for i, s in enumerate(symbols):
            idio = rng.normal(scale=0.008, size=n_days)
            daily_returns = 0.5 * market + idio + (i * 0.0001)
            close = 100.0 * (1 + daily_returns).cumprod()
            self._closes[s] = pd.Series(close, index=dates)

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        if symbol not in self._closes:
            return pd.DataFrame()
        close = self._closes[symbol]
        mask = (close.index.date >= start) & (close.index.date <= end)
        sliced = close[mask]
        return pd.DataFrame(
            {"open": sliced, "high": sliced, "low": sliced, "close": sliced, "volume": 1000.0}
        )


def test_compute_ex_ante_risk_returns_one_entry_per_available_window():
    feed = RandomReturnsFeed(["AAA", "BBB", "SPY"])
    metrics = compute_ex_ante_risk(
        {"AAA": 0.6, "BBB": 0.4}, "SPY", feed, date.today(),
    )
    assert {m.window for m in metrics} == set(LOOKBACK_WINDOWS)
    for m in metrics:
        assert m.forecast_volatility_annualized > 0
        assert m.forecast_var_95 > 0
        assert m.forecast_cvar_95 > m.forecast_var_95  # CVaR always exceeds VaR at the same confidence
        assert m.forecast_beta is not None


def test_compute_ex_ante_risk_skips_windows_with_insufficient_history():
    # A single day of price history -> zero return observations after pct_change -- every
    # window should be skipped rather than raising (covariance needs at least 2 observations).
    feed = RandomReturnsFeed(["AAA", "SPY"], n_days=1)
    metrics = compute_ex_ante_risk({"AAA": 1.0}, "SPY", feed, date.today())
    assert metrics == []


def test_compute_ex_ante_risk_uses_whatever_history_is_available_below_a_full_window():
    # 14 trading days is less than the 1M (21-day) window's nominal length, but still >= 2
    # observations -- the window should compute using all 14 rather than being skipped.
    feed = RandomReturnsFeed(["AAA", "SPY"], n_days=15)
    metrics = compute_ex_ante_risk({"AAA": 1.0}, "SPY", feed, date.today())
    one_month = next(m for m in metrics if m.window == "1M")
    assert one_month.observations == 14


def test_compute_ex_ante_risk_matches_full_investment_in_benchmark_only():
    # An all-benchmark portfolio should show ~zero tracking error against itself and a beta
    # very close to 1.0 -- a sanity check on the active-weights/beta wiring, not just "runs".
    feed = RandomReturnsFeed(["AAA", "SPY"])
    metrics = compute_ex_ante_risk({"SPY": 1.0}, "SPY", feed, date.today())
    one_year = next(m for m in metrics if m.window == "1Y")
    assert one_year.forecast_tracking_error_annualized == pytest.approx(0.0, abs=1e-6)
    assert one_year.forecast_beta == pytest.approx(1.0, abs=1e-6)
