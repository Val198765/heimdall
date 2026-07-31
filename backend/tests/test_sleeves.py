import pandas as pd

from app.engine.backtest import BacktestResult
from app.engine.sleeves import blend_sleeves, blended_weights_history, merged_bars_by_symbol


def _result(long_val: float, short_val: float, n: int = 3, weights_history: pd.DataFrame | None = None) -> BacktestResult:
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    zeros = pd.Series(0.0, index=dates)
    return BacktestResult(
        weights_history=weights_history if weights_history is not None else pd.DataFrame(index=dates),
        portfolio_returns=zeros,
        benchmark_returns=zeros,
        leverage_ratio=pd.Series(long_val + short_val, index=dates),
        long_exposure=pd.Series(long_val, index=dates),
        short_exposure=pd.Series(short_val, index=dates),
    )


def test_blend_sleeves_sums_long_and_short_exposure_for_positive_weights():
    sleeve_results = {
        "long_sleeve": _result(long_val=1.0, short_val=0.0),
        "short_sleeve": _result(long_val=0.0, short_val=0.5),
    }
    weights = pd.Series({"long_sleeve": 0.6, "short_sleeve": 0.4})

    _, _, _, blended_long, blended_short = blend_sleeves(sleeve_results, weights)

    assert (blended_long == 0.6).all()  # 1.0 long * 0.6 weight
    assert (blended_short == 0.2).all()  # 0.5 short * 0.4 weight


def test_blend_sleeves_flips_long_and_short_for_a_negative_sleeve_weight():
    # A sleeve that's 100% long AAPL, allocated at -0.3 (shorting the whole sleeve), should
    # contribute to the fund's SHORT exposure, not its long exposure.
    sleeve_results = {"long_only_sleeve": _result(long_val=1.0, short_val=0.0)}
    weights = pd.Series({"long_only_sleeve": -0.3})

    _, _, _, blended_long, blended_short = blend_sleeves(sleeve_results, weights)

    assert (blended_long == 0.0).all()
    assert (blended_short - 0.3).abs().max() < 1e-9


def test_blend_sleeves_leverage_still_uses_absolute_weight():
    sleeve_results = {"sleeve": _result(long_val=0.5, short_val=0.5)}
    weights = pd.Series({"sleeve": -0.5})

    _, _, blended_leverage, _, _ = blend_sleeves(sleeve_results, weights)

    assert (blended_leverage == 0.5).all()  # abs(-0.5) * (0.5 + 0.5) leverage_ratio


def test_merged_bars_by_symbol_combines_every_sleeve_universe():
    dates = pd.date_range("2024-01-01", periods=3, freq="B")
    aaa_bars = pd.DataFrame({"close": [1, 2, 3]}, index=dates)
    bbb_bars = pd.DataFrame({"close": [4, 5, 6]}, index=dates)
    data_cache = {
        ("universe_data", ("AAA",), dates[0].date(), dates[-1].date()): ({"AAA": aaa_bars}, None),
        ("universe_data", ("BBB",), dates[0].date(), dates[-1].date()): ({"BBB": bbb_bars}, None),
        ("benchmark", "SPY", dates[0].date(), dates[-1].date()): pd.Series(dtype=float),
    }
    merged = merged_bars_by_symbol(data_cache)
    assert set(merged.keys()) == {"AAA", "BBB"}
    assert merged["AAA"] is aaa_bars


def test_blended_weights_history_scales_and_sums_by_sleeve_weight():
    dates = pd.date_range("2024-01-01", periods=2, freq="B")
    sleeve_a = _result(1.0, 0.0, weights_history=pd.DataFrame({"AAA": [1.0, 1.0]}, index=dates))
    sleeve_b = _result(1.0, 0.0, weights_history=pd.DataFrame({"AAA": [0.5, 0.5], "BBB": [0.5, 0.5]}, index=dates))
    weights = pd.Series({"sleeve_a": 0.4, "sleeve_b": 0.6})

    blended = blended_weights_history({"sleeve_a": sleeve_a, "sleeve_b": sleeve_b}, weights)

    # AAA: 1.0*0.4 (sleeve_a) + 0.5*0.6 (sleeve_b) = 0.4 + 0.3 = 0.7
    assert (blended["AAA"] == 0.7).all()
    # BBB: only sleeve_b holds it -> 0.5*0.6 = 0.3
    assert (blended["BBB"] == 0.3).all()


def test_blended_weights_history_skips_zero_weight_sleeves():
    dates = pd.date_range("2024-01-01", periods=2, freq="B")
    sleeve_a = _result(1.0, 0.0, weights_history=pd.DataFrame({"AAA": [1.0, 1.0]}, index=dates))
    weights = pd.Series({"sleeve_a": 0.0})
    blended = blended_weights_history({"sleeve_a": sleeve_a}, weights)
    assert blended.empty
