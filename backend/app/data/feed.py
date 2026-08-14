"""Unified data feed interface. Backtest engine and live engine both consume this,
so swapping Norgate for another source (or backtest for live) never touches strategy code."""

from __future__ import annotations

from datetime import date
from typing import Protocol

import pandas as pd

from app.data.symbol_validation import validate_index, validate_symbol


class DataFeed(Protocol):
    """A source of EOD OHLCV bars and index constituents."""

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        """Returns a DataFrame indexed by date with columns: open, high, low, close, volume."""
        ...

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        """Returns the constituent symbols of an index as of a given date (survivorship-bias-free)."""
        ...

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        """Returns every symbol that was EVER a constituent of the index (the full historical
        roster) — distinct from `get_index_constituents`, which is point-in-time membership.
        Used to bulk-load bars once for a dynamic universe, before filtering to each day's
        actual membership."""
        ...


def get_eod_bars_bulk(feed: DataFeed, symbols: list[str], start: date, end: date) -> dict[str, pd.DataFrame]:
    """Fetches bars for many symbols in one call when `feed` supports the optional bulk
    extension (currently `DuckDBFeed` — one SQL scan instead of N file opens/IPC round-trips),
    falling back to a per-symbol loop otherwise. Callers (BacktestEngine, runner) should use
    this instead of looping `get_eod_bars` themselves."""
    bulk = getattr(feed, "get_eod_bars_bulk", None)
    if bulk is not None:
        return bulk(symbols, start, end)
    return {s: feed.get_eod_bars(s, start, end) for s in symbols}


def get_constituents_frame(feed: DataFeed, index_symbol: str) -> pd.DataFrame | None:
    """Returns the full date x symbol membership matrix in one call when `feed` supports the
    optional bulk extension (currently `DuckDBFeed`/`CachedFeed`), or `None` when it doesn't
    (e.g. live `NorgateFeed`, which has no cheap bulk membership call) — callers should fall
    back to per-day `get_index_constituents` calls in that case."""
    getter = getattr(feed, "get_constituents_frame", None)
    return getter(index_symbol) if getter is not None else None


class CompositeFeed:
    """Tries `primary` first (fast, portable), falls back to `fallback` on a cache miss.
    Point the engine at this rather than either feed directly."""

    def __init__(self, primary: DataFeed, fallback: DataFeed) -> None:
        self.primary = primary
        self.fallback = fallback

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        from app.data.cache_feed import CacheMissError

        symbol = validate_symbol(symbol)
        try:
            bars = self.primary.get_eod_bars(symbol, start, end)
            if not bars.empty:
                return bars
        except CacheMissError:
            pass
        return self.fallback.get_eod_bars(symbol, start, end)

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        from app.data.cache_feed import CacheMissError

        index_symbol = validate_index(index_symbol)
        try:
            return self.primary.get_index_constituents(index_symbol, as_of)
        except CacheMissError:
            return self.fallback.get_index_constituents(index_symbol, as_of)

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        from app.data.cache_feed import CacheMissError

        index_symbol = validate_index(index_symbol)
        try:
            return self.primary.get_universe_symbols(index_symbol)
        except CacheMissError:
            return self.fallback.get_universe_symbols(index_symbol)

    def get_eod_bars_bulk(self, symbols: list[str], start: date, end: date) -> dict[str, pd.DataFrame]:
        """Bulk path: ask `primary` for everything it has in one shot, then fill in any
        symbols it came back without (cache miss) one at a time from `fallback`.

        A single stale/delisted symbol with an empty cached row (common in a point-in-time
        index roster -- a name that left the index years ago) shouldn't take down a fetch for
        the other few hundred symbols just because the live fallback happens to be unreachable
        right now. `NorgateUnavailableError` specifically (not a bare `except Exception`, which
        would also hide real bugs) is caught per-symbol and left as the empty frame `primary`
        already returned -- the same "no data for this one" shape callers already handle
        (`BacktestEngine` simply sees a short/empty history for that symbol and skips it in
        `on_rebalance`), instead of the whole multi-hundred-name backtest/live-preview erroring
        out over one straggler."""
        from app.data.norgate_feed import NorgateUnavailableError

        symbols = [validate_symbol(s) for s in symbols]
        primary_bulk = get_eod_bars_bulk(self.primary, symbols, start, end)
        missing = [s for s in symbols if s not in primary_bulk or primary_bulk[s].empty]
        if not missing:
            return primary_bulk
        for s in missing:
            try:
                primary_bulk[s] = self.fallback.get_eod_bars(s, start, end)
            except NorgateUnavailableError:
                primary_bulk[s] = primary_bulk.get(s, pd.DataFrame())
        return primary_bulk

    def get_constituents_frame(self, index_symbol: str) -> pd.DataFrame | None:
        """`None` propagates to callers as "no bulk membership available, fall back to
        per-day calls" — there's no meaningful fallback-feed equivalent of a bulk frame."""
        index_symbol = validate_index(index_symbol)
        return get_constituents_frame(self.primary, index_symbol)
