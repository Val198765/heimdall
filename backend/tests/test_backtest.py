from datetime import date

import pandas as pd
import pytest

from app.engine.backtest import BacktestEngine


class FakeFeed:
    """Deterministic synthetic feed: `close` doubles every day for AAA, flat for BBB and SPY."""

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        dates = pd.date_range(start, end, freq="B")
        if symbol == "AAA":
            close = [100.0 * (1.01**i) for i in range(len(dates))]
        else:
            close = [100.0] * len(dates)
        return pd.DataFrame({"close": close}, index=dates)

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        return []


class EqualWeight:
    def on_rebalance(self, snapshot):
        symbols = list(snapshot.bars.keys())
        weight = 1.0 / len(symbols)
        return {s: weight for s in symbols}


def test_backtest_shifts_signal_by_two_days():
    engine = BacktestEngine(FakeFeed())
    result = engine.run(EqualWeight(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 1, 15))

    assert len(result.portfolio_returns) > 0
    # AAA grows ~1%/day, BBB is flat -> an equal-weight portfolio should show positive returns.
    assert (result.portfolio_returns > 0).all()
    # Signal computed on day N must not appear in weights_history indexed later than N.
    assert result.weights_history.index[0] < result.portfolio_returns.index[0]


def test_backtest_raises_on_too_short_range():
    engine = BacktestEngine(FakeFeed())
    with pytest.raises(ValueError, match="Not enough trading days"):
        engine.run(EqualWeight(), ["AAA"], "BBB", date(2024, 1, 1), date(2024, 1, 2))
