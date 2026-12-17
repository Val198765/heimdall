"""Accounting performance/benchmark/monthly analytics tests."""

from __future__ import annotations

import numpy as np
import pandas as pd

from app.accounting.performance import (
    build_benchmark_payload,
    compute_benchmark_comparison,
    compute_return_metrics,
    monthly_returns_frame,
    ytd_from_monthly,
)
from app.data.norgate_live_source import NorgateLiveSource


def test_compute_return_metrics_and_monthly_returns():
    dates = pd.bdate_range("2025-01-02", "2025-03-31")
    rng = np.random.default_rng(7)
    returns = pd.Series(rng.normal(0.0004, 0.006, len(dates)), index=dates)
    metrics = compute_return_metrics(returns)
    assert metrics["trading_days"] == len(dates)
    assert metrics["total_return"] is not None
    assert metrics["annualized_return"] is not None
    assert metrics["annualized_vol"] is not None and metrics["annualized_vol"] > 0
    assert metrics["sharpe"] is not None
    assert metrics["max_drawdown"] is not None and metrics["max_drawdown"] <= 0
    assert metrics["positive_day_rate"] is not None
    assert "omega" in metrics and "historical_var_95" in metrics

    monthly = monthly_returns_frame(returns)
    assert list(monthly.index) == [2025]
    assert list(monthly.columns) == list(range(1, 13))
    # Compounding the three monthly returns reproduces total return.
    compounded = float((1.0 + monthly.loc[2025].dropna()).prod() - 1.0)
    assert abs(compounded - metrics["total_return"]) < 1e-10
    ytd = ytd_from_monthly(monthly)
    assert abs(float(ytd.loc[2025]) - metrics["total_return"]) < 1e-10


def test_build_benchmark_payload_aligns_series_and_computes_comparison():
    dates = pd.bdate_range("2025-01-02", periods=8)
    portfolio_returns = pd.Series([0.0, 0.01, -0.005, 0.008, 0.002, -0.003, 0.006, 0.001], index=dates)
    portfolio_nav = 100_000.0 * (1.0 + portfolio_returns).cumprod()
    # Benchmark only has a subset of dates; alignment should forward-fill onto portfolio dates.
    bm_dates = dates[[0, 2, 4, 5, 7]]
    bm_closes = [1000.0, 1010.0, 1008.0, 1015.0, 1020.0]
    bm_bars = pd.DataFrame({"close": bm_closes}, index=bm_dates)
    payload = build_benchmark_payload(
        portfolio_nav=portfolio_nav,
        portfolio_returns=portfolio_returns,
        benchmark_bars=bm_bars,
        symbol="$IDXTR",
        name="Synthetic Index (total return index)",
        kind="total_return_index",
    )
    assert payload["symbol"] == "$IDXTR"
    assert len(payload["nav"]) == len(dates)
    assert payload["nav"][0]["nav"] == portfolio_nav.iloc[0]
    assert payload["metrics"]["total_return"] is not None
    assert "information_ratio" in payload["comparison"]
    assert "tracking_error" in payload["comparison"]
    assert "beta" in payload["comparison"]


def test_compute_benchmark_comparison_handles_identical_series():
    dates = pd.bdate_range("2025-01-02", periods=10)
    r = pd.Series(np.linspace(-0.005, 0.006, 10), index=dates)
    comp = compute_benchmark_comparison(r, r)
    assert comp["tracking_error"] is not None
    assert abs(comp["tracking_error"]) < 1e-12
    assert comp["information_ratio"] is None  # zero active std -> undefined, not an error


def test_norgate_index_benchmark_prefers_plain_total_return_series(monkeypatch):
    src = NorgateLiveSource(max_workers=1)
    symbols = ["$SPTSX60.ca", "$SPTSX60EW.ca", "$SPTSX60EWTR.ca", "$SPTSX60TR.ca", "RY.ca"]
    monkeypatch.setattr(src, "watchlist_symbols", lambda name: symbols)
    meta = src.index_benchmark("S&P TSX 60")
    assert meta == {
        "symbol": "$SPTSX60TR.ca",
        "name": "S&P TSX 60 (total return index)",
        "kind": "total_return_index",
    }
    monkeypatch.setattr(src, "watchlist_symbols", lambda name: ["$SPTSX60EW.ca", "$SPTSX60.ca", "RY.ca"])
    meta_price = src.index_benchmark("S&P TSX 60")
    assert meta_price["symbol"] == "$SPTSX60.ca"
    assert meta_price["kind"] == "price_index"
    monkeypatch.setattr(src, "watchlist_symbols", lambda name: ["RY.ca", "BMO.ca"])
    assert src.index_benchmark("S&P TSX 60") is None
