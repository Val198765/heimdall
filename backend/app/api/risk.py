"""Bounds-constrained mean-variance optimizer: given a set of alpha sleeves and a risk
profile, solve for the allocation that would have been mean-variance efficient historically,
subject to per-sleeve weight bounds and a gross leverage cap."""

from datetime import date

import pandas as pd
from fastapi import APIRouter
from pydantic import BaseModel

from app.analytics.ex_post import compute_metrics
from app.analytics.optimizer import efficient_frontier, mean_variance_weights, portfolio_stats
from app.data.default_feed import default_feed
from app.engine.runner import StrategyRunError
from app.engine.sleeves import SleeveSpec, compute_sleeve_returns

router = APIRouter(prefix="/risk", tags=["risk"])


class SleeveBoundsInput(BaseModel):
    name: str
    code: str
    symbols: list[str]
    min_weight: float = 0.0
    max_weight: float = 1.0


class OptimizeRequest(BaseModel):
    sleeves: list[SleeveBoundsInput]
    benchmark_symbol: str
    start: date
    end: date
    max_gross_leverage: float = 1.0
    risk_aversion: float = 3.0


class OptimizeSeriesPoint(BaseModel):
    date: str
    blended_cum_return: float
    benchmark_cum_return: float


class FrontierPoint(BaseModel):
    risk_aversion: float
    expected_return_annualized: float
    volatility_annualized: float


class OptimizeMetrics(BaseModel):
    information_ratio: float | None
    tracking_error: float | None
    active_return_annualized: float | None
    hit_rate: float | None
    max_drawdown: float | None
    sharpe: float | None
    benchmark_sharpe: float | None


class OptimizeResponse(BaseModel):
    ok: bool
    weights: dict[str, float] = {}
    expected_return_annualized: float = 0.0
    volatility_annualized: float = 0.0
    series: list[OptimizeSeriesPoint] = []
    metrics: OptimizeMetrics | None = None
    frontier: list[FrontierPoint] = []
    error: str | None = None


@router.post("/optimize", response_model=OptimizeResponse)
def optimize_portfolio(request: OptimizeRequest) -> OptimizeResponse:
    if not request.sleeves:
        return OptimizeResponse(ok=False, error="Add at least one sleeve.")

    try:
        sleeve_returns, benchmark_returns = compute_sleeve_returns(
            [SleeveSpec(s.name, s.code, s.symbols) for s in request.sleeves],
            request.benchmark_symbol,
            request.start,
            request.end,
            default_feed,
        )
    except StrategyRunError as exc:
        return OptimizeResponse(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return OptimizeResponse(ok=False, error=str(exc))

    returns_frame = pd.DataFrame(sleeve_returns).fillna(0)
    mu = returns_frame.mean()
    cov = returns_frame.cov()
    bounds = {s.name: (s.min_weight, s.max_weight) for s in request.sleeves}

    weights = mean_variance_weights(mu, cov, bounds, request.max_gross_leverage, request.risk_aversion)
    expected_return, volatility = portfolio_stats(weights, mu, cov)

    blended_returns = (returns_frame * weights).sum(axis=1)
    benchmark_returns = benchmark_returns.reindex(blended_returns.index).fillna(0)

    blended_cum = (1 + blended_returns).cumprod() - 1
    benchmark_cum = (1 + benchmark_returns).cumprod() - 1

    series = [
        OptimizeSeriesPoint(
            date=str(d.date()),
            blended_cum_return=float(blended_cum.loc[d]),
            benchmark_cum_return=float(benchmark_cum.loc[d]),
        )
        for d in blended_cum.index
    ]

    metrics = OptimizeMetrics(**compute_metrics(blended_returns, benchmark_returns))
    frontier = efficient_frontier(mu, cov, bounds, request.max_gross_leverage, n_points=12)

    return OptimizeResponse(
        ok=True,
        weights=weights.to_dict(),
        expected_return_annualized=expected_return * 252,
        volatility_annualized=volatility * (252**0.5),
        series=series,
        metrics=metrics,
        frontier=[
            FrontierPoint(
                risk_aversion=p["risk_aversion"],
                expected_return_annualized=p["expected_return_annualized"],
                volatility_annualized=p["volatility_annualized"],
            )
            for p in frontier
        ],
    )
