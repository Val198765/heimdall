"""Coverage for `engine/strategy.py`'s slicing helpers -- previously exercised only indirectly
through backtest-level tests. Added alongside `_fast_row_slice`'s pandas-internals fast path
(see its docstring) to pin down that it stays byte-identical to plain `.iloc[:n]` slicing."""

import numpy as np
import pandas as pd
import pytest

from app.engine.strategy import (
    LazyBars,
    _fast_row_slice,
    precompute_slice_positions,
    slice_bars_up_to,
)


def _sample_frame(n: int = 20) -> pd.DataFrame:
    idx = pd.bdate_range("2024-01-01", periods=n)
    return pd.DataFrame({"close": np.arange(n, dtype=float), "volume": np.arange(n, dtype=float) * 10}, index=idx)


@pytest.mark.parametrize("n_rows", [0, 1, 5, 19, 20])
def test_fast_row_slice_matches_plain_iloc(n_rows):
    df = _sample_frame()
    fast = _fast_row_slice(df, n_rows)
    plain = df.iloc[:n_rows]
    assert fast.equals(plain)
    assert isinstance(fast, pd.DataFrame)


def test_fast_row_slice_falls_back_when_internals_missing(monkeypatch):
    """`.iloc[:n]` itself bottoms out in `DataFrame._from_mgr` (confirmed by reading
    `NDFrame._slice`'s source -- see `_fast_row_slice`'s docstring), so a future pandas version
    that removes it entirely would break both paths identically, not just this one -- there's no
    way to simulate that narrower case without also breaking `.iloc`. What this fallback *can*
    protect against is this call's own exact shape breaking (e.g. a signature change to
    `_constructor._from_mgr` specifically) while the wrapped path `.iloc` actually uses
    (`_constructor_from_mgr`, which calls `DataFrame._from_mgr` directly rather than through
    `df._constructor`) keeps working -- simulated here by breaking only `df._constructor`."""
    df = _sample_frame()

    class _NoFromMgr:
        pass  # deliberately missing `_from_mgr`

    monkeypatch.setattr(type(df), "_constructor", property(lambda self: _NoFromMgr))
    result = _fast_row_slice(df, 5)
    assert result.equals(_sample_frame().iloc[:5])


def test_slice_bars_up_to_matches_loc_slicing():
    bars_by_symbol = {"AAA": _sample_frame(), "BBB": _sample_frame()}
    days = list(bars_by_symbol["AAA"].index)
    positions = precompute_slice_positions(bars_by_symbol, days)

    for day_index, day in enumerate(days):
        expected = bars_by_symbol["AAA"].loc[:day]
        got = slice_bars_up_to(bars_by_symbol, positions, "AAA", day_index)
        assert got.equals(expected)


def test_slice_bars_up_to_empty_symbol_returns_empty_frame():
    empty = pd.DataFrame(columns=["close"])
    bars_by_symbol = {"AAA": empty}
    positions = precompute_slice_positions(bars_by_symbol, [pd.Timestamp("2024-01-02")])
    result = slice_bars_up_to(bars_by_symbol, positions, "AAA", 0)
    assert result.empty


def test_lazy_bars_caches_per_symbol_and_matches_eager_slicing():
    bars_by_symbol = {"AAA": _sample_frame(), "BBB": _sample_frame()}
    days = list(bars_by_symbol["AAA"].index)
    positions = precompute_slice_positions(bars_by_symbol, days)
    day_index = 10

    lazy = LazyBars(["AAA", "BBB"], bars_by_symbol, positions, day_index)
    expected = slice_bars_up_to(bars_by_symbol, positions, "AAA", day_index)
    got = lazy["AAA"]
    assert got.equals(expected)
    # Second access returns the exact same cached object, not a re-slice.
    assert lazy["AAA"] is got

    with pytest.raises(KeyError):
        lazy["ZZZ"]
