"""Warmup-aware effective backtest start-date resolution.

Requirement: when a user requests a start date, strategy warmup history should be fetched
*before* that date so trading begins immediately. If the data source has no history that far
back, the effective simulation start moves forward until enough warmup history exists, instead
of baking a flat/no-trade prefix into the result.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Mapping

import pandas as pd


@dataclass(frozen=True)
class WarmupResolution:
    requested_start: date
    effective_start: date
    data_coverage_start: date | None
    warmup_days: int

    @property
    def adjusted(self) -> bool:
        return self.effective_start > self.requested_start

    def as_dict(self) -> dict[str, Any]:
        return {
            "requested_start": self.requested_start.isoformat(),
            "effective_start": self.effective_start.isoformat(),
            "data_coverage_start": (
                self.data_coverage_start.isoformat() if self.data_coverage_start else None
            ),
            "warmup_days": int(self.warmup_days),
            "start_adjusted": self.adjusted,
        }


def coverage_start_from_bars(
    bars_by_symbol: Mapping[str, pd.DataFrame],
    *,
    quantile: float = 0.25,
) -> date | None:
    """Robust estimate of when the fetched universe has usable history.

    Every fetched frame is already trimmed to the requested fetch window. Some symbols may
    list later than others; using a lower-quartile start date avoids a single very old or very
    new symbol dominating the whole-book warmup decision.
    """
    starts: list[date] = []
    for frame in bars_by_symbol.values():
        if frame is None or frame.empty:
            continue
        try:
            idx = pd.to_datetime(frame.index)
            if len(idx) == 0:
                continue
            starts.append(pd.Timestamp(idx.min()).date())
        except Exception:  # noqa: BLE001 - malformed optional frame, ignore coverage
            continue
    if not starts:
        return None
    starts.sort()
    if len(starts) == 1:
        return starts[0]
    pos = int(max(0, min(len(starts) - 1, round((len(starts) - 1) * quantile))))
    return starts[pos]


def resolve_effective_start(
    requested_start: date,
    data_coverage_start: date | None,
    warmup_days: int,
) -> WarmupResolution:
    """Return the earliest start date with full warmup history available.

    ``warmup_days`` follows the existing calendar-day convention used by ``lookback_days`` /
    ``WARMUP_DAYS``. If fetched data already covers ``requested_start - warmup_days``, the
    requested start is preserved; otherwise the start shifts forward to
    ``data_coverage_start + warmup_days``.
    """
    w = max(0, int(warmup_days or 0))
    if data_coverage_start is None:
        return WarmupResolution(requested_start, requested_start, None, w)
    required = data_coverage_start + timedelta(days=w) if w > 0 else data_coverage_start
    effective = max(requested_start, required)
    return WarmupResolution(requested_start, effective, data_coverage_start, w)
