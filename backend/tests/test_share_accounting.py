import pandas as pd
import pytest

from app.engine.share_accounting import run_share_based


def _bars(dates, close, dividend=None, split_ratio=None) -> pd.DataFrame:
    n = len(dates)
    return pd.DataFrame(
        {
            "close": close,
            "dividend": dividend if dividend is not None else [0.0] * n,
            "split_ratio": split_ratio if split_ratio is not None else [1.0] * n,
        },
        index=pd.DatetimeIndex(dates),
    )


def _weights_history(signal_days, symbol="AAA", weight=1.0):
    return pd.DataFrame({symbol: [weight] * len(signal_days)}, index=pd.DatetimeIndex(signal_days))


def test_dividend_is_recognized_in_nav_immediately_but_redeployed_at_next_rebalance():
    dates = pd.date_range("2024-01-01", periods=6, freq="B")
    # Flat price throughout, one $1/share dividend paid on the 4th day (index 3).
    dividend = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    bars = {"AAA": _bars(dates, close=[100.0] * 6, dividend=dividend)}

    # Signal on day 0 -> execute day 1 (buy). No further rebalances.
    weights_history = _weights_history([dates[0]])
    execute_day_of = {dates[0]: dates[1]}

    gross_returns, turnover, leverage = run_share_based(
        weights_history, bars, list(dates), execute_day_of, aum=10_000.0
    )

    # 10_000 / 100 = 100 whole shares bought on day 1.
    # NAV must jump by the dividend (100 shares * $1) exactly on the ex-div day (index 3),
    # even though there's no rebalance that day -- income is recognized when paid.
    div_day_return = gross_returns.loc[dates[3]]
    assert div_day_return == pytest.approx(100.0 / 10_000.0)

    # No trading happens on the dividend day itself (redeployment is delayed) -- turnover is 0.
    assert turnover.loc[dates[3]] == 0.0


def test_split_adjusts_share_count_with_no_cash_effect():
    dates = pd.date_range("2024-01-01", periods=5, freq="B")
    # 2:1 split effective on day index 2: unadjusted price halves, capital-adjusted close does not.
    close = [100.0, 100.0, 100.0, 100.0, 100.0]
    split_ratio = [1.0, 1.0, 2.0, 1.0, 1.0]
    bars = {"AAA": _bars(dates, close=close, split_ratio=split_ratio)}

    weights_history = _weights_history([dates[0]])
    execute_day_of = {dates[0]: dates[1]}

    gross_returns, turnover, leverage = run_share_based(
        weights_history, bars, list(dates), execute_day_of, aum=10_000.0
    )

    # Flat close price and a split with no cash effect -> NAV never moves, every return is 0.
    assert (gross_returns.abs() < 1e-9).all()
    # And nothing trades on the split day either.
    assert turnover.loc[dates[2]] == 0.0


def test_min_cash_pct_scales_down_target_exposure():
    dates = pd.date_range("2024-01-01", periods=3, freq="B")
    bars = {"AAA": _bars(dates, close=[100.0, 100.0, 100.0])}
    weights_history = _weights_history([dates[0]], weight=1.0)
    execute_day_of = {dates[0]: dates[1]}

    _, _, leverage = run_share_based(
        weights_history, bars, list(dates), execute_day_of, aum=10_000.0, min_cash_pct=0.2
    )

    # A full (100%) target weight with a 20% cash floor should only deploy ~80% gross exposure.
    assert leverage.loc[dates[1]] <= 0.81


def test_max_gross_leverage_above_1x_is_respected_with_default_min_cash_pct():
    """Regression test for a real bug (fixed 2026-08-01): the old inline formula
    `min(max_gross_leverage, max(0.0, 1.0 - min_cash_pct))` evaluates to
    `min(max_gross_leverage, 1.0)` whenever `min_cash_pct == 0` (the default), silently capping
    gross exposure at 1.0x even when a strategy explicitly requested 2x leverage -- exactly the
    "2x Leveraged SPY (daily reset)" demo strategy's documented use case. See
    `engine/exposure.py::investable_fraction`."""
    dates = pd.date_range("2024-01-01", periods=3, freq="B")
    bars = {"AAA": _bars(dates, close=[100.0, 100.0, 100.0])}
    weights_history = _weights_history([dates[0]], weight=2.0)
    execute_day_of = {dates[0]: dates[1]}

    _, _, leverage = run_share_based(
        weights_history, bars, list(dates), execute_day_of, aum=10_000.0,
        min_cash_pct=0.0, max_gross_leverage=2.0,
    )

    # A 2.0x target weight with min_cash_pct=0.0 (the default) and max_gross_leverage=2.0 should
    # actually deploy ~2.0x gross exposure, not get silently clamped to 1.0x.
    assert leverage.loc[dates[1]] == pytest.approx(2.0, rel=1e-6)
