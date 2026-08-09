import json

import numpy as np
import pandas as pd
import pytest

from app.engine.share_accounting import _trade_reason, run_share_based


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

    gross_returns, turnover, leverage, long_exposure, short_exposure = run_share_based(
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

    gross_returns, turnover, leverage, long_exposure, short_exposure = run_share_based(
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

    _, _, leverage, _, _ = run_share_based(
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

    _, _, leverage, _, _ = run_share_based(
        weights_history, bars, list(dates), execute_day_of, aum=10_000.0,
        min_cash_pct=0.0, max_gross_leverage=2.0,
    )

    # A 2.0x target weight with min_cash_pct=0.0 (the default) and max_gross_leverage=2.0 should
    # actually deploy ~2.0x gross exposure, not get silently clamped to 1.0x.
    assert leverage.loc[dates[1]] == pytest.approx(2.0, rel=1e-6)


@pytest.mark.parametrize(
    "prior_qty,target_qty,expected",
    [
        (0.0, 100.0, "Open Long"),
        (0.0, -100.0, "Open Short"),
        (100.0, 150.0, "Add to Long"),
        (100.0, 50.0, "Reduce Long"),
        (100.0, 0.0, "Close Long"),
        (100.0, -50.0, "Flip Long to Short"),
        (-100.0, -150.0, "Add to Short"),
        (-100.0, -50.0, "Reduce Short"),
        (-100.0, 0.0, "Close Short"),
        (-100.0, 50.0, "Flip Short to Long"),
    ],
)
def test_trade_reason_classifies_every_position_effect(prior_qty, target_qty, expected):
    assert _trade_reason(prior_qty, target_qty) == expected


def test_long_short_exposure_split_by_sign_not_all_lumped_into_long():
    """Regression test for a real bug reported live: a dollar-neutral 50/50 long/short book
    (AAA +50%, BBB -50%) previously came back from `engine/backtest.py` as
    `long_exposure=1.0, short_exposure=0.0` (the whole gross book misclassified as long),
    because `run_share_based` only ever returned one combined `leverage` figure and the caller
    filled in `short_exposure=0` unconditionally. That collapsed the ~25% Reg T free cash a real
    50/50 split generates down to ~0%, causing spurious maintenance breaches on an otherwise
    perfectly healthy book. `shares` already carries a signed quantity (negative = short), so
    the fix is a straightforward split by sign -- this asserts long and short both come back
    correctly instead of one swallowing the other."""
    dates = pd.date_range("2024-01-01", periods=3, freq="B")
    bars = {
        "AAA": _bars(dates, close=[100.0, 100.0, 100.0]),
        "BBB": _bars(dates, close=[50.0, 50.0, 50.0]),
    }
    weights_history = pd.DataFrame(
        {"AAA": [0.5], "BBB": [-0.5]}, index=pd.DatetimeIndex([dates[0]])
    )
    execute_day_of = {dates[0]: dates[1]}

    _, _, leverage, long_exposure, short_exposure = run_share_based(
        weights_history, bars, list(dates), execute_day_of, aum=10_000.0,
    )

    assert long_exposure.loc[dates[1]] == pytest.approx(0.5, rel=1e-3)
    assert short_exposure.loc[dates[1]] == pytest.approx(0.5, rel=1e-3)
    assert leverage.loc[dates[1]] == pytest.approx(1.0, rel=1e-3)


def test_blotter_records_one_entry_per_touched_symbol_per_rebalance():
    dates = pd.date_range("2024-01-01", periods=6, freq="B")
    bars = {
        "AAA": _bars(dates, close=[100.0] * 6),
        "BBB": _bars(dates, close=[50.0] * 6),
    }
    # Day 0 signal (execute day 1): buy AAA only. Day 2 signal (execute day 3): rotate into BBB.
    weights_history = pd.DataFrame(
        {"AAA": [1.0, 0.0], "BBB": [0.0, 1.0]}, index=pd.DatetimeIndex([dates[0], dates[2]])
    )
    execute_day_of = {dates[0]: dates[1], dates[2]: dates[3]}

    blotter: list[dict] = []
    run_share_based(
        weights_history, bars, list(dates), execute_day_of, aum=10_000.0, blotter=blotter,
    )

    assert len(blotter) == 3  # open AAA, close AAA, open BBB
    opens = [t for t in blotter if t["reason"] == "Open Long"]
    closes = [t for t in blotter if t["reason"] == "Close Long"]
    assert {t["symbol"] for t in opens} == {"AAA", "BBB"}
    assert closes[0]["symbol"] == "AAA"
    assert closes[0]["side"] == "Sell"
    assert all(t["date"] in (dates[1], dates[3]) for t in blotter)
    assert all(t["price"] > 0 and t["quantity"] > 0 and t["trade_value"] > 0 for t in blotter)


def test_blotter_is_untouched_when_not_supplied():
    """`blotter=None` (the default) must not raise -- most callers (whole_shares=False, or
    whole_shares=True without a report requesting the trade log) never pass one."""
    dates = pd.date_range("2024-01-01", periods=3, freq="B")
    bars = {"AAA": _bars(dates, close=[100.0, 100.0, 100.0])}
    weights_history = _weights_history([dates[0]])
    execute_day_of = {dates[0]: dates[1]}

    run_share_based(weights_history, bars, list(dates), execute_day_of, aum=10_000.0)


def test_blotter_prices_are_plain_python_floats_not_numpy_float32():
    """Regression test for a real bug: the live Norgate Parquet cache stores `close` as
    float32 (see tax_lots.py's own normalization comment), and `run_share_based` reads it
    straight out of a numpy array (`close_row[ci]`). Left un-cast, `price`/`trade_value` in the
    blotter stayed numpy.float32, which pydantic/FastAPI cannot JSON-serialize -- every
    whole_shares=True backtest 500'd on `/api/backtest/run` the moment it tried to return
    `fills` (confirmed live: "Unable to serialize unknown type: numpy.float32"). `json.dumps`
    below is the actual failure mode this test would have caught -- numpy.float32 raises
    `TypeError: Object of type float32 is not JSON serializable`, plain float doesn't."""
    dates = pd.date_range("2024-01-01", periods=3, freq="B")
    bars = {
        "AAA": _bars(dates, close=np.array([100.0, 101.0, 102.0], dtype=np.float32)),
    }
    weights_history = _weights_history([dates[0]])
    execute_day_of = {dates[0]: dates[1]}

    blotter: list[dict] = []
    run_share_based(
        weights_history, bars, list(dates), execute_day_of, aum=10_000.0, blotter=blotter,
    )

    assert len(blotter) == 1
    trade = blotter[0]
    assert type(trade["price"]) is float
    assert type(trade["trade_value"]) is float
    assert type(trade["quantity"]) is float
    json.dumps({k: v for k, v in trade.items() if k != "date"})  # raises on any leftover numpy scalar
