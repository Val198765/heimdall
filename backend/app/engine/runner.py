"""Executes user-submitted strategy code against real Norgate data.

Trust model: this terminal is operated by an authorized institutional client running their
own code (the whole point is "run custom code, including live") — this is a Jupyter/QuantConnect-
style trusted-operator research console, not a multi-tenant sandbox for untrusted strangers.
Builtins are still trimmed to remove the most obviously unnecessary/dangerous ones (file I/O,
process control, dynamic imports) as a baseline, but this does not provide hard isolation:
a determined user can still exhaust memory/CPU or reach the filesystem via allowed builtins.
If this terminal is ever exposed to code from users you don't fully trust, this must move to
subprocess/container isolation with real resource limits before that happens.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from app.data.feed import DataFeed, get_constituents_frame, get_eod_bars_bulk
from app.engine.strategy import LazyBars, MarketSnapshot, precompute_slice_positions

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


_SAFE_BUILTINS = _resolve_builtins()


class StrategyRunError(Exception):
    pass


class CodeStrategy:
    """Adapts a compiled `on_rebalance` function into the Strategy protocol the
    BacktestEngine expects."""

    def __init__(self, on_rebalance) -> None:
        self._on_rebalance = on_rebalance

    def on_rebalance(self, snapshot: MarketSnapshot) -> dict[str, float]:
        return self._on_rebalance(snapshot)


def compile_on_rebalance(code: str):
    """Compiles `code` (must define `on_rebalance(snapshot) -> dict[str, float]`) with the
    trimmed builtins namespace, and returns the callable. Shared by the strategy console,
    single-strategy backtests, and multi-strategy portfolio blends."""

    namespace: dict[str, Any] = {"__builtins__": _SAFE_BUILTINS, "pd": pd}
    try:
        exec(compile(code, "<strategy>", "exec"), namespace)
    except SyntaxError as exc:
        raise StrategyRunError(f"Syntax error in strategy code: {exc}") from exc

    on_rebalance = namespace.get("on_rebalance")
    if on_rebalance is None or not callable(on_rebalance):
        raise StrategyRunError("Strategy code must define a function `on_rebalance(snapshot)`.")
    return on_rebalance


def run_strategy_code(
    code: str,
    feed: DataFeed,
    symbols: list[str] | None,
    start: date,
    end: date,
    universe_index: str | None = None,
) -> list[dict[str, Any]]:
    """Calls the compiled `on_rebalance` once per trading day in [start, end] with data
    available up to and including that day. Returns a list of {date, weights} records.

    Provide exactly one of `symbols` (fixed list) or `universe_index` (a Norgate
    watchlist/index name — each day's snapshot is restricted to that day's actual point-in-time
    constituents, same as BacktestEngine.run)."""

    if bool(symbols) == bool(universe_index):
        raise StrategyRunError("Provide exactly one of `symbols` or `universe_index`.")

    on_rebalance = compile_on_rebalance(code)
    roster = feed.get_universe_symbols(universe_index) if universe_index else symbols
    bars_by_symbol = get_eod_bars_bulk(feed, roster, start, end)

    all_dates: set[pd.Timestamp] = set()
    for bars in bars_by_symbol.values():
        if bars is not None and not bars.empty:
            all_dates.update(bars.index)
    trading_days = sorted(all_dates)

    # Loaded once (when the feed supports it) instead of once per trading day — see
    # BacktestEngine.run / ROADMAP.md section D for why the per-day version is slow.
    membership_frame = get_constituents_frame(feed, universe_index) if universe_index else None

    # One vectorized searchsorted per symbol instead of one `.loc[:day]` label lookup per
    # symbol per day -- this used to dominate runtime on a full-index universe (profiled at
    # ~80% of total time on an S&P 500 run). See `precompute_slice_positions`.
    slice_positions = precompute_slice_positions(bars_by_symbol, trading_days)

    results: list[dict[str, Any]] = []
    for i, as_of in enumerate(trading_days):
        as_of_date = as_of.date() if hasattr(as_of, "date") else as_of
        if universe_index:
            if membership_frame is not None:
                active_symbols = (
                    [s for s, v in membership_frame.loc[as_of].items() if v == 1]
                    if as_of in membership_frame.index
                    else []
                )
            else:
                active_symbols = feed.get_index_constituents(universe_index, as_of_date)
            active_symbols = [s for s in active_symbols if s in bars_by_symbol]
        else:
            active_symbols = list(bars_by_symbol)
        snapshot_bars = LazyBars(active_symbols, bars_by_symbol, slice_positions, i)

        snapshot = MarketSnapshot(as_of=as_of_date, bars=snapshot_bars)
        try:
            weights = on_rebalance(snapshot)
        except Exception as exc:
            raise StrategyRunError(f"Strategy raised an error on {as_of_date}: {exc}") from exc

        if not isinstance(weights, dict):
            raise StrategyRunError(
                f"on_rebalance must return a dict[str, float], got {type(weights).__name__}"
            )

        results.append({"date": str(as_of_date), "weights": weights})

    return results
