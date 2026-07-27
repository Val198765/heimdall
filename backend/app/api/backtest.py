from collections.abc import Callable
from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, model_validator

from app.analytics.costs import CostModel
from app.analytics.ex_post import compute_metrics
from app.api.schemas import (
    BenchmarkComparison,
    CostTotals,
    LeveragePoint,
    Metrics,
    SectorAttribution,
    build_leverage_series,
    compute_benchmark_comparisons,
    compute_sector_attribution,
)
from app.core.jobs import create_job, get_job, run_in_background
from app.core.risk_free_rates import effective_risk_free_rate
from app.core.settings_store import default_cost_model, load_settings
from app.data.default_feed import default_feed
from app.engine.backtest import BacktestEngine, universe_data_key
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
    lookback_days: int = 0
    # Additional symbols to compare net returns against beyond `benchmark_symbol` (which stays
    # the alpha-vs-beta anchor for every other metric) -- e.g. compare a strategy against both
    # SPY and QQQ at once instead of only one benchmark per run.
    compare_benchmark_symbols: list[str] = []
    # Only meaningful with `universe_index`: once on, a name can only be newly bought while it's
    # an actual current index constituent, and a name already held when it drops out of the
    # index can only be sold/covered toward 0, never added to -- see
    # BacktestEngine.run's docstring for the full mechanics. Off by default (today's behavior:
    # a departed name simply disappears from the strategy's view the day it leaves).
    enforce_membership_eligibility: bool = False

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


class Diagnostics(BaseModel):
    elapsed_seconds: float
    empty_weight_days: int
    effective_lookback_days: int


class RunBacktestResponse(BaseModel):
    ok: bool
    series: list[SeriesPoint] = []
    gross_metrics: Metrics | None = None
    net_metrics: Metrics | None = None
    cost_totals: CostTotals | None = None
    leverage_series: list[LeveragePoint] = []
    additional_benchmarks: list[BenchmarkComparison] = []
    sector_attribution: dict[str, SectorAttribution] = {}
    diagnostics: Diagnostics | None = None
    error: str | None = None


def _run_backtest(
    request: RunBacktestRequest, progress_cb: Callable[[int, int], None] | None = None
) -> RunBacktestResponse:
    settings = load_settings()
    cost_model = request.cost_model or default_cost_model(settings)

    lookback_days = 0
    try:
        on_rebalance, code_warmup_days, code_rebalance_frequency = compile_on_rebalance(request.code)
        lookback_days = max(request.lookback_days, code_warmup_days)
        strategy = CodeStrategy(on_rebalance)
        engine = BacktestEngine(default_feed)
        # Shared with `compute_sector_attribution` below so a `universe_index` backtest's price
        # data is fetched once, not twice -- see ENGINE_ISSUES.md for how much a redundant
        # second full-universe fetch used to cost on a real S&P 500 run.
        data_cache: dict = {}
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
            # The strategy code's own `REBALANCE_FREQUENCY` declaration (if any) wins over the
            # engine-wide default -- see `compile_on_rebalance`.
            rebalance_frequency=code_rebalance_frequency or settings.rebalance_frequency,
            lookback_days=lookback_days,
            data_cache=data_cache,
            enforce_membership_eligibility=request.enforce_membership_eligibility,
            progress_cb=progress_cb,
        )
    except StrategyRunError as exc:
        return RunBacktestResponse(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return RunBacktestResponse(ok=False, error=str(exc))

    gross_cum = (1 + result.portfolio_returns.fillna(0)).cumprod() - 1
    net_cum = (1 + result.net_returns.fillna(0)).cumprod() - 1
    benchmark_cum = (1 + result.benchmark_returns.fillna(0)).cumprod() - 1

    # Zip the three pre-aligned arrays instead of three `.loc[d]` label lookups per day -- the
    # same anti-pattern `precompute_slice_positions` was written to eliminate inside the engine
    # itself (see engine/strategy.py), just not yet applied here. Cheap at short windows but
    # shows up on a multi-year daily backtest -- see ENGINE_ISSUES.md.
    series = [
        SeriesPoint(
            date=str(d.date()),
            gross_cum_return=float(g),
            net_cum_return=float(n),
            benchmark_cum_return=float(b),
        )
        for d, g, n, b in zip(
            gross_cum.index, gross_cum.to_numpy(), net_cum.to_numpy(), benchmark_cum.to_numpy()
        )
    ]

    risk_free = effective_risk_free_rate(settings.risk_free_rate)
    gross_metrics = Metrics(**compute_metrics(result.portfolio_returns, result.benchmark_returns, risk_free))
    net_metrics = Metrics(**compute_metrics(result.net_returns, result.benchmark_returns, risk_free))
    cost_totals = CostTotals(**result.cost_totals) if result.cost_totals else None
    leverage_series = build_leverage_series(result.nav, result.leverage_ratio, result.revolver_draw)
    additional_benchmarks = compute_benchmark_comparisons(
        default_feed, request.compare_benchmark_symbols, result.net_returns, risk_free
    )
    cached = data_cache.get(universe_data_key(request.symbols, request.universe_index, request.start, request.end, lookback_days))
    bars_by_symbol = cached[0] if cached is not None else None
    sector_attribution = compute_sector_attribution(
        default_feed, request.universe_index, result.weights_history, request.start, request.end, bars_by_symbol
    )

    return RunBacktestResponse(
        ok=True,
        series=series,
        gross_metrics=gross_metrics,
        net_metrics=net_metrics,
        cost_totals=cost_totals,
        leverage_series=leverage_series,
        additional_benchmarks=additional_benchmarks,
        sector_attribution=sector_attribution,
        diagnostics=Diagnostics(
            elapsed_seconds=result.elapsed_seconds,
            empty_weight_days=result.empty_weight_days,
            effective_lookback_days=result.effective_lookback_days,
        ),
    )


@router.post("/run", response_model=RunBacktestResponse)
def run_backtest(request: RunBacktestRequest) -> RunBacktestResponse:
    return _run_backtest(request)


class StartBacktestResponse(BaseModel):
    job_id: str


class BacktestJobStatus(BaseModel):
    status: str  # running | done | error
    completed: int = 0
    total: int = 0
    result: RunBacktestResponse | None = None
    error: str | None = None


@router.post("/run/start", response_model=StartBacktestResponse)
def start_backtest(request: RunBacktestRequest) -> StartBacktestResponse:
    """Kicks off a backtest on a background thread and returns immediately with a job id --
    used by the UI for large/slow runs (e.g. a daily-rebalance strategy over the full S&P 500)
    so it can poll `/run/{job_id}` for per-day progress instead of blocking on one long request.
    """
    job = create_job()
    run_in_background(job, lambda progress_cb: _run_backtest(request, progress_cb))
    return StartBacktestResponse(job_id=job.id)


@router.get("/run/{job_id}", response_model=BacktestJobStatus)
def get_backtest_status(job_id: str) -> BacktestJobStatus:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found (it may have expired).")
    return BacktestJobStatus(
        status=job.status,
        completed=job.completed,
        total=job.total,
        result=job.result,
        error=job.error,
    )
