"""Small response schemas shared across active API modules."""

from __future__ import annotations

from pydantic import BaseModel


class Metrics(BaseModel):
    information_ratio: float | None
    tracking_error: float | None
    active_return_annualized: float | None
    hit_rate: float | None
    max_drawdown: float | None
    max_drawdown_duration_days: int | None = None
    ulcer_index: float | None = None
    sharpe: float | None
    benchmark_sharpe: float | None
    sortino: float | None = None
    calmar: float | None = None
    omega: float | None = None
    skewness: float | None = None
    kurtosis: float | None = None
    historical_var_95: float | None = None
    historical_cvar_95: float | None = None
    jensens_alpha: float | None = None
    beta: float | None = None
    up_capture: float | None = None
    down_capture: float | None = None
    appraisal_ratio: float | None = None
    correlation: float | None = None
    r_squared: float | None = None
    treynor_ratio: float | None = None
    m2_absolute: float | None = None
    m2_alpha: float | None = None
