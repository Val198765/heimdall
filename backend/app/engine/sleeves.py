"""Shared helper: run each of several strategy "sleeves" through the backtest engine and
collect their return series. Used by both the portfolio blend endpoint and the optimizer,
so a sleeve's returns are computed identically in both places."""

from __future__ import annotations

from datetime import date

import pandas as pd

from app.data.feed import DataFeed
from app.engine.backtest import BacktestEngine
from app.engine.runner import CodeStrategy, StrategyRunError, compile_on_rebalance


class SleeveSpec:
    def __init__(self, name: str, code: str, symbols: list[str]) -> None:
        self.name = name
        self.code = code
        self.symbols = symbols


def compute_sleeve_returns(
    sleeves: list[SleeveSpec],
    benchmark_symbol: str,
    start: date,
    end: date,
    feed: DataFeed,
) -> tuple[dict[str, pd.Series], pd.Series]:
    """Returns ({sleeve_name: daily_returns}, benchmark_daily_returns), all aligned to the
    same date index. Raises StrategyRunError (with the offending sleeve's name prefixed)
    on a bad strategy or missing data."""

    engine = BacktestEngine(feed)
    sleeve_returns: dict[str, pd.Series] = {}
    benchmark_returns: pd.Series | None = None

    for sleeve in sleeves:
        try:
            strategy = CodeStrategy(compile_on_rebalance(sleeve.code))
            result = engine.run(strategy, sleeve.symbols, benchmark_symbol, start, end)
        except StrategyRunError as exc:
            raise StrategyRunError(f"[{sleeve.name}] {exc}") from exc
        except Exception as exc:
            raise StrategyRunError(f"[{sleeve.name}] {exc}") from exc

        sleeve_returns[sleeve.name] = result.portfolio_returns
        if benchmark_returns is None:
            benchmark_returns = result.benchmark_returns

    assert benchmark_returns is not None
    return sleeve_returns, benchmark_returns
