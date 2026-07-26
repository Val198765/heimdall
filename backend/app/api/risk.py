"""Bounds-constrained mean-variance optimizer: given a set of alpha sleeves and a risk
profile, solve for the allocation that would have been mean-variance efficient historically,
subject to per-sleeve weight bounds and a gross leverage cap. The optimizer works on gross
sleeve returns (asset-level return characteristics); the cost model is applied afterward to
the resulting blended portfolio, same as Portfolio Builder — one MER/financing line for the
whole fund, not per sleeve."""

from datetime import date

import pandas as pd
from fastapi import APIRouter
from pydantic import BaseModel, model_validator

from app.analytics.black_litterman import blend_views, equilibrium_returns
from app.analytics.costs import CostModel
from app.analytics.ex_ante import forecast_tracking_error, forecast_var, shrinkage_covariance
from app.analytics.ex_post import compute_metrics
from app.analytics.fundamental_law import (
    breadth,
    effective_breadth,
    fundamental_law_ir,
    information_coefficient,
    transfer_coefficient,
)
from app.analytics.optimizer import (
    efficient_frontier,
    mean_variance_weights,
    portfolio_stats,
    resampled_frontier,
    risk_budgeted_weights,
)
from app.analytics.stress_testing import run_stress_tests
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
from app.data.feed import get_eod_bars_bulk
from app.engine.backtest import BacktestResult, apply_cost_model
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
    lookback_days: int = 0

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
    # When set, switches from the `risk_aversion` mean-variance mode to risk-budgeted mode:
    # maximize expected return subject to forecasted (ex ante, shrinkage-covariance) tracking
    # error <= this value (annualized), instead of trading return against variance via a bare
    # aversion scalar.
    target_tracking_error: float | None = None
    cost_model: CostModel | None = None
    compare_benchmark_symbols: list[str] = []
    # Black-Litterman: when `sleeve_views` is non-empty, the return estimate fed into whichever
    # objective (risk_aversion / target_tracking_error) is chosen above switches from the raw
    # sample mean to the Black-Litterman posterior -- see analytics/black_litterman.py. Each
    # view is an annualized expected-return override for one sleeve (e.g. 0.03 for "+3%/yr");
    # `view_confidence` (0-1, default 0.5) sets how strongly that view pulls away from the
    # equilibrium prior. A sleeve absent from `sleeve_views` keeps its equilibrium return.
    sleeve_views: dict[str, float] = {}
    view_confidence: dict[str, float] = {}
    # Michaud resampling: bootstrap-resample the sleeve return history and re-solve the
    # mean-variance objective many times, averaging the resulting weights -- a robustness check
    # against how much the point-estimate allocation above is estimation noise vs. signal. Off
    # by default since it's meaningfully more compute (n_resamples re-solves) than everything
    # else this endpoint does.
    run_resampling: bool = False
    n_resamples: int = 300


class OptimizeSeriesPoint(BaseModel):
    date: str
    blended_gross_cum_return: float
    blended_net_cum_return: float
    benchmark_cum_return: float


class FrontierPoint(BaseModel):
    risk_aversion: float
    expected_return_annualized: float
    volatility_annualized: float


class SleeveFundamentalLaw(BaseModel):
    """Grinold-Kahn diagnostics for one sleeve's own stock-picking (IC, breadth) -- see
    analytics/fundamental_law.py. `implied_information_ratio` uses transfer_coefficient=1.0
    (this is the sleeve's *own* skill, before any constraint drag from the cross-sleeve
    allocation decision -- see the top-level `transfer_coefficient` for that)."""

    information_coefficient: float | None = None
    breadth: float | None = None
    effective_breadth: float | None = None
    implied_information_ratio: float | None = None


class StressTestResult(BaseModel):
    scenario: str
    kind: str
    magnitude: float
    projected_loss_pct: float
    detail: str


class ResampledWeight(BaseModel):
    sleeve: str
    point_estimate: float
    resampled_mean: float
    resampled_std: float


class OptimizeResponse(BaseModel):
    ok: bool
    mode: str = "mean_variance"
    return_model: str = "sample_mean"
    weights: dict[str, float] = {}
    expected_return_annualized: float = 0.0
    volatility_annualized: float = 0.0
    ex_ante_tracking_error_annualized: float | None = None
    ex_ante_var_95: float | None = None
    transfer_coefficient: float | None = None
    sleeve_fundamental_law: dict[str, SleeveFundamentalLaw] = {}
    series: list[OptimizeSeriesPoint] = []
    gross_metrics: Metrics | None = None
    net_metrics: Metrics | None = None
    cost_totals: CostTotals | None = None
    leverage_series: list[LeveragePoint] = []
    frontier: list[FrontierPoint] = []
    additional_benchmarks: list[BenchmarkComparison] = []
    stress_tests: list[StressTestResult] = []
    resampled_weights: list[ResampledWeight] = []
    error: str | None = None


def _sleeve_forward_returns(
    weights_history: pd.DataFrame, start: date, end: date
) -> pd.DataFrame:
    """Next-period return per symbol, aligned to `weights_history`'s signal-day index -- a
    diagnostic-level forward return for the information-coefficient calculation. Deliberately
    simpler than the engine's own N -> N+1 -> N+2 execution lag (this is scoring a signal's
    skill, not accruing P&L), documented rather than silently approximated."""
    symbols = list(weights_history.columns)
    if not symbols:
        return pd.DataFrame(index=weights_history.index)
    bars = get_eod_bars_bulk(default_feed, symbols, start, end)
    close_df = pd.DataFrame(
        {s: df["close"] for s, df in bars.items() if df is not None and not df.empty}
    )
    if close_df.empty:
        return pd.DataFrame(index=weights_history.index)
    forward = close_df.pct_change(fill_method=None).shift(-1)
    return forward.reindex(weights_history.index)


def _sleeve_fundamental_law(
    sleeve_results: dict[str, BacktestResult], start: date, end: date
) -> dict[str, SleeveFundamentalLaw]:
    out: dict[str, SleeveFundamentalLaw] = {}
    for name, result in sleeve_results.items():
        forward_returns = _sleeve_forward_returns(result.weights_history, start, end)
        ic = information_coefficient(result.weights_history, forward_returns)
        br = breadth(result.weights_history)
        out[name] = SleeveFundamentalLaw(
            information_coefficient=ic,
            breadth=br,
            effective_breadth=effective_breadth(result.weights_history),
            implied_information_ratio=fundamental_law_ir(ic, br, tc=1.0),
        )
    return out


@router.post("/optimize", response_model=OptimizeResponse)
def optimize_portfolio(request: OptimizeRequest) -> OptimizeResponse:
    if not request.sleeves:
        return OptimizeResponse(ok=False, error="Add at least one sleeve.")

    settings = load_settings()

    try:
        sleeve_results, benchmark_returns = compute_sleeve_returns(
            [
                SleeveSpec(s.name, s.code, s.symbols, s.universe_index, s.lookback_days)
                for s in request.sleeves
            ],
            request.benchmark_symbol,
            request.start,
            request.end,
            default_feed,
            rebalance_frequency=settings.rebalance_frequency,
        )
    except StrategyRunError as exc:
        return OptimizeResponse(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return OptimizeResponse(ok=False, error=str(exc))

    returns_frame = sleeve_returns_frame(sleeve_results)
    mu = returns_frame.mean()
    sample_cov = returns_frame.cov()
    bounds = {s.name: (s.min_weight, s.max_weight) for s in request.sleeves}

    # Ledoit-Wolf shrinkage covariance: the forecasted (ex ante) risk model used for the
    # risk-budgeted mode and for the ex-ante TE/VaR reported below, as distinct from the raw
    # sample covariance mean-variance mode still uses (see analytics/ex_ante.py).
    ex_ante_cov = shrinkage_covariance(returns_frame) if len(returns_frame) >= 2 else sample_cov

    # Black-Litterman: swap the sample-mean return estimate for the Bayesian blend of the
    # equilibrium (reverse-optimized from an equal sleeve weighting -- this terminal has no
    # market-cap weighting for sleeves) and any PM-supplied views, before either optimizer mode
    # runs (see analytics/black_litterman.py).
    return_model = "sample_mean"
    if request.sleeve_views:
        equal_market_weights = pd.Series(1.0 / len(bounds), index=list(bounds.keys()))
        equilibrium = equilibrium_returns(ex_ante_cov, equal_market_weights, request.risk_aversion)
        views_annualized = request.sleeve_views
        views_daily = {name: value / 252 for name, value in views_annualized.items()}
        mu = blend_views(equilibrium, views_daily, request.view_confidence, ex_ante_cov)
        return_model = "black_litterman"

    mode = "risk_budgeted" if request.target_tracking_error is not None else "mean_variance"
    if mode == "risk_budgeted":
        weights = risk_budgeted_weights(
            mu, ex_ante_cov, bounds, request.max_gross_leverage, request.target_tracking_error
        )
    else:
        weights = mean_variance_weights(mu, sample_cov, bounds, request.max_gross_leverage, request.risk_aversion)
    expected_return, volatility = portfolio_stats(weights, mu, sample_cov)

    # Constraint-drag diagnostic: solve the same objective with per-sleeve bounds/leverage
    # relaxed (not the risk budget/aversion itself -- that's a preference, not an operator
    # constraint) and compare to what was actually chosen. 1.0 means the bounds/leverage cap
    # cost nothing; lower means real constraint drag.
    wide_bounds = {name: (-10.0, 10.0) for name in bounds}
    if mode == "risk_budgeted":
        unconstrained_weights = risk_budgeted_weights(
            mu, ex_ante_cov, wide_bounds, 1000.0, request.target_tracking_error
        )
    else:
        unconstrained_weights = mean_variance_weights(mu, sample_cov, wide_bounds, 1000.0, request.risk_aversion)
    tc = transfer_coefficient(unconstrained_weights, weights)

    ex_ante_te = forecast_tracking_error(weights, ex_ante_cov)
    ex_ante_var95 = forecast_var(weights, ex_ante_cov, confidence=0.95)
    sleeve_fundamental_law = _sleeve_fundamental_law(sleeve_results, request.start, request.end)

    blended_gross, blended_turnover, blended_leverage, blended_long, blended_short = blend_sleeves(
        sleeve_results, weights
    )
    benchmark_returns = benchmark_returns.reindex(blended_gross.index).fillna(0)

    # Stress testing: parametric shocks against the allocation actually chosen above, using the
    # same shrinkage covariance as the ex-ante TE/VaR figures and the book's most recent realized
    # gross leverage as the "current" financing exposure (see analytics/stress_testing.py).
    current_gross_leverage = (
        float(blended_leverage.iloc[-1]) if len(blended_leverage) else request.max_gross_leverage
    )
    stress_tests = run_stress_tests(weights, ex_ante_cov, gross_leverage=current_gross_leverage)

    # Michaud resampling: off by default (meaningfully more compute than everything else this
    # endpoint does) -- bootstrap the sleeve return history and re-solve mean-variance many
    # times at the same risk_aversion, regardless of which mode (risk_aversion/risk_budget) was
    # actually used to produce `weights` above, since this is specifically a robustness check on
    # the mean-variance objective's estimation-error sensitivity (see analytics/optimizer.py).
    resampled_weights: list[ResampledWeight] = []
    if request.run_resampling:
        resampled_mean, resampled_std = resampled_frontier(
            returns_frame, bounds, request.max_gross_leverage, request.risk_aversion,
            n_resamples=request.n_resamples,
        )
        resampled_weights = [
            ResampledWeight(
                sleeve=name,
                point_estimate=float(weights.get(name, 0.0)),
                resampled_mean=float(resampled_mean.get(name, 0.0)),
                resampled_std=float(resampled_std.get(name, 0.0)),
            )
            for name in bounds
        ]

    cost_model = request.cost_model or default_cost_model(settings)
    net_returns, nav, revolver_draw, cost_totals = apply_cost_model(
        blended_gross, blended_turnover, blended_leverage, cost_model,
        long_exposure=blended_long, short_exposure=blended_short,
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

    risk_free = effective_risk_free_rate(settings.risk_free_rate)
    gross_metrics = Metrics(**compute_metrics(blended_gross, benchmark_returns, risk_free))
    net_metrics = Metrics(**compute_metrics(net_returns, benchmark_returns, risk_free))
    frontier = efficient_frontier(mu, sample_cov, bounds, request.max_gross_leverage, n_points=12)
    additional_benchmarks = compute_benchmark_comparisons(
        default_feed, request.compare_benchmark_symbols, net_returns, risk_free
    )

    return OptimizeResponse(
        ok=True,
        mode=mode,
        return_model=return_model,
        weights=weights.to_dict(),
        expected_return_annualized=expected_return * 252,
        volatility_annualized=volatility * (252**0.5),
        ex_ante_tracking_error_annualized=ex_ante_te,
        ex_ante_var_95=ex_ante_var95,
        transfer_coefficient=tc,
        sleeve_fundamental_law=sleeve_fundamental_law,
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
        additional_benchmarks=additional_benchmarks,
        stress_tests=[StressTestResult(**s) for s in stress_tests],
        resampled_weights=resampled_weights,
    )
