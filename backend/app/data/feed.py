"""Unified data feed interface. Backtest engine and live engine both consume this,
so swapping Norgate for another source (or backtest for live) never touches strategy code."""

from __future__ import annotations

from datetime import date
from typing import Protocol

import pandas as pd


class DataFeed(Protocol):
    """A source of EOD OHLCV bars and index constituents."""

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        """Returns a DataFrame indexed by date with columns: open, high, low, close, volume."""
        ...

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        """Returns the constituent symbols of an index as of a given date (survivorship-bias-free)."""
        ...


class CompositeFeed:
    """Tries `primary` first (fast, portable), falls back to `fallback` on a cache miss.
    Point the engine at this rather than either feed directly."""

    def __init__(self, primary: DataFeed, fallback: DataFeed) -> None:
        self.primary = primary
        self.fallback = fallback

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        from app.data.cache_feed import CacheMissError

        try:
            bars = self.primary.get_eod_bars(symbol, start, end)
            if not bars.empty:
                return bars
        except CacheMissError:
            pass
        return self.fallback.get_eod_bars(symbol, start, end)

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        from app.data.cache_feed import CacheMissError

        try:
            return self.primary.get_index_constituents(index_symbol, as_of)
        except CacheMissError:
            return self.fallback.get_index_constituents(index_symbol, as_of)
