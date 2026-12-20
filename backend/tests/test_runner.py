from datetime import date

import pandas as pd
import pytest

from app.engine.runner import StrategyRunError, compile_on_rebalance, run_strategy_code


class FakeFeed:
    """Synthetic feed so this test doesn't require a live Norgate connection."""

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        dates = pd.date_range(start, end, freq="B")
        return pd.DataFrame(
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000},
            index=dates,
        )

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        return []


def test_rebalance_frequency_only_invokes_strategy_on_decision_days():
    code = """
CALLS = []
def on_rebalance(snapshot):
    CALLS.append(str(snapshot.as_of))
    return {"AAA": 1.0}
"""

    daily, daily_diag = run_strategy_code(
        code, FakeFeed(), ["AAA"], date(2024, 1, 1), date(2024, 3, 29)
    )
    monthly, monthly_diag = run_strategy_code(
        code,
        FakeFeed(),
        ["AAA"],
        date(2024, 1, 1),
        date(2024, 3, 29),
        rebalance_frequency="monthly",
    )
    assert len(monthly) < len(daily)
    assert len(monthly) == 3
    assert [r["date"][:7] for r in monthly] == ["2024-01", "2024-02", "2024-03"]
    assert monthly_diag.total_rebalance_days == 3
    assert daily_diag.total_rebalance_days == len(daily)


def test_equal_weight_strategy_runs_for_every_trading_day():
    code = """
def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
"""
    results, diag = run_strategy_code(code, FakeFeed(), ["AAA", "BBB"], date(2024, 1, 1), date(2024, 1, 5))

    assert len(results) > 0
    for r in results:
        assert r["weights"] == {"AAA": 0.5, "BBB": 0.5}
    assert diag.total_rebalance_days == len(results)
    assert diag.empty_weight_days == 0
    assert diag.elapsed_seconds >= 0


def test_missing_on_rebalance_raises():
    with pytest.raises(StrategyRunError, match="on_rebalance"):
        run_strategy_code("x = 1", FakeFeed(), ["AAA"], date(2024, 1, 1), date(2024, 1, 3))


def test_strategy_exception_is_wrapped():
    code = """
def on_rebalance(snapshot):
    raise ValueError("boom")
"""
    with pytest.raises(StrategyRunError, match="boom"):
        run_strategy_code(code, FakeFeed(), ["AAA"], date(2024, 1, 1), date(2024, 1, 3))


def test_non_dict_return_raises():
    code = """
def on_rebalance(snapshot):
    return "not a dict"
"""
    with pytest.raises(StrategyRunError, match="dict"):
        run_strategy_code(code, FakeFeed(), ["AAA"], date(2024, 1, 1), date(2024, 1, 3))


_LOOKBACK_CODE = """
def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    if any(len(snapshot.bars[s]) < 15 for s in symbols):
        return {}
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
"""


def test_all_empty_weights_is_allowed_as_all_cash_target():
    # `{}` is a valid target (100% cash / cash parking); diagnostics flag the empty days but
    # the run is not rejected.
    results, diag = run_strategy_code(
        _LOOKBACK_CODE, FakeFeed(), ["AAA", "BBB"], date(2024, 1, 1), date(2024, 1, 15)
    )
    assert results and all(r["weights"] == {} for r in results)
    assert diag.empty_weight_days == len(results)


def test_lookback_days_pre_rolls_history_so_signal_has_data_from_day_one():
    results, diag = run_strategy_code(
        _LOOKBACK_CODE,
        FakeFeed(),
        ["AAA", "BBB"],
        date(2024, 1, 1),
        date(2024, 1, 15),
        lookback_days=30,
    )
    assert results
    assert results[0]["weights"] == {"AAA": 0.5, "BBB": 0.5}
    # Only trading days within [start, end] are returned, even though bars were fetched earlier.
    assert all(date(2024, 1, 1) <= date.fromisoformat(r["date"]) <= date(2024, 1, 15) for r in results)
    assert diag.effective_lookback_days == 30
    assert diag.empty_weight_days == 0


_WARMUP_CODE = """
WARMUP_DAYS = 30

def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    if any(len(snapshot.bars[s]) < 15 for s in symbols):
        return {}
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
"""


def test_warmup_days_declared_in_code_is_used_without_an_explicit_lookback_param():
    results, diag = run_strategy_code(
        _WARMUP_CODE, FakeFeed(), ["AAA", "BBB"], date(2024, 1, 1), date(2024, 1, 15)
    )
    assert results
    assert results[0]["weights"] == {"AAA": 0.5, "BBB": 0.5}
    assert diag.effective_lookback_days == 30


def test_explicit_lookback_days_widens_but_never_shrinks_code_declared_warmup():
    results, diag = run_strategy_code(
        _WARMUP_CODE, FakeFeed(), ["AAA", "BBB"], date(2024, 1, 1), date(2024, 1, 15),
        lookback_days=60,
    )
    assert results
    assert diag.effective_lookback_days == 60


def test_compile_on_rebalance_defaults_warmup_to_zero_when_undeclared():
    _, warmup, frequency, param_grid, _ = compile_on_rebalance("def on_rebalance(snapshot):\n    return {}\n")
    assert warmup == 0
    assert frequency is None
    assert param_grid is None


def test_compile_on_rebalance_ignores_non_int_or_negative_warmup():
    _, warmup, _, _, _ = compile_on_rebalance(
        "WARMUP_DAYS = 'soon'\ndef on_rebalance(snapshot):\n    return {}\n"
    )
    assert warmup == 0
    _, warmup_negative, _, _, _ = compile_on_rebalance(
        "WARMUP_DAYS = -5\ndef on_rebalance(snapshot):\n    return {}\n"
    )
    assert warmup_negative == 0


def test_compile_on_rebalance_reads_valid_rebalance_frequency():
    _, _, frequency, _, _ = compile_on_rebalance(
        "REBALANCE_FREQUENCY = 'monthly'\ndef on_rebalance(snapshot):\n    return {}\n"
    )
    assert frequency == "monthly"


def test_compile_on_rebalance_ignores_invalid_rebalance_frequency():
    _, _, frequency, _, _ = compile_on_rebalance(
        "REBALANCE_FREQUENCY = 'fortnightly'\ndef on_rebalance(snapshot):\n    return {}\n"
    )
    assert frequency is None


def test_compile_on_rebalance_parses_param_grid():
    code = (
        "PARAMS = {'FAST': 12}\n"
        "PARAM_GRID = {'FAST': [8, 12, 16]}\n"
        "def on_rebalance(snapshot):\n    return {}\n"
    )
    _, _, _, param_grid, _ = compile_on_rebalance(code)
    assert param_grid == {"FAST": [8, 12, 16]}


def test_compile_on_rebalance_ignores_missing_or_invalid_param_grid():
    _, _, _, param_grid, _ = compile_on_rebalance("def on_rebalance(snapshot):\n    return {}\n")
    assert param_grid is None
    _, _, _, param_grid, _ = compile_on_rebalance(
        "PARAM_GRID = 'not a dict'\ndef on_rebalance(snapshot):\n    return {}\n"
    )
    assert param_grid is None


def test_compile_on_rebalance_param_overrides_are_visible_to_on_rebalance():
    code = (
        "PARAMS = {'FAST': 12, 'SLOW': 26}\n"
        "PARAM_GRID = {'FAST': [8, 12, 16], 'SLOW': [21, 26, 30]}\n"
        "def on_rebalance(snapshot):\n    return {'FAST': PARAMS['FAST'], 'SLOW': PARAMS['SLOW']}\n"
    )
    on_rebalance, _, _, _, _ = compile_on_rebalance(code, param_overrides={"FAST": 8, "SLOW": 21})
    assert on_rebalance(None) == {"FAST": 8, "SLOW": 21}


def test_compile_on_rebalance_reads_valid_recommended_margin_mode():
    _, _, _, _, margin_mode = compile_on_rebalance(
        "RECOMMENDED_MARGIN_MODE = 'reg_t'\ndef on_rebalance(snapshot):\n    return {}\n"
    )
    assert margin_mode == "reg_t"


def test_compile_on_rebalance_ignores_invalid_recommended_margin_mode():
    _, _, _, _, margin_mode = compile_on_rebalance(
        "RECOMMENDED_MARGIN_MODE = 'portfolio_margin'\ndef on_rebalance(snapshot):\n    return {}\n"
    )
    assert margin_mode is None


def test_compile_on_rebalance_defaults_recommended_margin_mode_to_none_when_undeclared():
    _, _, _, _, margin_mode = compile_on_rebalance("def on_rebalance(snapshot):\n    return {}\n")
    assert margin_mode is None


def test_strategy_can_call_numpy_ndarray_methods_without_import_error():
    code = """
def on_rebalance(snapshot):
    close = snapshot.bars["AAA"]["close"].to_numpy(dtype=float)
    return {"AAA": 0.5 if close.mean() > 0 and close.sum() > 0 else 0.0}
"""
    results, _ = run_strategy_code(
        code, FakeFeed(), ["AAA"], date(2024, 1, 1), date(2024, 1, 15)
    )
    assert results and results[-1]["weights"] == {"AAA": 0.5}


def test_strategy_arbitrary_imports_are_blocked():
    import pytest

    with pytest.raises(ImportError):
        compile_on_rebalance("import os\ndef on_rebalance(snapshot):\n    return {}\n")


def test_strategy_error_message_includes_exception_type():
    import pytest
    from app.engine.runner import StrategyRunError

    code = "def on_rebalance(snapshot):\n    raise ValueError('boom')\n"
    with pytest.raises(StrategyRunError, match="ValueError: boom"):
        run_strategy_code(code, FakeFeed(), ["AAA"], date(2024, 1, 1), date(2024, 1, 15))


class DelayedCoverageFeed:
    """Bars only exist from 2025-01-02 even when an earlier lookback start is requested."""

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        from datetime import date as _date
        start_d = max(start, _date(2025, 1, 2))
        if start_d > end:
            return pd.DataFrame()
        dates = pd.date_range(start_d, end, freq="B")
        return pd.DataFrame(
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000},
            index=dates,
        )

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        return []


def test_runner_moves_effective_start_when_warmup_history_is_unavailable():
    results, diag = run_strategy_code(
        _WARMUP_CODE,
        DelayedCoverageFeed(),
        ["AAA", "BBB"],
        date(2024, 12, 1),
        date(2025, 3, 14),
    )
    assert results
    assert all(date.fromisoformat(r["date"]) >= date(2025, 2, 3) for r in results)
    assert results[0]["weights"] == {"AAA": 0.5, "BBB": 0.5}
    assert diag.empty_weight_days == 0
    assert diag.requested_start == "2024-12-01"
    assert diag.data_coverage_start == "2025-01-02"
    assert diag.effective_start == "2025-02-01"
    assert diag.start_adjusted is True
