"""Shared rebalance-calendar helper used by the accounting engine and strategy runner."""

from __future__ import annotations

import pandas as pd


def _rebalance_signal_days(signal_days: list[pd.Timestamp], frequency: str) -> set[pd.Timestamp]:
    """Which of `signal_days` the strategy is actually asked for new weights on -- the rest
    hold the prior rebalance's target weights unchanged (zero turnover, no new cost) rather
    than re-querying the strategy every single trading day regardless of `frequency`. Picks the
    first trading day of each new week/month as the decision day (signal on day N, execute N+1
    per the engine's two-day timing model)."""
    if frequency == "daily" or not signal_days:
        return set(signal_days)
    if frequency == "weekly":
        def period(d: pd.Timestamp) -> tuple[int, int]:
            iso = d.isocalendar()
            return (iso[0], iso[1])
    elif frequency == "monthly":
        def period(d: pd.Timestamp) -> tuple[int, int]:
            return (d.year, d.month)
    else:
        raise ValueError(f"Unknown rebalance_frequency: {frequency!r}")

    rebalance_days = {signal_days[0]}
    for prev_day, day in zip(signal_days, signal_days[1:]):
        if period(day) != period(prev_day):
            rebalance_days.add(day)
    return rebalance_days
