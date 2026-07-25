"""The strategy interface shared by backtest and live execution.

A strategy is a pure function from data available as of a given date to target portfolio
weights. It must not be able to see any bar dated after `as_of` — the engine enforces this
by only ever handing it data up to and including `as_of`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Protocol

import pandas as pd


@dataclass
class MarketSnapshot:
    """All data a strategy is allowed to see when computing weights for `as_of`."""

    as_of: date
    bars: dict[str, pd.DataFrame]  # symbol -> OHLCV history up to and including as_of


class Strategy(Protocol):
    def on_rebalance(self, snapshot: MarketSnapshot) -> dict[str, float]:
        """Returns target weights {symbol: weight}, computed using only data in `snapshot`."""
        ...
