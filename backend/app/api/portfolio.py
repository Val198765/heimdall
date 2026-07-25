"""Multi-strategy blending: allocate capital across several alpha sleeves and see the
combined portfolio's performance and risk versus a single beta benchmark."""

from datetime import date

import pandas as pd
from fastapi import APIRouter
from pydantic import BaseModel

from app.analytics.ex_post import compute_metrics
from app.data.default_feed import default_feed
from app.engine.runner import StrategyRunError
from app.engine.sleeves import SleeveSpec, compute_sleeve_returns

router = APIRouter(prefix="/portfolio", tags=["portfolio"])


class SleeveInput(BaseModel):
    name: str
    code: str
    symbols: list[str]
    weight: float  # capital allocation to this sleeve; sleeves need not sum to 1 (gross leverage)


class BlendRequest(BaseModel):
    sleeves: list[SleeveInput]
    benchmark_symbol: str
    start: date
    end: date


class BlendSeriesPoint(BaseModel):
    date: str
    blended_cum_return: float
    benchmark_cum_return: float


class SleevePoint(BaseModel):
    date: str
    cum_return: float


class BlendMetrics(BaseModel):
    information_ratio: float | None
    tracking_error: float | None
    active_return_annualized: float | None
    hit_rate: float | None
    max_drawdown: float | None
    sharpe: float | None
    benchmark_sharpe: float | None


class BlendResponse(BaseModel):
    ok: bool
    gross_leverage: float = 0.0
    series: list[BlendSeriesPoint] = []
    sleeve_series: dict[str, list[SleevePoint]] = {}
    metrics: BlendMetrics | None = None
    error: str | None = None


@router.post("/backtest", response_model=BlendResponse)
def run_portfolio_backtest(request: BlendRequest) -> BlendResponse:
    if not request.sleeves:
        return BlendResponse(ok=False, error="Add at least one sleeve.")

    try:
        sleeve_returns, benchmark_returns = compute_sleeve_returns(
            [SleeveSpec(s.name, s.code, s.symbols) for s in request.sleeves],
            request.benchmark_symbol,
            request.start,
            request.end,
            default_feed,
        )
    except StrategyRunError as exc:
        return BlendResponse(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return BlendResponse(ok=False, error=str(exc))

    returns_frame = pd.DataFrame(sleeve_returns).fillna(0)
    weights = pd.Series({s.name: s.weight for s in request.sleeves})
    gross_leverage = float(weights.abs().sum())

    blended_returns = (returns_frame * weights).sum(axis=1)
    benchmark_returns = benchmark_returns.reindex(blended_returns.index).fillna(0)

    blended_cum = (1 + blended_returns).cumprod() - 1
    benchmark_cum = (1 + benchmark_returns).cumprod() - 1

    series = [
        BlendSeriesPoint(
            date=str(d.date()),
            blended_cum_return=float(blended_cum.loc[d]),
            benchmark_cum_return=float(benchmark_cum.loc[d]),
        )
        for d in blended_cum.index
    ]

    sleeve_series = {}
    for name, returns in sleeve_returns.items():
        cum = (1 + returns.fillna(0)).cumprod() - 1
        sleeve_series[name] = [
            SleevePoint(date=str(d.date()), cum_return=float(cum.loc[d])) for d in cum.index
        ]

    metrics = BlendMetrics(**compute_metrics(blended_returns, benchmark_returns))

    return BlendResponse(
        ok=True,
        gross_leverage=gross_leverage,
        series=series,
        sleeve_series=sleeve_series,
        metrics=metrics,
    )
