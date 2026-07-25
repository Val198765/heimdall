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
