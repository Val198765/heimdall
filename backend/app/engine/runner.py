"""Executes user-submitted strategy code against real Norgate data.

Trust model: this terminal is operated by an authorized institutional client running their
own code (the whole point is "run custom code, including live") — this is a Jupyter/QuantConnect-
style trusted-operator research console, not a multi-tenant sandbox for untrusted strangers.
Builtins are still trimmed to remove the most obviously unnecessary/dangerous ones (file I/O,
process control, arbitrary dynamic imports) as a baseline, but this does not provide hard isolation:
a determined user can still exhaust memory/CPU or reach the filesystem via allowed builtins.
If this terminal is ever exposed to code from users you don't fully trust, this must move to
subprocess/container isolation with real resource limits before that happens.
"""

from __future__ import annotations

import builtins
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd

from app.core.warmup import coverage_start_from_bars, resolve_effective_start
from app.data.feed import DataFeed, get_constituents_frame, get_eod_bars_bulk
from app.engine.strategy import (
    LazyBars,
    MarketSnapshot,
    precompute_members_by_day,
    precompute_slice_positions,
)
from app.research.ml_framework import STRATEGY_ML_API


@dataclass
class RunDiagnostics:
    """Surfaced to the API/UI so a slow or partially-empty run is visible and explainable
    instead of a silent long wait or a confusing thin result. `effective_lookback_days` is
    `max(caller-supplied lookback_days, the strategy's own WARMUP_DAYS)` -- see
    `compile_on_rebalance`."""

    elapsed_seconds: float
    total_rebalance_days: int
    empty_weight_days: int
    effective_lookback_days: int
    requested_start: str | None = None
    effective_start: str | None = None
    data_coverage_start: str | None = None
    start_adjusted: bool = False

_SAFE_BUILTIN_NAMES = [
    # types / constructors
    "bool", "dict", "float", "int", "list", "set", "str", "tuple", "frozenset",
    # functional / iteration
    "abs", "all", "any", "enumerate", "filter", "iter", "len", "map", "max", "min",
    "next", "range", "reversed", "round", "sorted", "sum", "zip",
    # introspection (read-only)
    "getattr", "hasattr", "isinstance", "issubclass", "type",
    # io (stdout only, no file access)
    "print",
    # exceptions
    "Exception", "ValueError", "TypeError", "KeyError", "IndexError", "AttributeError",
    "ZeroDivisionError", "RuntimeError", "StopIteration", "ArithmeticError", "ArithmeticError",
]


def _resolve_builtins() -> dict:
    source = __builtins__ if isinstance(__builtins__, dict) else vars(__builtins__)
    return {name: source[name] for name in _SAFE_BUILTIN_NAMES if name in source}


def _restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
    """Permit only lazy internal imports needed by NumPy/Pandas C methods.

    NumPy's ndarray reducers/statistics methods (`.mean()`, `.sum()`, `.max()`, etc.) lazily
    import ``numpy._core._methods`` using the *calling frame's* ``__builtins__``. Without an
    ``__import__`` entry in the trimmed builtins namespace, the first such call inside strategy
    code fails with a confusing ``KeyError: '__import__'``. This shim allows only the
    numpy/pandas module roots; `import os` (or any other module) still raises ImportError.
    """
    root = str(name).split(".", 1)[0]
    if level != 0 or root not in ("numpy", "pandas"):
        raise ImportError(
            "imports are not allowed in strategy code (only internal numpy/pandas lazy "
            "imports are supported)"
        )
    return builtins.__import__(name, globals, locals, fromlist, level)


_SAFE_BUILTINS = _resolve_builtins()
_SAFE_BUILTINS["__import__"] = _restricted_import


class StrategyRunError(Exception):
    pass


class CodeStrategy:
    """Adapts a compiled `on_rebalance` function into the Strategy protocol the
    BacktestEngine expects."""

    def __init__(self, on_rebalance) -> None:
        self._on_rebalance = on_rebalance

    def on_rebalance(self, snapshot: MarketSnapshot) -> dict[str, float]:
        return self._on_rebalance(snapshot)


_VALID_REBALANCE_FREQUENCIES = {"daily", "weekly", "monthly"}
_VALID_MARGIN_MODES = {"institutional", "reg_t"}


def compile_on_rebalance(
    code: str, param_overrides: dict[str, Any] | None = None
) -> tuple[Any, int, str | None, dict[str, list] | None, str | None]:
    """Compiles `code` (must define `on_rebalance(snapshot) -> dict[str, float]`) with the
    trimmed builtins namespace, and returns
    `(on_rebalance, warmup_days, rebalance_frequency, param_grid, recommended_margin_mode)`.
    Shared by the strategy console, single-strategy backtests, multi-strategy portfolio blends,
    and per-strategy-parameter Walk-Forward.

    `warmup_days` comes from an optional module-level `WARMUP_DAYS = <int>` the strategy code
    itself can declare (calendar days) -- e.g. a 12-1 momentum signal needing ~273 trading days
    of lookback can declare `WARMUP_DAYS = 400` right next to the `on_rebalance` function that
    needs it, instead of relying on whoever runs it to separately remember to set the UI's
    lookback-buffer field every time. Defaults to 0 (no declared warmup) when absent or not an
    int -- callers should combine this with any explicit `lookback_days` the caller also passed
    (take the max of the two, never the min, so an explicit override can only widen the buffer).

    `rebalance_frequency` comes from an optional module-level
    `REBALANCE_FREQUENCY = "daily" | "weekly" | "monthly"` the strategy code can declare --
    e.g. a 12-1 momentum signal is conventionally rebalanced monthly, a 5-day reversal needs to
    react daily to stay meaningful, a leverage-reset overlay must stay daily by construction.
    Declaring it next to the signal that needs it means the strategy's own natural cadence
    travels with it instead of depending on whatever the engine-wide `Settings.rebalance_frequency`
    happens to be set to. Returns `None` when absent/invalid so callers can fall back to their
    own default (e.g. the global setting) -- this only overrides when the strategy explicitly
    opts in.

    `param_grid` comes from an optional module-level `PARAM_GRID = {"NAME": [v1, v2, ...], ...}`
    a strategy can declare alongside a `PARAMS = {"NAME": <default>, ...}` dict it reads its
    tunable constants from (e.g. `PARAMS["FAST"]` instead of a hardcoded local `FAST = 12`) --
    see `analytics/param_walk_forward.py`, which searches this grid per training window instead
    of trusting a single hand-picked value for the whole backtest. `None` when the code declares
    no `PARAM_GRID` (or it isn't a dict) -- a strategy that doesn't opt into this is unaffected.

    `param_overrides` (optional): a `{"NAME": value}` mapping to force onto the strategy's own
    `PARAMS` dict *after* the code runs, so `on_rebalance` (which must read `PARAMS[...]` at
    call time, not capture a local constant once) sees the override on every subsequent call
    without needing to recompile -- this is how `param_walk_forward` evaluates one specific grid
    combination without rewriting the code string per combination.

    `recommended_margin_mode` comes from an optional module-level
    `RECOMMENDED_MARGIN_MODE = "institutional" | "reg_t"` the strategy code can declare -- e.g. a
    genuine dollar-neutral long/short book should declare `"reg_t"` since its short leg has a
    real Reg T/FINRA 4210 margin story worth modeling, while a long-only strategy has no short
    collateral to speak of and is fine under the default `"institutional"` cost convention.
    Purely informational for callers to display/hint with (mirrors `REBALANCE_FREQUENCY`) --
    it never silently overrides an explicit `cost_model.margin_mode` a caller/request already
    set. Returns `None` when absent/invalid so callers fall back to their own default."""

    # `np` is available alongside `pd` so a strategy's per-symbol scoring can use bounded raw
    # numpy instead of chained pandas methods (`.tail().pct_change().dropna().std()` etc), each
    # of which pays fixed per-call overhead regardless of how little data it operates on --
    # measured at a 15-45x runtime difference for otherwise-equivalent per-day scoring logic on
    # a real full-universe backtest (see ENGINE_ISSUES.md).
    namespace: dict[str, Any] = {
        "__builtins__": _SAFE_BUILTINS,
        "pd": pd,
        "np": np,
        "ml": STRATEGY_ML_API,
    }
    try:
        exec(compile(code, "<strategy>", "exec"), namespace)
    except SyntaxError as exc:
        raise StrategyRunError(f"Syntax error in strategy code: {exc}") from exc

    on_rebalance = namespace.get("on_rebalance")
    if on_rebalance is None or not callable(on_rebalance):
        raise StrategyRunError("Strategy code must define a function `on_rebalance(snapshot)`.")

    warmup_days = namespace.get("WARMUP_DAYS", 0)
    if not isinstance(warmup_days, int) or isinstance(warmup_days, bool) or warmup_days < 0:
        warmup_days = 0

    rebalance_frequency = namespace.get("REBALANCE_FREQUENCY")
    if rebalance_frequency not in _VALID_REBALANCE_FREQUENCIES:
        rebalance_frequency = None

    param_grid = namespace.get("PARAM_GRID")
    if not isinstance(param_grid, dict) or not param_grid:
        param_grid = None

    if param_overrides:
        params = namespace.get("PARAMS")
        if isinstance(params, dict):
            params.update(param_overrides)

    recommended_margin_mode = namespace.get("RECOMMENDED_MARGIN_MODE")
    if recommended_margin_mode not in _VALID_MARGIN_MODES:
        recommended_margin_mode = None

    return on_rebalance, warmup_days, rebalance_frequency, param_grid, recommended_margin_mode


def run_strategy_code(
    code: str,
    feed: DataFeed,
    symbols: list[str] | None,
    start: date,
    end: date,
    universe_index: str | None = None,
    lookback_days: int = 0,
    enforce_membership_eligibility: bool = False,
    progress_cb=None,
    rebalance_frequency: str | None = None,
) -> tuple[list[dict[str, Any]], RunDiagnostics]:
    """Calls the compiled `on_rebalance` once per trading day in [start, end] with data
    available up to and including that day. Returns `([{date, weights}, ...], RunDiagnostics)`.

    Provide exactly one of `symbols` (fixed list) or `universe_index` (a Norgate
    watchlist/index name — each day's snapshot is restricted to that day's actual point-in-time
    constituents, same as BacktestEngine.run).

    `lookback_days` (calendar days) pre-rolls price data fetched before `start` so a strategy
    needing history to compute a signal has real bars on its first rebalance day — see
    `BacktestEngine.run`'s docstring for the same mechanism. The *effective* lookback used is
    `max(lookback_days, the strategy's own WARMUP_DAYS)` if the code declares one (see
    `compile_on_rebalance`). The returned records are still only for trading days in
    [start, end].

    `enforce_membership_eligibility` -- see `BacktestEngine.run`'s docstring for the exact
    mechanics (buy-only-if-current-member, sell-only-toward-0 once removed). Applied here too
    so a Strategy Console preview matches what an equivalent `BacktestEngine.run` call would
    actually do."""

    if bool(symbols) == bool(universe_index):
        raise StrategyRunError("Provide exactly one of `symbols` or `universe_index`.")

    start_time = time.perf_counter()
    on_rebalance, code_warmup_days, _code_rebalance_frequency, _param_grid, _code_margin_mode = (
        compile_on_rebalance(code)
    )
    effective_lookback_days = max(lookback_days, code_warmup_days)
    roster = feed.get_universe_symbols(universe_index) if universe_index else symbols
    fetch_start = start - timedelta(days=effective_lookback_days) if effective_lookback_days > 0 else start
    bars_by_symbol = get_eod_bars_bulk(feed, roster, fetch_start, end)

    all_dates: set[pd.Timestamp] = set()
    for bars in bars_by_symbol.values():
        if bars is not None and not bars.empty:
            all_dates.update(bars.index)
    coverage_start = coverage_start_from_bars(bars_by_symbol)
    warmup_resolution = resolve_effective_start(start, coverage_start, effective_lookback_days)
    effective_start = warmup_resolution.effective_start
    start_ts = pd.Timestamp(effective_start)
    trading_days = sorted(d for d in all_dates if d >= start_ts)

    # Loaded once (when the feed supports it) instead of once per trading day — see
    # BacktestEngine.run / ROADMAP.md section D for why the per-day version is slow.
    membership_frame = get_constituents_frame(feed, universe_index) if universe_index else None

    # One vectorized searchsorted per symbol instead of one `.loc[:day]` label lookup per
    # symbol per day -- this used to dominate runtime on a full-index universe (profiled at
    # ~80% of total time on an S&P 500 run). See `precompute_slice_positions`.
    slice_positions = precompute_slice_positions(bars_by_symbol, trading_days)
    fixed_universe = list(bars_by_symbol) if not universe_index else None

    # Point-in-time constituents for every trading day, computed once as a numpy bool scan over
    # the membership matrix instead of one `.loc[day]` + `row.items()` pass (O(days x symbols)
    # pandas row-object churn) per day -- same precompute discipline as `slice_positions`.
    members_by_day = (
        precompute_members_by_day(membership_frame, trading_days)
        if membership_frame is not None
        else None
    )

    # Weekly/monthly strategies only need weights on decision days; running on_rebalance on
    # every session and discarding it afterwards made a monthly strategy over 46 years pay
    # ~21x more strategy calls/allocations than necessary. The simulator still carries each
    # decision-day target forward and executes it on the next trading day (T+1 close).
    if rebalance_frequency in ("weekly", "monthly"):
        from app.engine.rebalance import _rebalance_signal_days

        decision_days = _rebalance_signal_days(trading_days, rebalance_frequency)
        signal_days = [d for d in trading_days if d in decision_days]
    else:
        signal_days = trading_days
    day_indices = {day: i for i, day in enumerate(trading_days)}

    results: list[dict[str, Any]] = []
    prev_weights: dict[str, float] = {}
    total_signal_days = len(signal_days)
    for loop_i, as_of in enumerate(signal_days):
        i = day_indices[as_of]
        as_of_date = as_of.date() if hasattr(as_of, "date") else as_of
        if universe_index:
            if members_by_day is not None:
                current_members = members_by_day[as_of]
            else:
                current_members = feed.get_index_constituents(universe_index, as_of_date)
            current_members = [s for s in current_members if s in bars_by_symbol]
        else:
            current_members = fixed_universe

        if enforce_membership_eligibility and universe_index:
            held = {s for s, w in prev_weights.items() if w != 0.0}
            active_symbols = [s for s in dict.fromkeys([*current_members, *held]) if s in bars_by_symbol]
        else:
            active_symbols = current_members
        snapshot_bars = LazyBars(active_symbols, bars_by_symbol, slice_positions, i)

        snapshot = MarketSnapshot(as_of=as_of_date, bars=snapshot_bars)
        try:
            weights = on_rebalance(snapshot)
        except Exception as exc:
            raise StrategyRunError(
                f"Strategy raised an error on {as_of_date}: {type(exc).__name__}: {exc}"
            ) from exc

        if not isinstance(weights, dict):
            raise StrategyRunError(
                f"on_rebalance must return a dict[str, float], got {type(weights).__name__}"
            )

        if enforce_membership_eligibility and universe_index:
            current_members_set = set(current_members)
            clamped = dict(weights)
            for s, w in weights.items():
                if s in current_members_set:
                    continue
                prior = prev_weights.get(s, 0.0)
                if prior == 0.0:
                    clamped[s] = 0.0
                elif prior > 0:
                    clamped[s] = min(max(w, 0.0), prior)
                else:
                    clamped[s] = max(min(w, 0.0), prior)
            weights = clamped
            prev_weights = weights

        results.append({"date": str(as_of_date), "weights": weights})
        if progress_cb is not None:
            try:
                progress_cb(loop_i + 1, total_signal_days, "Running strategy")
            except Exception:
                pass

    empty_weight_days = sum(1 for r in results if not r["weights"])
    # All-empty weights are valid: `{}` means "hold no securities" (100% cash / cash-parking
    # strategies). The empty_weight_days diagnostic still surfaces a likely insufficient
    # warmup window without rejecting the run.

    diagnostics = RunDiagnostics(
        elapsed_seconds=time.perf_counter() - start_time,
        total_rebalance_days=len(results),
        empty_weight_days=empty_weight_days,
        effective_lookback_days=effective_lookback_days,
        requested_start=warmup_resolution.requested_start.isoformat(),
        effective_start=effective_start.isoformat(),
        data_coverage_start=(
            warmup_resolution.data_coverage_start.isoformat()
            if warmup_resolution.data_coverage_start else None
        ),
        start_adjusted=warmup_resolution.adjusted,
    )
    return results, diagnostics
