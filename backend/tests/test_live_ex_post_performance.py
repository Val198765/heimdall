from datetime import date

import pandas as pd
import pytest

from app.core.nav_history_store import NavSnapshot
from app.live.ex_post_performance import compute_ex_post_performance


class FakeBenchmarkFeed:
    """Deterministic SPY-like series covering 2026-01-05 through 2026-01-09 (a full business
    week), flat +0.5%/day -- enough to exercise the return/alignment math without needing real
    market data."""

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        if symbol != "SPY":
            return pd.DataFrame()
        dates = pd.bdate_range("2026-01-05", "2026-01-09")
        close = [100.0 * (1.005**i) for i in range(len(dates))]
        return pd.DataFrame({"close": close}, index=dates)


def _history(*pairs: tuple[str, float]) -> list[NavSnapshot]:
    return [NavSnapshot(date=d, net_liquidation=nav, total_cash_value=0.0) for d, nav in pairs]


def test_too_little_history_reports_a_clear_error_without_crashing():
    history = _history(("2026-01-05", 100_000.0), ("2026-01-06", 100_500.0))
    result = compute_ex_post_performance(history, "SPY", FakeBenchmarkFeed())
    assert result.ok is False
    assert "2026-01-05" in result.error
    assert result.n_days == 2


def test_no_history_at_all():
    result = compute_ex_post_performance([], "SPY", FakeBenchmarkFeed())
    assert result.ok is False
    assert result.tracking_since is None


def test_computes_series_and_metrics_with_enough_overlapping_history():
    history = _history(
        ("2026-01-05", 100_000.0),
        ("2026-01-06", 101_000.0),
        ("2026-01-07", 101_500.0),
        ("2026-01-08", 100_800.0),
        ("2026-01-09", 102_000.0),
    )
    result = compute_ex_post_performance(history, "SPY", FakeBenchmarkFeed())

    assert result.ok is True, result.error
    assert result.tracking_since == "2026-01-05"
    assert result.n_days == 5
    assert len(result.series) == 4  # 5 NAV points -> 4 daily returns
    assert result.metrics is not None
    # First cumulative return: (101,000 / 100,000) - 1 = 1%
    assert result.series[0].portfolio_cum_return == pytest.approx(0.01)


def test_unknown_benchmark_reports_an_error():
    history = _history(("2026-01-05", 100_000.0), ("2026-01-06", 101_000.0), ("2026-01-07", 101_500.0))
    result = compute_ex_post_performance(history, "NOTASYMBOL", FakeBenchmarkFeed())
    assert result.ok is False
    assert "NOTASYMBOL" in result.error
