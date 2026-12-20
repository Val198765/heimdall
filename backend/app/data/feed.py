"""Lightweight DataFeed protocol/helpers used by the live paper-trading helpers and test
doubles. Production accounting runs use NorgateLiveSource directly."""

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

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        """Returns every symbol that was EVER a constituent of the index (the full historical
        roster) — distinct from `get_index_constituents`, which is point-in-time membership.
        Used to bulk-load bars once for a dynamic universe, before filtering to each day's
        actual membership."""
        ...


def get_eod_bars_bulk(feed: DataFeed, symbols: list[str], start: date, end: date) -> dict[str, pd.DataFrame]:
    """Fetches bars for many symbols in one call when `feed` supports the optional bulk
    extension (e.g. an in-memory test double), falling back to a per-symbol loop otherwise."""
    bulk = getattr(feed, "get_eod_bars_bulk", None)
    if bulk is not None:
        return bulk(symbols, start, end)
    return {s: feed.get_eod_bars(s, start, end) for s in symbols}


def get_constituents_frame(feed: DataFeed, index_symbol: str) -> pd.DataFrame | None:
    """Returns the full date x symbol membership matrix when `feed` supports the optional bulk
    extension, or `None` otherwise — callers should fall back to per-day
    `get_index_constituents` calls in that case."""
    getter = getattr(feed, "get_constituents_frame", None)
    return getter(index_symbol) if getter is not None else None
