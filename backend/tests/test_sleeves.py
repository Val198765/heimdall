import pandas as pd

from app.engine.backtest import BacktestResult
from app.engine.sleeves import blend_sleeves


def _result(long_val: float, short_val: float, n: int = 3) -> BacktestResult:
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    zeros = pd.Series(0.0, index=dates)
    return BacktestResult(
        weights_history=pd.DataFrame(index=dates),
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
