from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel

from app.analytics.ex_post import compute_metrics
from app.data.default_feed import default_feed
from app.engine.backtest import BacktestEngine
from app.engine.runner import CodeStrategy, StrategyRunError, compile_on_rebalance

router = APIRouter(prefix="/backtest", tags=["backtest"])


class RunBacktestRequest(BaseModel):
    code: str
    symbols: list[str]
    benchmark_symbol: str
    start: date
    end: date


class SeriesPoint(BaseModel):
    date: str
    portfolio_cum_return: float
    benchmark_cum_return: float


class BacktestMetrics(BaseModel):
    information_ratio: float | None
    tracking_error: float | None
    active_return_annualized: float | None
    hit_rate: float | None
    max_drawdown: float | None
    sharpe: float | None
    benchmark_sharpe: float | None


class RunBacktestResponse(BaseModel):
    ok: bool
    series: list[SeriesPoint] = []
    metrics: BacktestMetrics | None = None
    error: str | None = None


@router.post("/run", response_model=RunBacktestResponse)
def run_backtest(request: RunBacktestRequest) -> RunBacktestResponse:
    try:
        strategy = CodeStrategy(compile_on_rebalance(request.code))
        engine = BacktestEngine(default_feed)
        result = engine.run(
            strategy, request.symbols, request.benchmark_symbol, request.start, request.end
        )
    except StrategyRunError as exc:
        return RunBacktestResponse(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return RunBacktestResponse(ok=False, error=str(exc))

    portfolio_cum = (1 + result.portfolio_returns.fillna(0)).cumprod() - 1
    benchmark_cum = (1 + result.benchmark_returns.fillna(0)).cumprod() - 1

    series = [
        SeriesPoint(
            date=str(d.date()),
            portfolio_cum_return=float(portfolio_cum.loc[d]),
            benchmark_cum_return=float(benchmark_cum.loc[d]),
        )
        for d in portfolio_cum.index
    ]

    metrics = BacktestMetrics(**compute_metrics(result.portfolio_returns, result.benchmark_returns))

    return RunBacktestResponse(ok=True, series=series, metrics=metrics)
