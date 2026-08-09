from datetime import date

import pandas as pd
import pytest

from app.engine.backtest import BacktestResult
from app.engine.sleeves import (
    SleeveSpec,
    blend_sleeves,
    blended_weights_history,
    compute_sleeve_returns,
    merged_bars_by_symbol,
)


class _FakeFeedForSleeves:
    """Same shape as the other test modules' FakeFeed -- deterministic, tiny, no live
    Norgate/DuckDB dependency. Used to confirm `parallel=True` degrades to the sequential path
    (rather than raising or spawning a process) whenever the caller's feed isn't the real
    `default_feed` singleton -- a worker process can't receive an arbitrary feed object since a
    live `DuckDBFeed` holds an unpicklable `duckdb` connection (see `compute_sleeve_returns`'s
    `parallel` docstring)."""

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        dates = pd.date_range(start, end, freq="B")
        close = [100.0 * (1.001**i) for i in range(len(dates))]
        return pd.DataFrame({"close": close}, index=dates)

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        return []

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        return []


_EQUAL_WEIGHT_CODE = """
def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
"""


def test_parallel_falls_back_to_sequential_for_a_non_default_feed():
    # `parallel=True` must never spawn a process (or otherwise change behavior) for a feed that
    # isn't the real `default_feed` singleton -- confirmed here by checking the two calls
    # produce byte-identical results, which would be a coincidence if the parallel path had
    # silently done something different rather than just delegating to the sequential loop.
    feed = _FakeFeedForSleeves()
    sleeves = [
        SleeveSpec(name="A", code=_EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"]),
        SleeveSpec(name="B", code=_EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"]),
    ]
    start, end = date(2024, 1, 1), date(2024, 3, 1)

    seq_results, seq_bench = compute_sleeve_returns(sleeves, "AAA", start, end, feed, parallel=False)
    par_results, par_bench = compute_sleeve_returns(sleeves, "AAA", start, end, feed, parallel=True)

    assert set(seq_results) == set(par_results) == {"A", "B"}
    for name in seq_results:
        pd.testing.assert_series_equal(
            seq_results[name].portfolio_returns, par_results[name].portfolio_returns
        )
    pd.testing.assert_series_equal(seq_bench, par_bench)


def test_parallel_falls_back_to_sequential_for_a_single_sleeve(monkeypatch: pytest.MonkeyPatch):
    # No benefit to spawning a process for exactly one sleeve -- confirm the guard on
    # `len(sleeves) > 1` keeps a single-sleeve call on the sequential path even against the
    # (patched) default feed.
    import app.data.default_feed as default_feed_module

    feed = _FakeFeedForSleeves()
    monkeypatch.setattr(default_feed_module, "default_feed", feed)
    sleeves = [SleeveSpec(name="A", code=_EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"])]
    start, end = date(2024, 1, 1), date(2024, 3, 1)

    seq_results, _ = compute_sleeve_returns(sleeves, "AAA", start, end, feed, parallel=False)
    par_results, _ = compute_sleeve_returns(sleeves, "AAA", start, end, feed, parallel=True)

    pd.testing.assert_series_equal(
        seq_results["A"].portfolio_returns, par_results["A"].portfolio_returns
    )


def test_allow_parallel_false_skips_the_process_pool_path_even_for_multiple_sleeves(
    monkeypatch: pytest.MonkeyPatch,
):
    """`allow_parallel=False` (what `app/live/target_weights.py` passes -- see its own test)
    must prevent the process-pool path outright, not just for a single sleeve -- confirmed here
    by patching `_compute_sleeve_returns_parallel` itself to raise if ever called, then calling
    with 2 sleeves against the (patched) default feed, which would otherwise satisfy every other
    condition for the parallel path."""
    import app.data.default_feed as default_feed_module
    import app.engine.sleeves as sleeves_module

    feed = _FakeFeedForSleeves()
    monkeypatch.setattr(default_feed_module, "default_feed", feed)

    def _boom(*args, **kwargs):
        raise AssertionError("_compute_sleeve_returns_parallel must not be called when allow_parallel=False")

    monkeypatch.setattr(sleeves_module, "_compute_sleeve_returns_parallel", _boom)

    sleeves = [
        SleeveSpec(name="A", code=_EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"]),
        SleeveSpec(name="B", code=_EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"]),
    ]
    start, end = date(2024, 1, 1), date(2024, 3, 1)

    results, _ = compute_sleeve_returns(sleeves, "AAA", start, end, feed, allow_parallel=False)
    assert set(results) == {"A", "B"}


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
