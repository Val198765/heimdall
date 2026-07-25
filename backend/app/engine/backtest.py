"""Core backtest loop.

Timing model: a strategy computes target weights using data up to and including the close of
day N (`snapshot.as_of == N`). Execution happens at the close/MOC auction of day N+1 — the
position resulting from a day-N signal is therefore only "live" starting day N+1's close, and
its first realized return is the move from day N+1's close to day N+2's close. This two-day
gap (decide on N, trade on N+1, earn return starting N+1->N+2) is a property of EOD-only data,
enforced here so no strategy can accidentally trade on the same bar it just saw.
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
    weights_history: pd.DataFrame  # index: signal date, columns: symbols
    portfolio_returns: pd.Series  # daily returns of the strategy (alpha layer)
    benchmark_returns: pd.Series  # daily returns of the beta layer
    fills: list[Fill] = field(default_factory=list)


class BacktestEngine:
    def __init__(self, feed: DataFeed) -> None:
        self.feed = feed

    def run(
        self,
        strategy: Strategy,
        universe: list[str],
        benchmark_symbol: str,
        start: date,
        end: date,
    ) -> BacktestResult:
        """Runs `strategy` over [start, end] with daily rebalancing.

        For each trading day N (except the last two, which have no N+2 to realize a return on):
          1. Build a MarketSnapshot from data up to and including close of N.
          2. Ask the strategy for target weights.
          3. Those weights are treated as executed at the close of N+1, so they earn the
             return from N+1's close to N+2's close.
        """
        bars_by_symbol = {s: self.feed.get_eod_bars(s, start, end) for s in universe}
        benchmark_bars = self.feed.get_eod_bars(benchmark_symbol, start, end)

        trading_days = sorted(benchmark_bars.index)
        if len(trading_days) < 3:
            raise ValueError("Not enough trading days in range to run a backtest.")

        weights_rows: dict[pd.Timestamp, dict[str, float]] = {}
        portfolio_returns: dict[pd.Timestamp, float] = {}

        for i, signal_day in enumerate(trading_days[:-2]):
            execute_day = trading_days[i + 1]
            realize_day = trading_days[i + 2]

            snapshot = MarketSnapshot(
                as_of=signal_day.date(),
                bars={s: df.loc[:signal_day] for s, df in bars_by_symbol.items()},
            )
            weights = strategy.on_rebalance(snapshot)
            weights_rows[signal_day] = weights

            day_return = 0.0
            for symbol, weight in weights.items():
                prices = bars_by_symbol[symbol]
                if execute_day not in prices.index or realize_day not in prices.index:
                    continue
                symbol_return = prices.loc[realize_day, "close"] / prices.loc[execute_day, "close"] - 1
                day_return += weight * symbol_return

            portfolio_returns[realize_day] = day_return

        benchmark_returns = benchmark_bars["close"].pct_change().reindex(portfolio_returns.keys())

        return BacktestResult(
            weights_history=pd.DataFrame(weights_rows).T,
            portfolio_returns=pd.Series(portfolio_returns).sort_index(),
            benchmark_returns=benchmark_returns.sort_index(),
        )
