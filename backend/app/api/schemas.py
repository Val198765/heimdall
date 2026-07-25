"""Response shapes shared by /backtest, /portfolio, and /risk — kept in one place so the
three endpoints report gross/net metrics and cost breakdowns identically."""

from __future__ import annotations

import pandas as pd
from pydantic import BaseModel


class Metrics(BaseModel):
    information_ratio: float | None
    tracking_error: float | None
    active_return_annualized: float | None
    hit_rate: float | None
    max_drawdown: float | None
    sharpe: float | None
    benchmark_sharpe: float | None


class CostTotals(BaseModel):
    total_commission: float
    total_slippage: float
    total_financing: float
    total_mer: float
    trading_expense_ratio_annualized: float
    financing_expense_ratio_annualized: float
    mer_realized_annualized: float
    total_expense_ratio_annualized: float


class LeveragePoint(BaseModel):
    date: str
    nav: float
    leverage_ratio: float
    revolver_draw: float


def build_leverage_series(
    nav: pd.Series, leverage_ratio: pd.Series, revolver_draw: pd.Series
) -> list[LeveragePoint]:
    return [
        LeveragePoint(
            date=str(d.date()),
            nav=float(nav.loc[d]),
            leverage_ratio=float(leverage_ratio.loc[d]),
            revolver_draw=float(revolver_draw.loc[d]),
        )
        for d in nav.index
    ]
