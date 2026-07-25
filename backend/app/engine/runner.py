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

from app.data.feed import DataFeed
from app.engine.strategy import MarketSnapshot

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
    symbols: list[str],
    start: date,
    end: date,
) -> list[dict[str, Any]]:
    """Calls the compiled `on_rebalance` once per trading day in [start, end] with data
    available up to and including that day. Returns a list of {date, weights} records."""

    on_rebalance = compile_on_rebalance(code)
    bars_by_symbol = {s: feed.get_eod_bars(s, start, end) for s in symbols}

    all_dates: set[pd.Timestamp] = set()
    for bars in bars_by_symbol.values():
        all_dates.update(bars.index)
    trading_days = sorted(all_dates)

    results: list[dict[str, Any]] = []
    for as_of in trading_days:
        snapshot = MarketSnapshot(
            as_of=as_of.date() if hasattr(as_of, "date") else as_of,
            bars={s: df.loc[:as_of] for s, df in bars_by_symbol.items()},
        )
        try:
            weights = on_rebalance(snapshot)
        except Exception as exc:
            raise StrategyRunError(f"Strategy raised an error on {as_of.date()}: {exc}") from exc

        if not isinstance(weights, dict):
            raise StrategyRunError(
                f"on_rebalance must return a dict[str, float], got {type(weights).__name__}"
            )

        results.append({"date": str(as_of.date()), "weights": weights})

    return results
