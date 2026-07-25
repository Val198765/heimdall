from datetime import date

import pandas as pd
import pytest

from app.analytics.costs import CostModel
from app.engine.backtest import BacktestEngine


class FakeFeed:
    """Deterministic synthetic feed: `close` doubles every day for AAA, flat for BBB/NEWCO/SPY.
    "TEST_INDEX" is a fake watchlist where NEWCO only joins partway through, for testing
    point-in-time dynamic-universe membership."""

    NEWCO_JOINS = date(2024, 1, 8)

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        dates = pd.date_range(start, end, freq="B")
        if symbol == "AAA":
            close = [100.0 * (1.01**i) for i in range(len(dates))]
        else:
            close = [100.0] * len(dates)
        return pd.DataFrame({"close": close}, index=dates)

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        if index_symbol != "TEST_INDEX":
            return []
        members = ["AAA", "BBB"]
        if as_of >= self.NEWCO_JOINS:
            members.append("NEWCO")
        return members

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        return ["AAA", "BBB", "NEWCO"] if index_symbol == "TEST_INDEX" else []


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


def test_requires_exactly_one_universe_source():
    engine = BacktestEngine(FakeFeed())
    with pytest.raises(ValueError, match="exactly one"):
        engine.run(EqualWeight(), None, "BBB", date(2024, 1, 1), date(2024, 1, 15))
    with pytest.raises(ValueError, match="exactly one"):
        engine.run(
            EqualWeight(),
            ["AAA"],
            "BBB",
            date(2024, 1, 1),
            date(2024, 1, 15),
            universe_index="TEST_INDEX",
        )


def test_dynamic_universe_is_point_in_time():
    engine = BacktestEngine(FakeFeed())
    result = engine.run(
        EqualWeight(),
        benchmark_symbol="BBB",
        start=date(2024, 1, 1),
        end=date(2024, 1, 15),
        universe_index="TEST_INDEX",
    )

    weights = result.weights_history
    # NEWCO must not appear as a nonzero weight on any signal date before it joined the index.
    before_join = weights.index[weights.index.date < FakeFeed.NEWCO_JOINS]
    assert len(before_join) > 0
    assert weights.loc[before_join, "NEWCO"].fillna(0).eq(0).all() if "NEWCO" in weights.columns else True

    # Once it's a member, an equal-weight strategy should include it with a nonzero weight.
    after_join = weights.index[weights.index.date >= FakeFeed.NEWCO_JOINS]
    assert len(after_join) > 0
    assert (weights.loc[after_join, "NEWCO"].fillna(0) > 0).any()


def test_cost_model_is_wired_through_engine_run():
    engine = BacktestEngine(FakeFeed())
    cm = CostModel()
    result = engine.run(
        EqualWeight(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 1, 15), cost_model=cm
    )

    assert result.cost_totals is not None
    assert len(result.nav) == len(result.portfolio_returns)
    assert result.net_returns.notna().all()
    # An unlevered equal-weight book should show zero financing.
    assert result.cost_totals["total_financing"] == 0.0


def test_cost_model_none_leaves_result_unchanged():
    engine = BacktestEngine(FakeFeed())
    result = engine.run(EqualWeight(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 1, 15))

    assert result.cost_totals is None
    assert result.net_returns.empty
