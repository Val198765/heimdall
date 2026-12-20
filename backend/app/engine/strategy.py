"""The strategy interface shared by backtest and live execution.

A strategy is a pure function from data available as of a given date to target portfolio
weights. It must not be able to see any bar dated after `as_of` — the engine enforces this
by only ever handing it data up to and including `as_of`.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Protocol

import numpy as np
import pandas as pd


@dataclass
class MarketSnapshot:
    """All data a strategy is allowed to see when computing weights for `as_of`."""

    as_of: date
    # symbol -> OHLCV history up to and including as_of. Usually a plain dict; may be a
    # `LazyBars` that slices on first access -- either way it's read-only Mapping access from a
    # strategy's point of view (`.keys()`, `.values()`, `[symbol]`, `in`, `len()`).
    bars: Mapping[str, pd.DataFrame]


class Strategy(Protocol):
    def on_rebalance(self, snapshot: MarketSnapshot) -> dict[str, float]:
        """Returns target weights {symbol: weight}, computed using only data in `snapshot`."""
        ...


def precompute_slice_positions(
    bars_by_symbol: dict[str, pd.DataFrame], days: list[pd.Timestamp]
) -> dict[str, "pd.Index | object"]:
    """One vectorized `searchsorted` per symbol, instead of one pandas `.loc[:day]` label
    lookup per symbol *per day*. `.loc[:day]` label-based slicing re-does index engine
    construction, monotonicity checks, and a binary search on every call — with a 500-symbol
    universe over a year of daily rebalances that's ~125,000 of those calls, and profiling
    showed it as the dominant cost of a dynamic-universe backtest (see ROADMAP.md). Position
    lookup for all `days` against one symbol's index is a single call here instead."""
    days_index = pd.DatetimeIndex(days)
    return {
        s: (df.index.searchsorted(days_index, side="right") if not df.empty else None)
        for s, df in bars_by_symbol.items()
    }


def precompute_members_by_day(
    membership_frame: pd.DataFrame, days: list[pd.Timestamp]
) -> dict[pd.Timestamp, list[str]]:
    """Point-in-time constituents for each `day`, computed once from the membership matrix as a
    numpy bool scan + positional column mapping instead of one `.loc[day]` + `row.items()` pass
    per day (O(days x symbols) pandas row-object churn -> one matrix read + per-day numpy
    `flatnonzero`). A day absent from the matrix index maps to `[]`, matching the per-day
    lookup's fallback. The returned dict is a snapshot of the matrix at call time -- it is
    invariant over a single backtest, since the matrix is fully loaded up front."""
    if membership_frame is None or membership_frame.empty:
        return {}
    columns = list(membership_frame.columns)
    matrix = (membership_frame.to_numpy() == 1)
    index = pd.DatetimeIndex(pd.to_datetime(membership_frame.index).normalize())
    by_day: dict[pd.Timestamp, list[str]] = {}
    for d in days:
        day = pd.Timestamp(d).normalize()
        # Point-in-time lookup: carry the latest known membership row at or before `day`
        # (same semantics as feed.get_index_constituents), rather than returning [] whenever
        # the membership matrix has no row exactly on a trading day.
        pos = int(index.searchsorted(day, side="right")) - 1
        by_day[d] = [] if pos < 0 else [columns[j] for j in np.flatnonzero(matrix[pos])]
    return by_day


def _fast_row_slice(df: pd.DataFrame, n: int) -> pd.DataFrame:
    """`df.iloc[:n]`, but ~40% faster per call (measured: 11.3us -> 6.7us/call on a 7-column,
    10,080-row frame) by skipping `.iloc`'s generic-indexer dispatch and `__finalize__`'s
    metadata-propagation pass, neither of which do anything useful here (these bars frames carry
    no `.attrs`/custom subclass to propagate). Matters because a wide-universe/whole_shares
    backtest calls this once per symbol per rebalance day -- e.g. a 40-year daily-rebalance run
    over 80 symbols is ~800k calls, and profiling showed this construction cost (not the
    strategy's own math) as the dominant wall-clock cost of that run (~90% in one measured case).

    Uses `DataFrame._mgr`/`_from_mgr` (pandas-internal, not public API) -- confirmed via
    `pandas.core.generic.NDFrame._slice`'s source that `.iloc[:n]` itself bottoms out in exactly
    these two calls (plus `_constructor_from_mgr`'s subclass-dispatch checks and
    `__finalize__`'s `.attrs`-propagation pass, both no-ops for these bars frames -- confirmed
    behaviorally identical via `.equals()` in `tests/test_strategy.py`). `pyproject.toml` pins
    `pandas==2.3.3` exactly (not a range), so these calls only change on a deliberate, tested
    version bump. The `except` below is a narrower safety net than "any pandas upgrade" -- since
    `.iloc` itself shares `_from_mgr`, a removal would break both paths identically -- but it
    still catches e.g. a future signature change to this exact call shape that
    `_constructor_from_mgr`'s wrapper absorbs but this direct call doesn't."""
    try:
        sliced_mgr = df._mgr.get_slice(slice(0, n), axis=1)
        return df._constructor._from_mgr(sliced_mgr, axes=sliced_mgr.axes)
    except AttributeError:
        return df.iloc[:n]


def slice_bars_up_to(
    bars_by_symbol: dict[str, pd.DataFrame],
    slice_positions: dict[str, "pd.Index | object"],
    symbol: str,
    day_index: int,
) -> pd.DataFrame:
    """Equivalent to `bars_by_symbol[symbol].loc[:day]` (all rows up to and including the day
    at `day_index` in the `days` list `slice_positions` was built from) but via a fast
    positional slice instead of a label-based lookup -- see `_fast_row_slice` for why this isn't
    literally `.iloc[:n]` anymore."""
    df = bars_by_symbol[symbol]
    positions = slice_positions.get(symbol)
    if positions is None:
        return df  # already empty -- `.loc[:day]` on an empty index is also just empty
    return _fast_row_slice(df, positions[day_index])


class LazyBars(Mapping[str, pd.DataFrame]):
    """A `snapshot.bars`-shaped mapping that slices a symbol's history only the first time it's
    actually accessed, instead of eagerly slicing every active symbol's DataFrame up front.

    Many strategies only read `list(snapshot.bars.keys())` (e.g. an equal-weight or
    index-tracking formula) or touch a handful of names out of a large universe, not every
    symbol every day -- eager slicing did that (non-trivial, per DataFrame-construction) work
    `n_days x n_active_symbols` times regardless of whether the strategy ever looked. This
    still enforces the same no-lookahead bound (`slice_bars_up_to` for this day), just lazily.
    """

    def __init__(
        self,
        symbols: list[str],
        bars_by_symbol: dict[str, pd.DataFrame],
        slice_positions: dict[str, object],
        day_index: int,
    ) -> None:
        self._symbols = symbols
        self._bars_by_symbol = bars_by_symbol
        self._slice_positions = slice_positions
        self._day_index = day_index
        self._cache: dict[str, pd.DataFrame] = {}

    def __getitem__(self, symbol: str) -> pd.DataFrame:
        if symbol not in self._cache:
            if symbol not in self._bars_by_symbol:
                raise KeyError(symbol)
            self._cache[symbol] = slice_bars_up_to(
                self._bars_by_symbol, self._slice_positions, symbol, self._day_index
            )
        return self._cache[symbol]

    def __iter__(self) -> Iterator[str]:
        return iter(self._symbols)

    def __len__(self) -> int:
        return len(self._symbols)

    def __contains__(self, symbol: object) -> bool:
        # `Mapping`'s default `__contains__` falls back to `__getitem__`, which only checks
        # `_bars_by_symbol` (the FULL historical roster) -- that would silently let `symbol in
        # snapshot.bars` see a name that isn't actually eligible/active today (e.g. one that's
        # left the index and isn't in `_symbols`), even though `.keys()`/iteration correctly
        # restrict to `_symbols`. Override so `in` respects the same restriction as everything
        # else -- this is exactly the check a membership-aware strategy relies on.
        return symbol in self._symbols
