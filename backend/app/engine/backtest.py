"""Core backtest loop.

Timing model: a strategy computes target weights using data up to and including the close of
day N (`snapshot.as_of == N`). Execution happens at the close/MOC auction of day N+1. This gap
is not configurable per-strategy — it's a property of EOD-only data, enforced here so no
strategy can accidentally trade on the same bar it just saw.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from app.data.feed import DataFeed
from app.engine.strategy import MarketSnapshot, Strategy


@dataclass
class Fill:
    trade_date: date
    symbol: str
    weight: float
    price: float


@dataclass
class BacktestResult:
    weights_history: pd.DataFrame  # index: rebalance date, columns: symbols
    portfolio_returns: pd.Series  # daily returns of the strategy (alpha layer)
    benchmark_returns: pd.Series  # daily returns of the beta layer
    fills: list[Fill] = field(default_factory=list)


class BacktestEngine:
    def __init__(self, feed: DataFeed, trading_calendar: list[date]) -> None:
        self.feed = feed
        self.trading_calendar = sorted(trading_calendar)

    def run(
        self,
        strategy: Strategy,
        universe: list[str],
        benchmark_symbol: str,
        start: date,
        end: date,
        rebalance_dates: list[date] | None = None,
    ) -> BacktestResult:
        """Runs `strategy` over [start, end].

        For each rebalance date N in rebalance_dates (defaults to every trading day):
          1. Build a MarketSnapshot from data up to and including close of N.
          2. Ask the strategy for target weights.
          3. Apply those weights at the close of the NEXT trading day (N+1), not N.
        """
        raise NotImplementedError(
            "Backtest loop not yet implemented — wire up bar loading via self.feed, "
            "the N -> N+1 execution shift, and return accumulation here."
        )
