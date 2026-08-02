from collections.abc import Callable
from datetime import date

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, model_validator

from app.analytics.costs import CostModel
from app.analytics.ex_post import compute_metrics, net_exposure_scaled_benchmark_return
from app.analytics.param_walk_forward import param_grid_walk_forward
from app.analytics.taxes import TaxModel
from app.api.schemas import (
    BenchmarkComparison,
    CostTotals,
    FactorCorrelation,
    LeveragePoint,
    LiquidityPoint,
    MarginLedgerPoint,
    Metrics,
    SectorAttribution,
    build_leverage_series,
    build_margin_ledger_series,
    compute_benchmark_comparisons,
    compute_factor_correlations,
    compute_liquidity,
    compute_sector_attribution,
    compute_sector_exposure_over_time,
)
from app.core.jobs import create_job, get_job, run_in_background
from app.core.risk_free_rates import effective_risk_free_rate
from app.core.settings_store import default_cost_model, default_tax_model, load_settings
from app.data.default_feed import default_feed
from app.engine.backtest import BacktestEngine, BacktestResult, universe_data_key
from app.engine.runner import CodeStrategy, StrategyRunError, compile_on_rebalance
from app.reporting.tear_sheet import TearSheetData, build_run_params, render_excel, render_pdf, report_filename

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
    # US federal tax-lot estimation (see analytics/taxes.py, engine/tax_lots.py) -- only takes
    # effect when `tax_model.enabled` is True, and requires `whole_shares=True` (the engine
    # raises a clear error otherwise, since there's no cost basis to track without real share
    # lots). `None` (the default) reproduces exactly today's behavior: no tax modeling at all.
    tax_model: TaxModel | None = None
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
    # Set only when a leading warmup shortfall at the start of the window was trimmed off --
    # see BacktestEngine.run's "trim leading warmup" step. `None` means the series starts
    # exactly at the requested `start`.
    first_active_date: str | None = None


class RunBacktestResponse(BaseModel):
    ok: bool
    series: list[SeriesPoint] = []
    gross_metrics: Metrics | None = None
    net_metrics: Metrics | None = None
    # Net-of-cost metrics against the benchmark scaled by this strategy's own day-by-day net
    # (long-minus-short) exposure, instead of the full benchmark_symbol return -- the fairer
    # comparison for a strategy whose net market exposure isn't a fixed 1.0x (a dollar-neutral
    # L/S sleeve chief among them). See analytics/ex_post.py::net_exposure_scaled_benchmark_return.
    exposure_scaled_net_metrics: Metrics | None = None
    cost_totals: CostTotals | None = None
    leverage_series: list[LeveragePoint] = []
    # Day-by-day Reg T ledger (long/short MV, short collateral, margin debit, revolver, free
    # cash) -- see engine/margin_ledger.py. Empty in margin_mode="institutional".
    margin_ledger_series: list[MarginLedgerPoint] = []
    additional_benchmarks: list[BenchmarkComparison] = []
    sector_attribution: dict[str, SectorAttribution] = {}
    # {date_iso: {sector: portfolio_weight}} -- style-drift monitoring, see docs/FUTURE_IDEAS.md
    # #12. Unlike `sector_attribution` above (a single end-of-window allocation/selection split),
    # this is the full time series so drift away from a starting sector mix is visible.
    sector_exposure_over_time: dict[str, dict[str, float]] = {}
    # Days to fully exit the final rebalance's positions at 3% of trailing 30-day ADV per name --
    # see docs/FUTURE_IDEAS.md #11.
    liquidity: list[LiquidityPoint] = []
    # Correlation of net returns to a basket of factor/style proxy ETFs -- crowding risk, see
    # docs/FUTURE_IDEAS.md #13.
    factor_correlations: list[FactorCorrelation] = []
    # Populated only when `tax_model.enabled` was set on the request (requires whole_shares=True)
    # -- see analytics/taxes.py::compute_tax_summary and engine/tax_lots.py.
    tax_summary: dict | None = None
    realized_gains: list[dict] = []
    diagnostics: Diagnostics | None = None
    error: str | None = None


def _run_backtest(
    request: RunBacktestRequest, progress_cb: Callable[[int, int], None] | None = None
) -> RunBacktestResponse:
    response, _result, _bars_by_symbol = _run_backtest_internal(request, progress_cb)
    return response


def _run_backtest_internal(
    request: RunBacktestRequest, progress_cb: Callable[[int, int], None] | None = None
) -> tuple[RunBacktestResponse, BacktestResult | None, dict | None]:
    """Same computation `_run_backtest` does, but also hands back the raw engine `result` and
    `bars_by_symbol` -- the report endpoints (`/report/pdf`, `/report/excel`) need
    `weights_history` and per-symbol price/dividend bars that the JSON response never carries,
    to avoid re-running (and re-fetching) the whole backtest a second time just to build a
    report from the same run."""
    settings = load_settings()
    cost_model = request.cost_model or default_cost_model(settings)
    # Settings-level tax default only applies when whole_shares=True -- tax-lot tracking is
    # meaningless without real share lots (see BacktestEngine.run's validation), so an operator
    # who turns on `tax_enabled` in Settings must not have every ordinary continuous-weight
    # backtest start raising an error; it only takes effect on runs where it's actually usable,
    # same as `min_cash_pct`/`max_gross_leverage`'s own whole_shares-only scope.
    tax_model = request.tax_model
    if tax_model is None and request.whole_shares:
        tax_model = default_tax_model(settings)

    lookback_days = 0
    try:
        on_rebalance, code_warmup_days, code_rebalance_frequency, _param_grid = compile_on_rebalance(request.code)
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
            tax_model=tax_model,
        )
    except StrategyRunError as exc:
        return RunBacktestResponse(ok=False, error=str(exc)), None, None
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return RunBacktestResponse(ok=False, error=str(exc)), None, None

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
    net_exposure = result.long_exposure.sub(result.short_exposure, fill_value=0.0)
    exposure_scaled_benchmark = net_exposure_scaled_benchmark_return(net_exposure, result.benchmark_returns)
    exposure_scaled_net_metrics = Metrics(
        **compute_metrics(result.net_returns, exposure_scaled_benchmark, risk_free)
    )
    cost_totals = CostTotals(**result.cost_totals) if result.cost_totals else None
    leverage_series = build_leverage_series(result.nav, result.leverage_ratio, result.revolver_draw)
    margin_ledger_series = build_margin_ledger_series(result.margin_ledger)
    additional_benchmarks = compute_benchmark_comparisons(
        default_feed, request.compare_benchmark_symbols, result.net_returns, risk_free
    )
    cached = data_cache.get(universe_data_key(request.symbols, request.universe_index, request.start, request.end, lookback_days))
    bars_by_symbol = cached[0] if cached is not None else None
    sector_attribution = compute_sector_attribution(
        default_feed, request.universe_index, result.weights_history, request.start, request.end, bars_by_symbol
    )
    sector_exposure_over_time = compute_sector_exposure_over_time(result.weights_history)
    final_nav = float(result.nav.iloc[-1]) if len(result.nav) else 0.0
    liquidity = compute_liquidity(result.weights_history, final_nav, bars_by_symbol or {})
    factor_correlations = compute_factor_correlations(default_feed, result.net_returns)

    response = RunBacktestResponse(
        ok=True,
        series=series,
        gross_metrics=gross_metrics,
        net_metrics=net_metrics,
        exposure_scaled_net_metrics=exposure_scaled_net_metrics,
        cost_totals=cost_totals,
        leverage_series=leverage_series,
        margin_ledger_series=margin_ledger_series,
        additional_benchmarks=additional_benchmarks,
        sector_attribution=sector_attribution,
        sector_exposure_over_time=sector_exposure_over_time,
        liquidity=liquidity,
        factor_correlations=factor_correlations,
        tax_summary=result.tax_summary,
        realized_gains=result.realized_gains,
        diagnostics=Diagnostics(
            elapsed_seconds=result.elapsed_seconds,
            empty_weight_days=result.empty_weight_days,
            effective_lookback_days=result.effective_lookback_days,
            first_active_date=str(result.first_active_date) if result.first_active_date else None,
        ),
    )
    return response, result, bars_by_symbol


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


def _build_tear_sheet_data(
    request: RunBacktestRequest, response: RunBacktestResponse, result, bars_by_symbol: dict | None
) -> TearSheetData:
    cost_model = request.cost_model or default_cost_model(load_settings())
    return TearSheetData(
        name="Strategy Backtest",
        benchmark_label=request.benchmark_symbol,
        start=request.start,
        end=request.end,
        gross_returns=result.portfolio_returns,
        net_returns=result.net_returns,
        benchmark_returns=result.benchmark_returns,
        gross_metrics=response.gross_metrics.model_dump() if response.gross_metrics else {},
        net_metrics=response.net_metrics.model_dump() if response.net_metrics else {},
        cost_totals=response.cost_totals.model_dump() if response.cost_totals else None,
        weights_history=result.weights_history,
        bars_by_symbol=bars_by_symbol or {},
        sector_attribution={k: v.model_dump() for k, v in response.sector_attribution.items()},
        liquidity=[p.model_dump() for p in response.liquidity],
        factor_correlations=[f.model_dump() for f in response.factor_correlations],
        margin_ledger=getattr(result, "margin_ledger", None),
        margin_events=getattr(result, "margin_events", None) or [],
        run_params=build_run_params(cost_model, request.min_cash_pct, request.max_gross_leverage),
        tax_summary=response.tax_summary,
        realized_gains=response.realized_gains,
    )


@router.post("/run/report/pdf")
def export_backtest_report_pdf(request: RunBacktestRequest) -> Response:
    response, result, bars_by_symbol = _run_backtest_internal(request)
    if not response.ok or result is None:
        raise HTTPException(status_code=400, detail=response.error or "Backtest failed.")
    tear_sheet_data = _build_tear_sheet_data(request, response, result, bars_by_symbol)
    pdf_bytes = render_pdf(tear_sheet_data)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={report_filename(tear_sheet_data.name, 'pdf')}"},
    )


@router.post("/run/report/excel")
def export_backtest_report_excel(request: RunBacktestRequest) -> Response:
    response, result, bars_by_symbol = _run_backtest_internal(request)
    if not response.ok or result is None:
        raise HTTPException(status_code=400, detail=response.error or "Backtest failed.")
    tear_sheet_data = _build_tear_sheet_data(request, response, result, bars_by_symbol)
    xlsx_bytes = render_excel(tear_sheet_data)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={report_filename(tear_sheet_data.name, 'xlsx')}"},
    )


class ParamWalkForwardRequest(BaseModel):
    code: str
    symbols: list[str] | None = None
    universe_index: str | None = None
    benchmark_symbol: str
    start: date
    end: date
    lookback_days: int = 0
    enforce_membership_eligibility: bool = False
    # Trading days used to search the strategy's own PARAM_GRID on each step, and trading days
    # that step's chosen combination is then held out-of-sample before the window rolls forward
    # and re-searches. Same convention/defaults as the sleeve-weight walk-forward endpoint.
    train_window_days: int = 126
    test_window_days: int = 21

    @model_validator(mode="after")
    def _exactly_one_universe_source(self) -> "ParamWalkForwardRequest":
        if bool(self.symbols) == bool(self.universe_index):
            raise ValueError("Provide exactly one of `symbols` or `universe_index`.")
        return self


class ParamWalkForwardSegmentResult(BaseModel):
    train_start: str
    train_end: str
    test_start: str
    test_end: str
    params: dict[str, object]
    in_sample_sharpe: float | None
    out_of_sample_sharpe: float | None
    out_of_sample_active_return_annualized: float | None


class ParamWalkForwardSeriesPoint(BaseModel):
    date: str
    out_of_sample_cum_return: float
    benchmark_cum_return: float


class ParamWalkForwardResponse(BaseModel):
    ok: bool
    param_grid: dict[str, list] = {}
    segments: list[ParamWalkForwardSegmentResult] = []
    series: list[ParamWalkForwardSeriesPoint] = []
    out_of_sample_metrics: Metrics | None = None
    error: str | None = None


def _run_param_walk_forward(
    request: ParamWalkForwardRequest, progress_cb: Callable[[int, int], None] | None = None
) -> ParamWalkForwardResponse:
    """Per-strategy-parameter Walk-Forward -- see `analytics/param_walk_forward.py`. Distinct
    from `/risk/walk-forward` (which re-solves *sleeve allocation weights* on a fixed set of
    strategies); this searches one strategy's own declared `PARAM_GRID` instead."""
    settings = load_settings()
    risk_free = effective_risk_free_rate(settings.risk_free_rate)

    try:
        result = param_grid_walk_forward(
            request.code,
            default_feed,
            request.benchmark_symbol,
            request.start,
            request.end,
            request.train_window_days,
            request.test_window_days,
            symbols=request.symbols,
            universe_index=request.universe_index,
            lookback_days=request.lookback_days,
            enforce_membership_eligibility=request.enforce_membership_eligibility,
            rebalance_frequency=settings.rebalance_frequency,
            risk_free=risk_free if isinstance(risk_free, float) else 0.0,
            progress_cb=progress_cb,
        )
    except (StrategyRunError, ValueError) as exc:
        return ParamWalkForwardResponse(ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return ParamWalkForwardResponse(ok=False, error=str(exc))

    if result.out_of_sample_returns.empty:
        return ParamWalkForwardResponse(
            ok=False,
            error="No full train+test window fit in the requested date range -- widen it or shorten the windows.",
            param_grid=result.param_grid,
        )

    oos_benchmark = result.benchmark_returns.reindex(result.out_of_sample_returns.index).fillna(0.0)
    oos_cum = (1 + result.out_of_sample_returns).cumprod() - 1
    benchmark_cum = (1 + oos_benchmark).cumprod() - 1

    series = [
        ParamWalkForwardSeriesPoint(
            date=str(d.date()), out_of_sample_cum_return=float(o), benchmark_cum_return=float(b)
        )
        for d, o, b in zip(oos_cum.index, oos_cum.to_numpy(), benchmark_cum.to_numpy())
    ]

    out_of_sample_metrics = Metrics(
        **compute_metrics(result.out_of_sample_returns, oos_benchmark, risk_free)
    )

    return ParamWalkForwardResponse(
        ok=True,
        param_grid=result.param_grid,
        segments=[
            ParamWalkForwardSegmentResult(
                train_start=str(seg.train_start),
                train_end=str(seg.train_end),
                test_start=str(seg.test_start),
                test_end=str(seg.test_end),
                params=seg.params,
                in_sample_sharpe=seg.in_sample_sharpe,
                out_of_sample_sharpe=seg.out_of_sample_sharpe,
                out_of_sample_active_return_annualized=seg.out_of_sample_active_return_annualized,
            )
            for seg in result.segments
        ],
        series=series,
        out_of_sample_metrics=out_of_sample_metrics,
    )


@router.post("/param-walk-forward", response_model=ParamWalkForwardResponse)
def run_param_walk_forward(request: ParamWalkForwardRequest) -> ParamWalkForwardResponse:
    return _run_param_walk_forward(request)


class StartParamWalkForwardResponse(BaseModel):
    job_id: str


class ParamWalkForwardJobStatus(BaseModel):
    status: str  # running | done | error
    completed: int = 0
    total: int = 0
    result: ParamWalkForwardResponse | None = None
    error: str | None = None


@router.post("/param-walk-forward/start", response_model=StartParamWalkForwardResponse)
def start_param_walk_forward(request: ParamWalkForwardRequest) -> StartParamWalkForwardResponse:
    """Backgrounds the param-grid search -- a `k`-combination grid means `k` full-span backtest
    runs (see `analytics/param_walk_forward.py`'s efficiency note), which can add up quickly on
    a large universe, so this follows the same job/poll pattern as `/run/start`."""
    job = create_job()
    run_in_background(job, lambda progress_cb: _run_param_walk_forward(request, progress_cb))
    return StartParamWalkForwardResponse(job_id=job.id)


@router.get("/param-walk-forward/{job_id}", response_model=ParamWalkForwardJobStatus)
def get_param_walk_forward_status(job_id: str) -> ParamWalkForwardJobStatus:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found (it may have expired).")
    return ParamWalkForwardJobStatus(
        status=job.status, completed=job.completed, total=job.total, result=job.result, error=job.error
    )
