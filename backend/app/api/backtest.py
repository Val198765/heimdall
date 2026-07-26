from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel, model_validator

from app.analytics.costs import CostModel
from app.analytics.ex_post import compute_metrics
from app.api.schemas import CostTotals, LeveragePoint, Metrics, build_leverage_series
from app.core.risk_free_rates import effective_risk_free_rate
from app.core.settings_store import default_cost_model, load_settings
from app.data.default_feed import default_feed
from app.engine.backtest import BacktestEngine
from app.engine.runner import CodeStrategy, StrategyRunError, compile_on_rebalance

router = APIRouter(prefix="/backtest", tags=["backtest"])


class RunBacktestRequest(BaseModel):
    code: str
    symbols: list[str] | None = None
    universe_index: str | None = None
    benchmark_symbol: str
    start: date
    end: date
    cost_model: CostModel | None = None
    whole_shares: bool = False
    min_cash_pct: float = 0.0
    max_gross_leverage: float = 1.0

    @model_validator(mode="after")
    def _exactly_one_universe_source(self) -> "RunBacktestRequest":
        if bool(self.symbols) == bool(self.universe_index):
            raise ValueError("Provide exactly one of `symbols` or `universe_index`.")
        return self


class SeriesPoint(BaseModel):
    date: str
    gross_cum_return: float
    net_cum_return: float
    benchmark_cum_return: float


class RunBacktestResponse(BaseModel):
    ok: bool
    series: list[SeriesPoint] = []
    gross_metrics: Metrics | None = None
    net_metrics: Metrics | None = None
    cost_totals: CostTotals | None = None
    leverage_series: list[LeveragePoint] = []
    error: str | None = None


@router.post("/run", response_model=RunBacktestResponse)
def run_backtest(request: RunBacktestRequest) -> RunBacktestResponse:
    settings = load_settings()
    cost_model = request.cost_model or default_cost_model(settings)

    try:
        strategy = CodeStrategy(compile_on_rebalance(request.code))
        engine = BacktestEngine(default_feed)
        result = engine.run(
            strategy,
            universe=request.symbols,
            benchmark_symbol=request.benchmark_symbol,
            start=request.start,
            end=request.end,
            universe_index=request.universe_index,
            cost_model=cost_model,
            whole_shares=request.whole_shares,
            min_cash_pct=request.min_cash_pct,
            max_gross_leverage=request.max_gross_leverage,
            rebalance_frequency=settings.rebalance_frequency,
        )
    except StrategyRunError as exc:
        return RunBacktestResponse(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return RunBacktestResponse(ok=False, error=str(exc))

    gross_cum = (1 + result.portfolio_returns.fillna(0)).cumprod() - 1
    net_cum = (1 + result.net_returns.fillna(0)).cumprod() - 1
    benchmark_cum = (1 + result.benchmark_returns.fillna(0)).cumprod() - 1

    series = [
        SeriesPoint(
            date=str(d.date()),
            gross_cum_return=float(gross_cum.loc[d]),
            net_cum_return=float(net_cum.loc[d]),
            benchmark_cum_return=float(benchmark_cum.loc[d]),
        )
        for d in gross_cum.index
    ]

    risk_free = effective_risk_free_rate(settings.risk_free_rate)
    gross_metrics = Metrics(**compute_metrics(result.portfolio_returns, result.benchmark_returns, risk_free))
    net_metrics = Metrics(**compute_metrics(result.net_returns, result.benchmark_returns, risk_free))
    cost_totals = CostTotals(**result.cost_totals) if result.cost_totals else None
    leverage_series = build_leverage_series(result.nav, result.leverage_ratio, result.revolver_draw)

    return RunBacktestResponse(
        ok=True,
        series=series,
        gross_metrics=gross_metrics,
        net_metrics=net_metrics,
        cost_totals=cost_totals,
        leverage_series=leverage_series,
    )
