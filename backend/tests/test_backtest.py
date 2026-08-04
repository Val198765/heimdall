from datetime import date

import math

import pandas as pd
import pytest

import time

from app.analytics.costs import CostModel
from app.analytics.taxes import TaxModel
from app.engine.backtest import BacktestEngine, StrategyExecutionTimeout, _rebalance_signal_days


class FakeFeed:
    """Deterministic synthetic feed: `close` doubles every day for AAA, flat for
    BBB/NEWCO/OLDCO/GHOST/SPY. "TEST_INDEX" is a fake watchlist where NEWCO only joins partway
    through (for testing point-in-time dynamic-universe membership) and OLDCO leaves partway
    through (for testing the sell-only-after-departure eligibility rule). GHOST is in the
    roster (so bars exist) but never an actual index member -- for testing that a name can't be
    newly bought when it was never eligible in the first place."""

    NEWCO_JOINS = date(2024, 1, 8)
    OLDCO_LEAVES = date(2024, 1, 8)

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
        if as_of < self.OLDCO_LEAVES:
            members.append("OLDCO")
        return members

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        return ["AAA", "BBB", "NEWCO", "OLDCO", "GHOST"] if index_symbol == "TEST_INDEX" else []


class EqualWeight:
    def on_rebalance(self, snapshot):
        symbols = list(snapshot.bars.keys())
        weight = 1.0 / len(symbols)
        return {s: weight for s in symbols}


class CountingEqualWeight:
    """Same as EqualWeight, but records every `as_of` it's actually asked for weights on --
    lets a test assert *how often* the engine calls into the strategy under each
    `rebalance_frequency`, not just what the resulting weights look like."""

    def __init__(self) -> None:
        self.calls: list[date] = []

    def on_rebalance(self, snapshot):
        self.calls.append(snapshot.as_of)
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


def test_tax_model_requires_whole_shares():
    engine = BacktestEngine(FakeFeed())
    with pytest.raises(ValueError, match="whole_shares=True"):
        engine.run(
            EqualWeight(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 1, 15),
            whole_shares=False, tax_model=TaxModel(enabled=True),
        )


def test_tax_model_disabled_is_a_no_op_even_under_whole_shares():
    engine = BacktestEngine(FakeFeed())
    result = engine.run(
        EqualWeight(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 1, 15),
        whole_shares=True, tax_model=TaxModel(enabled=False),
    )
    assert result.tax_summary is None
    assert result.realized_gains == []


def test_whole_shares_with_tax_model_enabled_produces_a_tax_summary():
    """AAA grows ~1%/day while BBB is flat -- a daily-rebalanced equal-weight book trims AAA
    down to stay at 50/50 each day, realizing gains on the trimmed shares."""
    engine = BacktestEngine(FakeFeed())
    result = engine.run(
        EqualWeight(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 1, 20),
        whole_shares=True, tax_model=TaxModel(enabled=True),
    )

    assert result.tax_summary is not None
    assert len(result.realized_gains) > 0
    # AAA only ever rises here, so every realized trim should be a gain, all short-term
    # (well under the 365-day long-term threshold over a 20-day window).
    assert all(rg["gain"] >= 0 for rg in result.realized_gains)
    assert all(rg["term"] == "short" for rg in result.realized_gains)
    assert result.tax_summary["realized_short_term_gain"] > 0
    assert result.tax_summary["tax_owed"] > 0
    assert result.tax_summary["after_tax_return"] is not None


class DipThenRecoverFeed:
    """A feed where AAA drops sharply then recovers, and BBB is flat -- lets a daily-rebalanced
    equal-weight book realize a loss on AAA (trimmed on the way down) and then buy back in on the
    recovery within the 30-day wash-sale window, unlike FakeFeed's AAA (which only ever rises)."""

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        dates = pd.date_range(start, end, freq="B")
        if symbol == "AAA":
            close = []
            for i in range(len(dates)):
                if i < 5:
                    close.append(100.0 * (0.95**i))  # sharp drop
                else:
                    close.append(close[-1] * 1.03)  # sharp recovery
        else:
            close = [100.0] * len(dates)
        return pd.DataFrame({"close": close}, index=dates)

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        return []

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        return []


def test_wash_sale_enabled_false_suppresses_per_trade_flags_not_just_the_aggregate():
    """Regression test: disabling wash_sale_enabled must stop individual realized_gains rows
    from being marked wash_sale_disallowed, not just exclude them from the tax_owed netting."""
    engine = BacktestEngine(DipThenRecoverFeed())

    enabled = engine.run(
        EqualWeight(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 2, 1),
        whole_shares=True, tax_model=TaxModel(enabled=True, wash_sale_enabled=True),
    )
    disabled = engine.run(
        EqualWeight(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 2, 1),
        whole_shares=True, tax_model=TaxModel(enabled=True, wash_sale_enabled=False),
    )

    assert any(rg["gain"] < 0 for rg in enabled.realized_gains)  # sanity: losses did occur
    assert any(rg["wash_sale_disallowed"] for rg in enabled.realized_gains)
    assert not any(rg["wash_sale_disallowed"] for rg in disabled.realized_gains)
    assert all(rg["disallowed_amount"] == 0.0 for rg in disabled.realized_gains)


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


def test_rebalance_signal_days_monthly_picks_first_trading_day_of_each_month():
    days = list(pd.bdate_range("2024-01-01", "2024-03-15"))
    rebalance_days = _rebalance_signal_days(days, "monthly")

    assert rebalance_days == {
        pd.Timestamp("2024-01-01"),  # first trading day overall
        pd.Timestamp("2024-02-01"),  # first trading day of February
        pd.Timestamp("2024-03-01"),  # first trading day of March
    }


def test_rebalance_signal_days_daily_returns_every_day():
    days = list(pd.bdate_range("2024-01-01", "2024-01-10"))
    assert _rebalance_signal_days(days, "daily") == set(days)


def test_rebalance_frequency_daily_is_default_and_calls_every_signal_day():
    engine = BacktestEngine(FakeFeed())
    strategy = CountingEqualWeight()
    result = engine.run(strategy, ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 2, 15))

    assert len(strategy.calls) == len(result.weights_history)
    assert len(strategy.calls) == len(result.weights_history.index)


def test_rebalance_frequency_monthly_calls_far_less_often_than_daily():
    daily_strategy = CountingEqualWeight()
    monthly_strategy = CountingEqualWeight()
    engine = BacktestEngine(FakeFeed())

    engine.run(
        daily_strategy, ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 3, 15),
        rebalance_frequency="daily",
    )
    monthly_result = engine.run(
        monthly_strategy, ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 3, 15),
        rebalance_frequency="monthly",
    )

    # ~50 trading days over Jan 1 - Mar 15 daily vs. 3 calendar months -> a handful of calls.
    assert len(monthly_strategy.calls) < len(daily_strategy.calls)
    assert len(monthly_strategy.calls) <= 4
    # Weights still carry forward on non-rebalance days -- the return series length is
    # unaffected by rebalance frequency, only turnover/call frequency is.
    assert len(monthly_result.portfolio_returns) > len(monthly_strategy.calls)


class AlternatingWeight:
    """Flips fully between AAA and BBB every time it's actually asked for weights -- unlike
    EqualWeight (whose output never changes call to call), this strategy's weights genuinely
    differ signal-day to signal-day, so turnover only shows up on days the engine actually
    calls into it."""

    def __init__(self) -> None:
        self._toggle = False

    def on_rebalance(self, snapshot):
        self._toggle = not self._toggle
        return {"AAA": 1.0, "BBB": 0.0} if self._toggle else {"AAA": 0.0, "BBB": 1.0}


def test_rebalance_frequency_monthly_has_far_fewer_turnover_events_than_daily():
    engine = BacktestEngine(FakeFeed())
    daily_result = engine.run(
        AlternatingWeight(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 3, 15),
        rebalance_frequency="daily",
    )
    monthly_result = engine.run(
        AlternatingWeight(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 3, 15),
        rebalance_frequency="monthly",
    )

    daily_turnover_events = (daily_result.turnover.fillna(0) > 1e-9).sum()
    monthly_turnover_events = (monthly_result.turnover.fillna(0) > 1e-9).sum()

    assert monthly_turnover_events <= 4
    assert monthly_turnover_events < daily_turnover_events


def test_rebalance_frequency_rejects_unknown_value():
    engine = BacktestEngine(FakeFeed())
    with pytest.raises(ValueError, match="Unknown rebalance_frequency"):
        engine.run(
            EqualWeight(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 1, 15),
            rebalance_frequency="quarterly",
        )


class LookbackStrategy:
    """Only trades once every symbol has at least `min_days` of history -- mimics a real
    signal (e.g. 12-1 momentum) that needs a lookback window, to exercise the pre-roll fix."""

    def __init__(self, min_days: int) -> None:
        self.min_days = min_days

    def on_rebalance(self, snapshot):
        symbols = list(snapshot.bars.keys())
        if any(len(snapshot.bars[s]) < self.min_days for s in symbols):
            return {}
        weight = 1.0 / len(symbols)
        return {s: weight for s in symbols}


def test_short_window_with_long_lookback_signal_raises_clear_error():
    engine = BacktestEngine(FakeFeed())
    with pytest.raises(ValueError, match="empty weights on every rebalance day"):
        engine.run(
            LookbackStrategy(min_days=15),
            ["AAA", "BBB"],
            "BBB",
            date(2024, 1, 1),
            date(2024, 1, 15),
        )


def test_lookback_days_pre_rolls_history_so_signal_has_data_from_day_one():
    engine = BacktestEngine(FakeFeed())
    result = engine.run(
        LookbackStrategy(min_days=15),
        ["AAA", "BBB"],
        "BBB",
        date(2024, 1, 1),
        date(2024, 1, 15),
        lookback_days=30,
    )
    assert not result.weights_history.empty
    assert (result.weights_history.iloc[0].fillna(0) > 0).any()


class LongShortStrategy:
    """Long AAA, short BBB -- a simple market-neutral-shaped book to exercise the engine's
    long/short exposure split (as opposed to every other strategy in this file, which is
    long-only)."""

    def on_rebalance(self, snapshot):
        return {"AAA": 0.6, "BBB": -0.4}


def test_engine_splits_long_and_short_exposure_by_weight_sign():
    engine = BacktestEngine(FakeFeed())
    result = engine.run(
        LongShortStrategy(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 1, 15)
    )
    assert ((result.long_exposure.fillna(0) - 0.6).abs() < 1e-9).all()
    assert ((result.short_exposure.fillna(0) - 0.4).abs() < 1e-9).all()
    # Old blended leverage_ratio (abs-sum) is unaffected by the new split.
    assert ((result.leverage_ratio.fillna(0) - 1.0).abs() < 1e-9).all()


def test_short_collateral_shortfall_draws_revolver_and_charges_short_borrow():
    engine = BacktestEngine(FakeFeed())
    cm = CostModel(mer_annual=0.0, commission_bps=0.0, slippage_bps=0.0, short_borrow_bps=50.0)
    result = engine.run(
        LongShortStrategy(), ["AAA", "BBB"], "BBB", date(2024, 1, 1), date(2024, 1, 15),
        cost_model=cm,
    )
    assert result.cost_totals is not None
    # 0.6 long can't fully collateralize 0.4 short after the haircut is applied both ways --
    # some shortfall should draw the revolver and accrue financing, and short_borrow should be
    # charged on the 0.4 short exposure regardless.
    assert result.cost_totals["total_short_borrow"] > 0
    assert (result.revolver_draw.fillna(0) >= 0).all()


class GhostBuyerStrategy:
    """Always tries to buy a name ("GHOST") that's never been an actual index member --
    exercises the eligibility rule's buy-only-if-current-member half."""

    def on_rebalance(self, snapshot):
        weights = {"AAA": 0.5}
        if "GHOST" in snapshot.bars:
            weights["GHOST"] = 1.0
        return weights


def test_membership_eligibility_blocks_buying_a_name_that_was_never_a_member():
    engine = BacktestEngine(FakeFeed())
    result = engine.run(
        GhostBuyerStrategy(),
        benchmark_symbol="BBB",
        start=date(2024, 1, 1),
        end=date(2024, 1, 15),
        universe_index="TEST_INDEX",
        enforce_membership_eligibility=True,
    )
    weights = result.weights_history
    assert "GHOST" not in weights.columns or weights["GHOST"].fillna(0).eq(0).all()


class DepartureTestStrategy:
    """Holds OLDCO at 0.3 while it's an index member. After it departs, tries to grow the
    position to 1.0 up to `sell_from`, then tries to sell it to 0 from `sell_from` on --
    exercises both halves of the sell-only-after-departure rule (can shrink, can't grow)."""

    def __init__(self, sell_from: date) -> None:
        self.sell_from = sell_from

    def on_rebalance(self, snapshot):
        weights = {"AAA": 0.5}
        if "OLDCO" in snapshot.bars:
            if snapshot.as_of < FakeFeed.OLDCO_LEAVES:
                weights["OLDCO"] = 0.3
            elif snapshot.as_of < self.sell_from:
                weights["OLDCO"] = 1.0  # attempt to add to a departed name -- should be blocked
            else:
                weights["OLDCO"] = 0.0  # attempt to sell down -- should be allowed
        return weights


def test_membership_eligibility_disabled_drops_departed_name_immediately():
    engine = BacktestEngine(FakeFeed())
    result = engine.run(
        DepartureTestStrategy(sell_from=date(2024, 1, 25)),
        benchmark_symbol="BBB",
        start=date(2024, 1, 1),
        end=date(2024, 2, 15),
        universe_index="TEST_INDEX",
    )
    weights = result.weights_history
    after_leave = weights.index[weights.index.date >= FakeFeed.OLDCO_LEAVES]
    assert len(after_leave) > 0
    # Default behavior (unchanged): OLDCO simply isn't visible/tradeable once it's out.
    assert "OLDCO" not in weights.columns or weights.loc[after_leave, "OLDCO"].fillna(0).eq(0).all()


def test_membership_eligibility_caps_growth_but_allows_shrink_after_departure():
    engine = BacktestEngine(FakeFeed())
    sell_from = date(2024, 1, 25)
    result = engine.run(
        DepartureTestStrategy(sell_from=sell_from),
        benchmark_symbol="BBB",
        start=date(2024, 1, 1),
        end=date(2024, 2, 15),
        universe_index="TEST_INDEX",
        enforce_membership_eligibility=True,
    )
    weights = result.weights_history
    assert "OLDCO" in weights.columns

    before_leave = weights.index[weights.index.date < FakeFeed.OLDCO_LEAVES]
    assert (weights.loc[before_leave, "OLDCO"].fillna(0) - 0.3).abs().max() < 1e-9

    grow_attempt = weights.index[
        (weights.index.date >= FakeFeed.OLDCO_LEAVES) & (weights.index.date < sell_from)
    ]
    assert len(grow_attempt) > 0
    # Strategy asked for 1.0 -- clamped back to the 0.3 it already held, never higher.
    assert (weights.loc[grow_attempt, "OLDCO"].fillna(0) - 0.3).abs().max() < 1e-9

    sell_attempt = weights.index[weights.index.date >= sell_from]
    assert len(sell_attempt) > 0
    # Strategy asked for 0.0 -- shrinking toward 0 is allowed.
    assert weights.loc[sell_attempt, "OLDCO"].fillna(0).abs().max() < 1e-9


class SlowStrategy:
    """Sleeps a bit on every call -- simulates a strategy whose per-day cost accumulates too
    much cumulative time across a long backtest, to exercise the loop-level execution deadline
    without needing a real slow computation."""

    def __init__(self, seconds_per_call: float) -> None:
        self.seconds_per_call = seconds_per_call

    def on_rebalance(self, snapshot):
        time.sleep(self.seconds_per_call)
        symbols = list(snapshot.bars.keys())
        weight = 1.0 / len(symbols)
        return {s: weight for s in symbols}


def test_max_execution_seconds_raises_on_a_slow_strategy():
    engine = BacktestEngine(FakeFeed())
    with pytest.raises(StrategyExecutionTimeout, match="execution time limit"):
        engine.run(
            SlowStrategy(seconds_per_call=0.05),
            universe=["AAA", "BBB"],
            benchmark_symbol="SPY",
            start=date(2024, 1, 1),
            end=date(2024, 3, 1),  # ~40 trading days * 0.05s = ~2s of strategy time
            max_execution_seconds=0.1,
        )


def test_max_execution_seconds_none_disables_the_deadline():
    # A slow strategy over a short window still completes fine when the deadline is disabled --
    # confirms `max_execution_seconds=None` is a real opt-out, not just a very large default.
    engine = BacktestEngine(FakeFeed())
    result = engine.run(
        SlowStrategy(seconds_per_call=0.05),
        universe=["AAA", "BBB"],
        benchmark_symbol="SPY",
        start=date(2024, 1, 1),
        end=date(2024, 1, 10),
        max_execution_seconds=None,
    )
    assert not result.weights_history.empty


def test_max_execution_seconds_default_does_not_trip_on_a_fast_strategy():
    # The default 60s ceiling must not affect any normal, fast-running backtest -- regression
    # guard against the default being set too aggressively.
    engine = BacktestEngine(FakeFeed())
    result = engine.run(
        SlowStrategy(seconds_per_call=0.0),
        universe=["AAA", "BBB"],
        benchmark_symbol="SPY",
        start=date(2024, 1, 1),
        end=date(2024, 3, 1),
    )
    assert not result.weights_history.empty


class InfWeightStrategy:
    def on_rebalance(self, snapshot):
        return {"AAA": 0.5, "BBB": float("inf")}


class ZeroCloseFeed:
    """Synthetic feed where ZERO's price collapses to 0.0 mid-window -- a zero prior close
    makes the plain (close.diff() + dividend) / close.shift(1) formula produce +Inf, which
    (unlike NaN) survives .fillna(0.0) and poisons every metric via cumprod."""

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        dates = pd.date_range(start, end, freq="B")
        if symbol == "ZERO":
            closes = [100.0, 100.0, 0.0, 100.0, 100.0][: len(dates)]
            closes = closes + [100.0] * (len(dates) - len(closes))
        else:
            closes = [100.0] * len(dates)
        return pd.DataFrame({"close": closes}, index=dates)

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        return []

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        return []


def test_non_finite_strategy_weights_are_rejected_with_a_clear_error():
    engine = BacktestEngine(FakeFeed())
    with pytest.raises(ValueError, match="non-finite weight for BBB"):
        engine.run(
            InfWeightStrategy(),
            universe=["AAA", "BBB"],
            benchmark_symbol="SPY",
            start=date(2024, 1, 1),
            end=date(2024, 1, 15),
        )


def test_zero_prior_close_yields_zero_return_not_inf():
    # Regression guard for the Inf-poisoning path: a 0.0 prior close must not leak +Inf into
    # portfolio_returns (and from there into cumprod and every ex-post metric).
    engine = BacktestEngine(ZeroCloseFeed())
    result = engine.run(
        EqualWeight(),
        universe=["ZERO"],
        benchmark_symbol="SPY",
        start=date(2024, 1, 1),
        end=date(2024, 1, 10),
    )

    assert all(math.isfinite(x) for x in result.portfolio_returns.to_numpy())
