"""Bounds-constrained mean-variance optimizer: given a set of alpha sleeves and a risk
profile, solve for the allocation that would have been mean-variance efficient historically,
subject to per-sleeve weight bounds and a gross leverage cap. The optimizer works on gross
sleeve returns (asset-level return characteristics); the cost model is applied afterward to
the resulting blended portfolio, same as Portfolio Builder — one MER/financing line for the
whole fund, not per sleeve."""

from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel, model_validator

from app.analytics.costs import CostModel
from app.analytics.ex_post import compute_metrics
from app.analytics.optimizer import efficient_frontier, mean_variance_weights, portfolio_stats
from app.api.schemas import CostTotals, LeveragePoint, Metrics, build_leverage_series
from app.core.settings_store import default_cost_model, load_settings
from app.data.default_feed import default_feed
from app.engine.backtest import apply_cost_model
from app.engine.runner import StrategyRunError
from app.engine.sleeves import SleeveSpec, blend_sleeves, compute_sleeve_returns, sleeve_returns_frame

router = APIRouter(prefix="/risk", tags=["risk"])


class SleeveBoundsInput(BaseModel):
    name: str
    code: str
    symbols: list[str] | None = None
    universe_index: str | None = None
    min_weight: float = 0.0
    max_weight: float = 1.0

    @model_validator(mode="after")
    def _exactly_one_universe_source(self) -> "SleeveBoundsInput":
        if bool(self.symbols) == bool(self.universe_index):
            raise ValueError("Provide exactly one of `symbols` or `universe_index`.")
        return self


class OptimizeRequest(BaseModel):
    sleeves: list[SleeveBoundsInput]
    benchmark_symbol: str
    start: date
    end: date
    max_gross_leverage: float = 1.0
    risk_aversion: float = 3.0
    cost_model: CostModel | None = None


class OptimizeSeriesPoint(BaseModel):
    date: str
    blended_gross_cum_return: float
    blended_net_cum_return: float
    benchmark_cum_return: float


class FrontierPoint(BaseModel):
    risk_aversion: float
    expected_return_annualized: float
    volatility_annualized: float


class OptimizeResponse(BaseModel):
    ok: bool
    weights: dict[str, float] = {}
    expected_return_annualized: float = 0.0
    volatility_annualized: float = 0.0
    series: list[OptimizeSeriesPoint] = []
    gross_metrics: Metrics | None = None
    net_metrics: Metrics | None = None
    cost_totals: CostTotals | None = None
    leverage_series: list[LeveragePoint] = []
    frontier: list[FrontierPoint] = []
    error: str | None = None


@router.post("/optimize", response_model=OptimizeResponse)
def optimize_portfolio(request: OptimizeRequest) -> OptimizeResponse:
    if not request.sleeves:
        return OptimizeResponse(ok=False, error="Add at least one sleeve.")

    try:
        sleeve_results, benchmark_returns = compute_sleeve_returns(
            [
                SleeveSpec(s.name, s.code, s.symbols, s.universe_index)
                for s in request.sleeves
            ],
            request.benchmark_symbol,
            request.start,
            request.end,
            default_feed,
        )
    except StrategyRunError as exc:
        return OptimizeResponse(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return OptimizeResponse(ok=False, error=str(exc))

    returns_frame = sleeve_returns_frame(sleeve_results)
    mu = returns_frame.mean()
    cov = returns_frame.cov()
    bounds = {s.name: (s.min_weight, s.max_weight) for s in request.sleeves}

    weights = mean_variance_weights(mu, cov, bounds, request.max_gross_leverage, request.risk_aversion)
    expected_return, volatility = portfolio_stats(weights, mu, cov)

    blended_gross, blended_turnover, blended_leverage = blend_sleeves(sleeve_results, weights)
    benchmark_returns = benchmark_returns.reindex(blended_gross.index).fillna(0)

    cost_model = request.cost_model or default_cost_model(load_settings())
    net_returns, nav, revolver_draw, cost_totals = apply_cost_model(
        blended_gross, blended_turnover, blended_leverage, cost_model
    )

    gross_cum = (1 + blended_gross).cumprod() - 1
    net_cum = (1 + net_returns).cumprod() - 1
    benchmark_cum = (1 + benchmark_returns).cumprod() - 1

    series = [
        OptimizeSeriesPoint(
            date=str(d.date()),
            blended_gross_cum_return=float(gross_cum.loc[d]),
            blended_net_cum_return=float(net_cum.loc[d]),
            benchmark_cum_return=float(benchmark_cum.loc[d]),
        )
        for d in gross_cum.index
    ]

    gross_metrics = Metrics(**compute_metrics(blended_gross, benchmark_returns))
    net_metrics = Metrics(**compute_metrics(net_returns, benchmark_returns))
    frontier = efficient_frontier(mu, cov, bounds, request.max_gross_leverage, n_points=12)

    return OptimizeResponse(
        ok=True,
        weights=weights.to_dict(),
        expected_return_annualized=expected_return * 252,
        volatility_annualized=volatility * (252**0.5),
        series=series,
        gross_metrics=gross_metrics,
        net_metrics=net_metrics,
        cost_totals=CostTotals(**cost_totals),
        leverage_series=build_leverage_series(nav, blended_leverage, revolver_draw),
        frontier=[
            FrontierPoint(
                risk_aversion=p["risk_aversion"],
                expected_return_annualized=p["expected_return_annualized"],
                volatility_annualized=p["volatility_annualized"],
            )
            for p in frontier
        ],
    )
