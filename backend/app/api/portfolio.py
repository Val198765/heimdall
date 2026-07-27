"""Multi-strategy blending: allocate capital across several alpha sleeves and see the
combined portfolio's performance and risk versus a single beta benchmark. The cost model
(MER, trading costs, financing) is applied once at the blended fund level, not per sleeve —
a fund pays one management fee and finances against its total exposure, not sleeve by sleeve."""

from datetime import date

import pandas as pd
from fastapi import APIRouter
from pydantic import BaseModel, model_validator

from app.analytics.costs import CostModel
from app.analytics.ex_post import compute_metrics
from app.api.schemas import (
    BenchmarkComparison,
    CostTotals,
    LeveragePoint,
    Metrics,
    build_leverage_series,
    compute_benchmark_comparisons,
)
from app.core.risk_free_rates import effective_risk_free_rate
from app.core.settings_store import default_cost_model, load_settings
from app.data.default_feed import default_feed
from app.engine.backtest import apply_cost_model
from app.engine.runner import StrategyRunError
from app.engine.sleeves import SleeveSpec, blend_sleeves, compute_sleeve_returns

router = APIRouter(prefix="/portfolio", tags=["portfolio"])


class SleeveInput(BaseModel):
    name: str
    code: str
    symbols: list[str] | None = None
    universe_index: str | None = None
    weight: float  # capital allocation to this sleeve; sleeves need not sum to 1 (gross leverage)
    lookback_days: int = 0
    # Only meaningful with `universe_index` -- see BacktestEngine.run's docstring. Off by
    # default (today's behavior: a departed name simply disappears from view the day it leaves).
    enforce_membership_eligibility: bool = False

    @model_validator(mode="after")
    def _exactly_one_universe_source(self) -> "SleeveInput":
        if bool(self.symbols) == bool(self.universe_index):
            raise ValueError("Provide exactly one of `symbols` or `universe_index`.")
        return self


class BlendRequest(BaseModel):
    sleeves: list[SleeveInput]
    benchmark_symbol: str
    start: date
    end: date
    cost_model: CostModel | None = None
    compare_benchmark_symbols: list[str] = []


class BlendSeriesPoint(BaseModel):
    date: str
    blended_gross_cum_return: float
    blended_net_cum_return: float
    benchmark_cum_return: float


class SleevePoint(BaseModel):
    date: str
    cum_return: float


class BlendDiagnostics(BaseModel):
    elapsed_seconds: float
    empty_weight_days: int
    effective_lookback_days: int


class BlendResponse(BaseModel):
    ok: bool
    capital_allocation_leverage: float = 0.0  # sum(|sleeve weight|) — capital allocated, not trading exposure
    series: list[BlendSeriesPoint] = []
    sleeve_series: dict[str, list[SleevePoint]] = {}
    gross_metrics: Metrics | None = None
    net_metrics: Metrics | None = None
    cost_totals: CostTotals | None = None
    leverage_series: list[LeveragePoint] = []
    additional_benchmarks: list[BenchmarkComparison] = []
    diagnostics: BlendDiagnostics | None = None
    error: str | None = None


@router.post("/backtest", response_model=BlendResponse)
def run_portfolio_backtest(request: BlendRequest) -> BlendResponse:
    if not request.sleeves:
        return BlendResponse(ok=False, error="Add at least one sleeve.")

    settings = load_settings()

    try:
        sleeve_results, benchmark_returns = compute_sleeve_returns(
            [
                SleeveSpec(
                    s.name, s.code, s.symbols, s.universe_index, s.lookback_days,
                    s.enforce_membership_eligibility,
                )
                for s in request.sleeves
            ],
            request.benchmark_symbol,
            request.start,
            request.end,
            default_feed,
            rebalance_frequency=settings.rebalance_frequency,
        )
    except StrategyRunError as exc:
        return BlendResponse(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return BlendResponse(ok=False, error=str(exc))

    weights = pd.Series({s.name: s.weight for s in request.sleeves})
    capital_allocation_leverage = float(weights.abs().sum())

    blended_gross, blended_turnover, blended_leverage, blended_long, blended_short = blend_sleeves(
        sleeve_results, weights
    )
    benchmark_returns = benchmark_returns.reindex(blended_gross.index).fillna(0)

    cost_model = request.cost_model or default_cost_model(settings)
    net_returns, nav, revolver_draw, cost_totals = apply_cost_model(
        blended_gross, blended_turnover, blended_leverage, cost_model,
        long_exposure=blended_long, short_exposure=blended_short,
    )

    gross_cum = (1 + blended_gross).cumprod() - 1
    net_cum = (1 + net_returns).cumprod() - 1
    benchmark_cum = (1 + benchmark_returns).cumprod() - 1

    # Zip pre-aligned arrays instead of per-day `.loc[d]` label lookups -- same anti-pattern
    # already fixed in api/backtest.py, see ENGINE_ISSUES.md.
    series = [
        BlendSeriesPoint(
            date=str(d.date()),
            blended_gross_cum_return=float(g),
            blended_net_cum_return=float(n),
            benchmark_cum_return=float(b),
        )
        for d, g, n, b in zip(
            gross_cum.index, gross_cum.to_numpy(), net_cum.to_numpy(), benchmark_cum.to_numpy()
        )
    ]

    sleeve_series = {}
    for name, result in sleeve_results.items():
        cum = (1 + result.portfolio_returns.fillna(0)).cumprod() - 1
        sleeve_series[name] = [
            SleevePoint(date=str(d.date()), cum_return=float(c))
            for d, c in zip(cum.index, cum.to_numpy())
        ]

    risk_free = effective_risk_free_rate(settings.risk_free_rate)
    gross_metrics = Metrics(**compute_metrics(blended_gross, benchmark_returns, risk_free))
    net_metrics = Metrics(**compute_metrics(net_returns, benchmark_returns, risk_free))

    additional_benchmarks = compute_benchmark_comparisons(
        default_feed, request.compare_benchmark_symbols, net_returns, risk_free
    )

    diagnostics = BlendDiagnostics(
        elapsed_seconds=sum(r.elapsed_seconds for r in sleeve_results.values()),
        empty_weight_days=sum(r.empty_weight_days for r in sleeve_results.values()),
        effective_lookback_days=max((r.effective_lookback_days for r in sleeve_results.values()), default=0),
    )

    return BlendResponse(
        ok=True,
        capital_allocation_leverage=capital_allocation_leverage,
        series=series,
        sleeve_series=sleeve_series,
        gross_metrics=gross_metrics,
        net_metrics=net_metrics,
        cost_totals=CostTotals(**cost_totals),
        leverage_series=build_leverage_series(nav, blended_leverage, revolver_draw),
        additional_benchmarks=additional_benchmarks,
        diagnostics=diagnostics,
    )
