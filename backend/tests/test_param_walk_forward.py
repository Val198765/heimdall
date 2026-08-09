from datetime import date

import pandas as pd
import pytest

from app.analytics.param_walk_forward import param_grid_walk_forward
from app.engine.runner import StrategyRunError


class _TwoSymbolFeed:
    """AAA appreciates steadily, BBB is flat -- deterministic enough that a strategy choosing
    between the two via a declared PARAM_GRID should always prefer AAA in-sample."""

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        dates = pd.date_range(start, end, freq="B")
        if symbol == "AAA":
            close = [100.0 * (1.002**i) for i in range(len(dates))]
        else:
            close = [100.0] * len(dates)
        return pd.DataFrame({"close": close}, index=dates)

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        return []

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        return []


_PICK_ONE_CODE = """
PARAMS = {"WEIGHT_ON": 0}
PARAM_GRID = {"WEIGHT_ON": [0, 1]}

def on_rebalance(snapshot):
    symbols = ["AAA", "BBB"]
    chosen = symbols[PARAMS["WEIGHT_ON"]]
    return {chosen: 1.0}
"""

_NO_GRID_CODE = """
def on_rebalance(snapshot):
    return {"AAA": 1.0}
"""


def test_param_grid_walk_forward_requires_a_declared_param_grid():
    feed = _TwoSymbolFeed()
    with pytest.raises(StrategyRunError, match="PARAM_GRID"):
        param_grid_walk_forward(
            _NO_GRID_CODE, feed, "AAA", date(2024, 1, 1), date(2024, 6, 1),
            train_window_days=20, test_window_days=10, symbols=["AAA", "BBB"],
        )


def test_param_grid_walk_forward_always_picks_the_appreciating_symbol():
    feed = _TwoSymbolFeed()
    result = param_grid_walk_forward(
        _PICK_ONE_CODE, feed, "AAA", date(2024, 1, 1), date(2024, 6, 1),
        train_window_days=20, test_window_days=10, symbols=["AAA", "BBB"],
    )

    assert result.param_grid == {"WEIGHT_ON": [0, 1]}
    assert len(result.segments) > 0
    # AAA strictly appreciates every day -- every window's in-sample Sharpe should favor it.
    for seg in result.segments:
        assert seg.params == {"WEIGHT_ON": 0}
        assert seg.in_sample_sharpe is not None


def test_param_grid_walk_forward_segments_are_non_overlapping_and_march_forward():
    feed = _TwoSymbolFeed()
    result = param_grid_walk_forward(
        _PICK_ONE_CODE, feed, "AAA", date(2024, 1, 1), date(2024, 8, 1),
        train_window_days=20, test_window_days=10, symbols=["AAA", "BBB"],
    )

    for i, seg in enumerate(result.segments):
        assert seg.train_end < seg.test_start
        if i > 0:
            assert seg.test_start > result.segments[i - 1].test_end

    first_test_start = pd.Timestamp(result.segments[0].test_start)
    assert (result.out_of_sample_returns.index >= first_test_start).all()


def test_param_grid_walk_forward_out_of_sample_returns_match_aaa_when_always_chosen():
    # Since WEIGHT_ON=0 (AAA) is chosen every window, the concatenated out-of-sample series
    # should be identical to just running the strategy with that fixed param over the whole span
    # -- a direct check that slicing the once-computed full-span return series per window is
    # equivalent to (not just plausible instead of) re-running per window.
    feed = _TwoSymbolFeed()
    result = param_grid_walk_forward(
        _PICK_ONE_CODE, feed, "AAA", date(2024, 1, 1), date(2024, 6, 1),
        train_window_days=20, test_window_days=10, symbols=["AAA", "BBB"],
    )

    aaa_bars = feed.get_eod_bars("AAA", date(2024, 1, 1), date(2024, 6, 1))
    aaa_returns = aaa_bars["close"].pct_change()
    expected = aaa_returns.reindex(result.out_of_sample_returns.index)
    pd.testing.assert_series_equal(
        result.out_of_sample_returns, expected, check_names=False, atol=1e-9
    )
