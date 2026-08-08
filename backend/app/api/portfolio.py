"""Multi-strategy blending: allocate capital across several alpha sleeves and see the
combined portfolio's performance and risk versus a single beta benchmark. The cost model
(MER, trading costs, financing) is applied once at the blended fund level, not per sleeve —
a fund pays one management fee and finances against its total exposure, not sleeve by sleeve."""

from collections.abc import Callable
from datetime import date

import pandas as pd
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from app.analytics.costs import CostModel, effective_short_borrow_bps
from app.analytics.ex_post import compute_metrics, net_exposure_scaled_benchmark_return
from app.analytics.taxes import TaxModel, compute_tax_summary
from app.engine.tax_lots import apply_fund_level_wash_sales
from app.api.schemas import (
    BenchmarkComparison,
    CostTotals,
    LeveragePoint,
    MarginLedgerPoint,
    Metrics,
    SleeveRunMixin,
    build_leverage_series,
    build_margin_ledger_series,
    compute_benchmark_comparisons,
    fills_to_dicts,
)
from app.core.jobs import create_job, get_job, run_in_background
from app.core.risk_free_rates import effective_risk_free_rate
from app.core.safe_errors import safe_error_message
from app.core.settings_store import default_cost_model, default_tax_model, load_settings
from app.data.default_feed import default_feed
from app.engine.backtest import apply_cost_model
from app.engine.exposure import scale_to_investable_fraction
from app.engine.runner import StrategyRunError
from app.engine.sleeves import (
    SleeveSpec,
    apply_pooled_costs_to_blended_ledger,
    blend_sleeve_margin_ledgers,
    blend_sleeves,
    blended_weights_history,
    compute_sleeve_returns,
    merged_bars_by_symbol,
)
from app.reporting.tear_sheet import TearSheetData, build_run_params, render_excel, render_pdf, report_filename

router = APIRouter(prefix="/portfolio", tags=["portfolio"])


class SleeveInput(SleeveRunMixin):
    name: str
    weight: float  # capital allocation to this sleeve; sleeves need not sum to 1 (gross leverage)
    # Sleeve-level opt-in for the fund's revolver -- only takes effect when the blend's
    # `cost_model.allow_revolver` is also True; a fund-level `False` always overrides this
    # regardless of what any sleeve sets. Only matters in `margin_mode="reg_t"` -- see
    # `engine/sleeves.py::blend_sleeve_margin_ledgers`.
    allow_revolver: bool = True


class BlendRequest(BaseModel):
    sleeves: list[SleeveInput]
    benchmark_symbol: str
    start: date
    end: date
    cost_model: CostModel | None = None
    compare_benchmark_symbols: list[str] = []
    # Off by default -- see `engine/sleeves.py::compute_sleeve_returns`'s `parallel` docstring
    # for the measurements behind this. Only actually parallelizes (one OS process per sleeve)
    # when there's more than one sleeve; a single-sleeve blend ignores this.
    parallel_sleeves: bool = False
    # Both `None`/`0.0` (the defaults) reproduce exactly today's behavior: sleeve weights are
    # used as-is, with no cap -- "sleeves need not sum to 1" (see SleeveInput). Set either to
    # actually enforce a ceiling: `max_gross_leverage` caps sum(|sleeve weight|); `min_cash_pct`
    # additionally reserves that fraction of NAV as uninvested cash. Whichever binds tighter
    # scales every sleeve's weight down proportionally (never up) -- see
    # `engine/exposure.py::scale_to_investable_fraction`, the same formula whole-share accounting
    # and live rebalancing use. Before this, Portfolio Builder had no cash-floor or leverage-cap
    # concept at all -- a real gap surfaced auditing cash/collateral handling (2026-08-01).
    max_gross_leverage: float | None = Field(None, gt=0.0, le=20.0)
    min_cash_pct: float = Field(0.0, ge=0.0, lt=1.0)
    # US federal tax-lot estimation, applied identically to every sleeve then aggregated at the
    # blend level (see `_run_portfolio_backtest_internal`'s tax-summary aggregation) -- same
    # scoping as `api/backtest.py::RunBacktestRequest.tax_model`: only takes effect when
    # `tax_model.enabled` is True, and requires `whole_shares=True` (each sleeve's own
    # `BacktestEngine.run` call raises otherwise). `None` (the default) reproduces exactly
    # today's behavior: no tax modeling at all.
    whole_shares: bool = False
    tax_model: TaxModel | None = None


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
    # Latest per-sleeve warmup-trim date, if any sleeve's own leading empty-weight run was
    # trimmed -- see BacktestEngine.run. `None` if every sleeve's series starts exactly at
    # the requested `start`.
    first_active_date: str | None = None


class BlendResponse(BaseModel):
    ok: bool
    capital_allocation_leverage: float = 0.0  # sum(|sleeve weight|) — capital allocated, not trading exposure
    series: list[BlendSeriesPoint] = []
    sleeve_series: dict[str, list[SleevePoint]] = {}
    gross_metrics: Metrics | None = None
    net_metrics: Metrics | None = None
    # Net-of-cost metrics against the benchmark scaled by the blend's own day-by-day net
    # (long-minus-short) exposure, instead of the full benchmark_symbol return -- the fairer
    # comparison when the blend's net market exposure isn't a fixed 1.0x (e.g. a dollar-neutral
    # L/S sleeve blended with a beta sleeve). See
    # analytics/ex_post.py::net_exposure_scaled_benchmark_return.
    exposure_scaled_net_metrics: Metrics | None = None
    cost_totals: CostTotals | None = None
    leverage_series: list[LeveragePoint] = []
    margin_ledger_series: list[MarginLedgerPoint] = []
    additional_benchmarks: list[BenchmarkComparison] = []
    diagnostics: BlendDiagnostics | None = None
    # Aggregated across every sleeve's own tax-lot tracking -- see `_run_portfolio_backtest_internal`.
    # Populated only when `request.tax_model.enabled` was set (requires `whole_shares=True`).
    tax_summary: dict | None = None
    realized_gains: list[dict] = []
    # Aggregated across every sleeve's own trade blotter -- only populated in whole_shares=True
    # mode, same scoping as realized_gains above.
    fills: list[dict] = []
    error: str | None = None


def _run_portfolio_backtest(
    request: BlendRequest, progress_cb: Callable[[int, int], None] | None = None
) -> BlendResponse:
    response, _sleeve_results, _weights, _data_cache, _margin = _run_portfolio_backtest_internal(request, progress_cb)
    return response


def _run_portfolio_backtest_internal(
    request: BlendRequest, progress_cb: Callable[[int, int], None] | None = None
) -> tuple[BlendResponse, dict | None, pd.Series | None, dict | None, dict]:
    """Same computation `_run_portfolio_backtest` does, but also hands back the per-sleeve
    `BacktestResult`s, the solved sleeve weights, the `data_cache`, and (in `margin_mode="reg_t"`)
    the margin ledger -- the report endpoints need `weights_history`/price bars/the ledger beyond
    what the JSON response carries, via `engine.sleeves.blended_weights_history`/
    `merged_bars_by_symbol`/the last tuple element (`{"ledger": DataFrame, "events": list}`,
    `{"ledger": None, "events": []}` in "institutional" mode)."""
    if not request.sleeves:
        return BlendResponse(ok=False, error="Add at least one sleeve."), None, None, None, {"ledger": None, "events": []}

    settings = load_settings()
    data_cache: dict = {}

    tax_model = request.tax_model
    if tax_model is None and request.whole_shares:
        tax_model = default_tax_model(settings)

    # Each sleeve's whole-share tax walk is anchored to its own capital slice
    # (`abs(weight) * fund_aum`, same convention `blend_sleeve_margin_ledgers` uses) instead of
    # every sleeve defaulting to CostModel().aum -- otherwise a 50/50 $10M blend reports ~2x the
    # real tax dollars (see docs/AUDIT_PLAN.md Phase C).
    fund_aum = (request.cost_model or default_cost_model(settings)).aum

    try:
        sleeve_results, benchmark_returns = compute_sleeve_returns(
            [
                SleeveSpec(
                    s.name, s.code, s.symbols, s.universe_index, s.lookback_days,
                    s.enforce_membership_eligibility, s.allow_revolver,
                )
                for s in request.sleeves
            ],
            request.benchmark_symbol,
            request.start,
            request.end,
            default_feed,
            rebalance_frequency=settings.rebalance_frequency,
            progress_cb=progress_cb,
            data_cache=data_cache,
            parallel=request.parallel_sleeves,
            whole_shares=request.whole_shares,
            tax_model=tax_model,
            sleeve_aums={s.name: abs(s.weight) * fund_aum for s in request.sleeves},
        )
    except StrategyRunError as exc:
        return BlendResponse(ok=False, error=safe_error_message(exc, "portfolio backtest")), None, None, None, {"ledger": None, "events": []}
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return BlendResponse(ok=False, error=safe_error_message(exc, "portfolio backtest")), None, None, None, {"ledger": None, "events": []}

    weights = pd.Series({s.name: s.weight for s in request.sleeves})

    # Cash-floor / leverage-cap enforcement -- see BlendRequest's docstring on these two fields.
    # `float("inf")` when `max_gross_leverage` is unset reproduces exactly today's uncapped
    # behavior (scale stays 1.0) unless `min_cash_pct` alone is set, since
    # `investable_fraction` only tightens via the cash floor when it's actually > 0.
    effective_max_leverage = (
        request.max_gross_leverage if request.max_gross_leverage is not None else float("inf")
    )
    leverage_scale = scale_to_investable_fraction(
        weights.to_dict(), request.min_cash_pct, effective_max_leverage
    )
    weights = weights * leverage_scale

    capital_allocation_leverage = float(weights.abs().sum())

    blended_gross, blended_turnover, blended_leverage, blended_long, blended_short = blend_sleeves(
        sleeve_results, weights
    )
    benchmark_returns = benchmark_returns.reindex(blended_gross.index).fillna(0)

    cost_model = request.cost_model or default_cost_model(settings)
    margin_ledger_df = None
    margin_events: list[dict] = []
    short_borrow_bps_series = (
        effective_short_borrow_bps(blended_weights_history(sleeve_results, weights), cost_model)
        if cost_model.short_borrow_bps_overrides
        else pd.Series(dtype=float)
    )
    if cost_model.margin_mode == "reg_t":
        # Per-sleeve revolver eligibility (fund-level `allow_revolver=False` always overrides a
        # sleeve's own opt-in) means financing/liquidation has to be resolved per sleeve, before
        # the blend -- see `blend_sleeve_margin_ledgers`. Turnover stays as blended by
        # `blend_sleeves` above; gross returns and long/short exposure are replaced with the
        # liquidation-adjusted versions, and the pooled trading-cost tail (commission/slippage/
        # MER/short-borrow) is applied once on top via `apply_pooled_costs_to_blended_ledger`
        # instead of `apply_cost_model` directly -- calling `apply_cost_model` here would
        # re-dispatch into the reg_t ledger a second time against already-liquidated exposure.
        sleeve_allow_revolver = {s.name: s.allow_revolver for s in request.sleeves}
        blended_gross, blended_long, blended_short, margin_ledger_df, margin_events = (
            blend_sleeve_margin_ledgers(
                sleeve_results, weights, sleeve_allow_revolver, cost_model, request.min_cash_pct
            )
        )
        net_returns, nav, cost_totals = apply_pooled_costs_to_blended_ledger(
            blended_gross, blended_turnover, blended_long, blended_short,
            margin_ledger_df, margin_events, cost_model, short_borrow_bps_series,
        )
        revolver_draw = margin_ledger_df["margin_debit_balance"] + margin_ledger_df["revolver_balance"]
        blended_leverage = blended_long + blended_short
    else:
        net_returns, nav, revolver_draw, cost_totals, _ledger_extra = apply_cost_model(
            blended_gross, blended_turnover, blended_leverage, cost_model,
            long_exposure=blended_long, short_exposure=blended_short,
            short_borrow_bps_series=short_borrow_bps_series,
        )

    # Aggregate each sleeve's own tax-lot tracking (see `engine/sleeves.py::compute_sleeve_returns`'s
    # `whole_shares`/`tax_model` params) into one fund-level summary -- concatenate every sleeve's
    # realized-gains lots, sum their dividend income, then recompute short/long-term netting once
    # across the combined lots (not by summing each sleeve's already-netted tax_owed, which would
    # skip the real IRS cross-sleeve netting a single fund return would actually get).
    combined_fills = fills_to_dicts([f for result in sleeve_results.values() for f in result.fills])

    tax_summary = None
    combined_realized_gains: list[dict] = []
    if tax_model is not None and tax_model.enabled:
        combined_dividend_income = 0.0
        for result in sleeve_results.values():
            if result.realized_gains:
                combined_realized_gains.extend(result.realized_gains)
            if result.tax_summary:
                combined_dividend_income += result.tax_summary.get("dividend_income", 0.0)
        if combined_realized_gains:
            from types import SimpleNamespace

            rg_objs = [SimpleNamespace(**rg) for rg in combined_realized_gains]
            # Cross-sleeve wash sales: wash rules are taxpayer-level, so a loss realized in one
            # sleeve with a same-symbol repurchase in another sleeve within 30 days is a wash
            # too -- re-run detection over the combined fund-level purchase stream (per-sleeve
            # trackers can't see across sleeves).
            combined_purchases = [
                p for result in sleeve_results.values() for p in result.tax_purchases
            ]
            if combined_purchases:
                apply_fund_level_wash_sales(rg_objs, combined_purchases)
            final_nav = float(nav.iloc[-1]) if len(nav) else cost_model.aum
            tax_summary = compute_tax_summary(
                rg_objs, combined_dividend_income, tax_model, cost_model.aum, final_nav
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
    blended_net_exposure = blended_long.sub(blended_short, fill_value=0.0)
    exposure_scaled_benchmark = net_exposure_scaled_benchmark_return(blended_net_exposure, benchmark_returns)
    exposure_scaled_net_metrics = Metrics(
        **compute_metrics(net_returns, exposure_scaled_benchmark, risk_free)
    )

    additional_benchmarks = compute_benchmark_comparisons(
        default_feed, request.compare_benchmark_symbols, net_returns, risk_free
    )

    sleeve_first_active_dates = [
        r.first_active_date for r in sleeve_results.values() if r.first_active_date is not None
    ]
    diagnostics = BlendDiagnostics(
        elapsed_seconds=sum(r.elapsed_seconds for r in sleeve_results.values()),
        empty_weight_days=sum(r.empty_weight_days for r in sleeve_results.values()),
        effective_lookback_days=max((r.effective_lookback_days for r in sleeve_results.values()), default=0),
        first_active_date=str(max(sleeve_first_active_dates)) if sleeve_first_active_dates else None,
    )

    response = BlendResponse(
        ok=True,
        capital_allocation_leverage=capital_allocation_leverage,
        series=series,
        sleeve_series=sleeve_series,
        gross_metrics=gross_metrics,
        net_metrics=net_metrics,
        exposure_scaled_net_metrics=exposure_scaled_net_metrics,
        cost_totals=CostTotals(**cost_totals),
        leverage_series=build_leverage_series(nav, blended_leverage, revolver_draw),
        margin_ledger_series=build_margin_ledger_series(margin_ledger_df),
        additional_benchmarks=additional_benchmarks,
        diagnostics=diagnostics,
        tax_summary=tax_summary,
        realized_gains=combined_realized_gains,
        fills=combined_fills,
    )
    return response, sleeve_results, weights, data_cache, {"ledger": margin_ledger_df, "events": margin_events}


@router.post("/backtest", response_model=BlendResponse)
def run_portfolio_backtest(request: BlendRequest) -> BlendResponse:
    return _run_portfolio_backtest(request)


class StartBlendResponse(BaseModel):
    job_id: str


class BlendJobStatus(BaseModel):
    status: str  # running | done | error
    completed: int = 0
    total: int = 0
    result: BlendResponse | None = None
    error: str | None = None


@router.post("/backtest/start", response_model=StartBlendResponse)
def start_portfolio_backtest(request: BlendRequest) -> StartBlendResponse:
    """Kicks off a multi-sleeve blend on a background thread and returns immediately with a job
    id -- a blend is often *slower* than a single strategy backtest (it's the sum of every
    sleeve's own cost, run sequentially) and used to give zero feedback while that ran. Progress
    is per-sleeve ("sleeve i of N"), coarser than the per-day granularity `/backtest/run/start`
    reports, since sleeves run one at a time and a single slow sleeve's own loop isn't broken
    down further -- see ENGINE_ISSUES.md."""
    job = create_job()
    run_in_background(job, lambda progress_cb: _run_portfolio_backtest(request, progress_cb))
    return StartBlendResponse(job_id=job.id)


@router.get("/backtest/{job_id}", response_model=BlendJobStatus)
def get_portfolio_backtest_status(job_id: str) -> BlendJobStatus:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found (it may have expired).")
    return BlendJobStatus(
        status=job.status,
        completed=job.completed,
        total=job.total,
        result=job.result,
        error=job.error,
    )


def _build_tear_sheet_data(
    request: BlendRequest, response: BlendResponse, sleeve_results: dict, weights: pd.Series, data_cache: dict,
    margin: dict | None = None,
) -> TearSheetData:
    blended_gross, _turnover, _leverage, _long, _short = blend_sleeves(sleeve_results, weights)
    benchmark_returns = next(iter(sleeve_results.values())).benchmark_returns.reindex(blended_gross.index).fillna(0)
    # Reconstruct net daily returns from the response's net cumulative series (the internal
    # per-day net-return series isn't itself returned by `_run_portfolio_backtest_internal`,
    # only its cumulative form) -- a simple pct_change of (1 + cumulative) recovers it exactly.
    net_cum = pd.Series({pd.Timestamp(p.date): p.blended_net_cum_return for p in response.series}).sort_index()
    net_returns = (1 + net_cum).pct_change()
    if len(net_cum) > 0:
        net_returns.iloc[0] = net_cum.iloc[0]

    margin = margin or {}
    cost_model = request.cost_model or default_cost_model(load_settings())
    return TearSheetData(
        name="Portfolio Blend",
        benchmark_label=request.benchmark_symbol,
        start=request.start,
        end=request.end,
        gross_returns=blended_gross,
        net_returns=net_returns,
        benchmark_returns=benchmark_returns,
        gross_metrics=response.gross_metrics.model_dump() if response.gross_metrics else {},
        net_metrics=response.net_metrics.model_dump() if response.net_metrics else {},
        cost_totals=response.cost_totals.model_dump() if response.cost_totals else None,
        weights_history=blended_weights_history(sleeve_results, weights),
        bars_by_symbol=merged_bars_by_symbol(data_cache),
        margin_ledger=margin.get("ledger"),
        margin_events=margin.get("events") or [],
        run_params=build_run_params(cost_model, request.min_cash_pct, request.max_gross_leverage),
        tax_summary=response.tax_summary,
        realized_gains=response.realized_gains,
        fills=response.fills,
    )


@router.post("/backtest/report/pdf")
def export_portfolio_report_pdf(request: BlendRequest) -> Response:
    response, sleeve_results, weights, data_cache, margin = _run_portfolio_backtest_internal(request)
    if not response.ok or sleeve_results is None:
        raise HTTPException(status_code=400, detail=response.error or "Portfolio blend failed.")
    tear_sheet_data = _build_tear_sheet_data(request, response, sleeve_results, weights, data_cache, margin)
    pdf_bytes = render_pdf(tear_sheet_data)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={report_filename(tear_sheet_data.name, 'pdf')}"},
    )


@router.post("/backtest/report/excel")
def export_portfolio_report_excel(request: BlendRequest) -> Response:
    response, sleeve_results, weights, data_cache, margin = _run_portfolio_backtest_internal(request)
    if not response.ok or sleeve_results is None:
        raise HTTPException(status_code=400, detail=response.error or "Portfolio blend failed.")
    tear_sheet_data = _build_tear_sheet_data(request, response, sleeve_results, weights, data_cache, margin)
    xlsx_bytes = render_excel(tear_sheet_data)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={report_filename(tear_sheet_data.name, 'xlsx')}"},
    )
