"""Accounting API: ledger-backed backtests, Norgate capability probe and book reports."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field, model_validator

from app.accounting import reporting as run_reporting
from app.accounting import run_store
from app.accounting.attribution import (
    build_pnl_attribution_from_ledger,
    build_pnl_attribution_from_serialized,
)
from app.accounting.service import (
    AccountingBacktestRequestData,
    MultiSleeveRequestData,
    SleeveRequestData,
    run_accounting_backtest,
    run_accounting_optimize,
    run_accounting_portfolio,
)
from app.accounting.store import LedgerStore
from app.core import project_store
from app.core.date_splits import validate_stage_window
from app.core.jobs import create_job, get_job, run_in_background
from app.core.safe_errors import safe_error_message
from app.core.settings_store import load_settings
from app.data.norgate_live_source import NorgateLiveSource

router = APIRouter(prefix="/accounting", tags=["accounting"])

_DB_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "accounting.sqlite"


class AccountingBacktestRequest(BaseModel):
    name: str | None = None
    code: str
    symbols: list[str] | None = None
    universe_index: str | None = None
    start: date
    end: date
    lookback_days: int = Field(0, ge=0, le=3650)
    rebalance_frequency: str | None = None
    project_id: str | None = None
    split_stage: str | None = None

    @model_validator(mode="after")
    def _validate(self) -> "AccountingBacktestRequest":
        if bool(self.symbols) == bool(self.universe_index):
            raise ValueError("Provide exactly one of `symbols` or `universe_index`")
        if self.start >= self.end:
            raise ValueError("`start` must be before `end`")
        if self.rebalance_frequency not in (None, "daily", "weekly", "monthly"):
            raise ValueError("rebalance_frequency must be daily, weekly or monthly")
        if self.split_stage not in (None, "train", "validation", "oos"):
            raise ValueError("split_stage must be one of train, validation or oos")
        if self.split_stage and not self.project_id:
            raise ValueError("split_stage requires project_id")
        return self


class SleeveInput(BaseModel):
    name: str = "Sleeve"
    code: str
    symbols: list[str] | None = None
    universe_index: str | None = None
    weight: float = 1.0

    @model_validator(mode="after")
    def _validate(self) -> "SleeveInput":
        if bool(self.symbols) == bool(self.universe_index):
            raise ValueError("Each sleeve needs exactly one of `symbols` or `universe_index`")
        return self


class PortfolioRunRequest(BaseModel):
    name: str | None = None
    sleeves: list[SleeveInput]
    start: date
    end: date
    lookback_days: int = Field(0, ge=0, le=3650)
    rebalance_frequency: str | None = None
    project_id: str | None = None
    split_stage: str | None = None

    @model_validator(mode="after")
    def _validate(self) -> "PortfolioRunRequest":
        if not self.sleeves:
            raise ValueError("At least one sleeve is required")
        if self.start >= self.end:
            raise ValueError("`start` must be before `end`")
        if self.rebalance_frequency not in (None, "daily", "weekly", "monthly"):
            raise ValueError("rebalance_frequency must be daily, weekly or monthly")
        if self.split_stage not in (None, "train", "validation", "oos"):
            raise ValueError("split_stage must be one of train, validation or oos")
        if self.split_stage and not self.project_id:
            raise ValueError("split_stage requires project_id")
        return self


class OptimizeRequest(PortfolioRunRequest):
    optimize_mode: str = "target_te"
    risk_aversion: float = Field(5.0, gt=0)
    target_tracking_error: float = Field(0.10, gt=0, le=2.0)
    bounds: dict[str, list[float]] = Field(default_factory=dict)
    # Sleeve allocation weights are re-estimated ex-ante using only sleeve return history
    # available at each rebalance date (walk-forward, no lookahead). Monthly by default.
    allocation_rebalance_frequency: str = "monthly"

    @model_validator(mode="after")
    def _validate_mode(self) -> "OptimizeRequest":
        if self.optimize_mode not in ("risk_aversion", "target_te"):
            raise ValueError("optimize_mode must be risk_aversion or target_te")
        if self.allocation_rebalance_frequency not in ("daily", "weekly", "monthly"):
            raise ValueError(
                "allocation_rebalance_frequency must be daily, weekly or monthly"
            )
        return self


class AccountingBacktestResponse(BaseModel):
    ok: bool
    error: str | None = None
    run_id: str | None = None
    nav: list[dict] = []
    returns: list[dict] = []
    cost_totals: dict = {}
    summary: dict = {}
    fills: list[dict] = []
    rejected: list[dict] = []
    events: list[dict] = []
    exposure: list[dict] = []
    cash_by_currency: list[dict] = []
    trial_balance: dict = {}
    accounting_identity: dict = {}
    pnl_attribution: dict = {}
    diagnostics: dict = {}
    benchmark: dict | None = None


class AccountingJobResponse(BaseModel):
    status: str
    completed: int = 0
    total: int = 0
    phase: str = ""
    result: AccountingBacktestResponse | None = None
    error: str | None = None


def _serialize_result(result) -> AccountingBacktestResponse:
    nav = [{"date": ts.date().isoformat(), "nav": float(v)} for ts, v in result.nav.items()]
    returns = [
        {"date": ts.date().isoformat(), "return": float(v)} for ts, v in result.returns.items()
    ]
    fills = [
        {
            "date": f.date.isoformat(),
            "symbol": f.symbol,
            "side": f.side,
            "quantity": float(f.quantity),
            "close_price": float(f.close_price),
            "fill_price": float(f.fill_price),
            "notional_local": float(f.notional_local),
            "commission_local": float(f.commission_local),
            "currency": f.currency,
            "participation": float(f.participation),
            "total_bps": float(f.total_bps),
            "asset_class": f.asset_class,
        }
        for f in result.fills
    ]
    rejected = [
        {
            "date": r.date.isoformat() if r.date else None,
            "symbol": r.symbol,
            "side": r.side,
            "requested_quantity": float(r.requested_quantity),
            "reason": r.reason,
            "target_weight": r.target_weight,
        }
        for r in result.rejected
    ]
    exposure = []
    for ts, row in result.exposure.iterrows():
        item = {"date": ts.date().isoformat()}
        item.update({k: float(v) for k, v in row.items()})
        exposure.append(item)
    cash_rows = []
    for ts, row in result.cash_by_currency.iterrows():
        item = {"date": ts.date().isoformat()}
        item.update({k: float(v) for k, v in row.items() if v == v})
        cash_rows.append(item)
    tb = result.final_trial_balance
    avg_nav = float(result.nav.mean()) if len(result.nav) else None
    summary = result.summary()
    return AccountingBacktestResponse(
        ok=True,
        nav=nav,
        returns=returns,
        cost_totals=result.cost_totals,
        summary=summary,
        fills=fills,
        rejected=rejected[:500],
        events=result.events[:500],
        exposure=exposure,
        cash_by_currency=cash_rows,
        trial_balance={
            "base_currency": tb["base_currency"],
            "total_debit": float(tb["total_debit"]),
            "total_credit": float(tb["total_credit"]),
            "balanced": tb["balanced"],
            "rows": [
                {
                    "account": r.account,
                    "account_type": r.account_type,
                    "debit": float(r.debit),
                    "credit": float(r.credit),
                }
                for r in tb["rows"]
            ],
        },
        accounting_identity={
            k: float(v) for k, v in result.ledger.equity_and_earnings().items()
        },
        pnl_attribution=build_pnl_attribution_from_ledger(
            result.ledger,
            avg_nav=avg_nav,
            base_currency=tb.get("base_currency") or getattr(result.ledger, "base_currency", ""),
        ),
        diagnostics=result.diagnostics,
        benchmark=getattr(result, "benchmark", None) or None,
    )


@router.get("/capabilities")
def get_capabilities() -> dict:
    """What the local Norgate subscription/trial currently exposes.  Read-only probe."""
    try:
        return NorgateLiveSource(max_workers=1).probe_capabilities()
    except Exception as exc:  # noqa: BLE001 - status endpoint should always answer
        return {"connected": False, "error": safe_error_message(exc, "probe_capabilities")}


def _run_response(result) -> AccountingBacktestResponse:
    return _serialize_result(result)


def _build_backtest_data(request: AccountingBacktestRequest) -> AccountingBacktestRequestData:
    return AccountingBacktestRequestData.from_settings(
        load_settings(),
        code=request.code,
        symbols=request.symbols,
        universe_index=request.universe_index,
        start=request.start,
        end=request.end,
        lookback_days=request.lookback_days,
        rebalance_frequency=request.rebalance_frequency,
    )


def _build_portfolio_data(request: PortfolioRunRequest, *, optimize: bool = False,
                          request_opt: OptimizeRequest | None = None) -> MultiSleeveRequestData:
    bounds = {}
    if request_opt is not None:
        bounds = {
            name: (float(pair[0]), float(pair[1]))
            for name, pair in request_opt.bounds.items()
            if len(pair) == 2
        }
    return MultiSleeveRequestData.from_settings(
        load_settings(),
        sleeves=_to_sleeves(request.sleeves),
        start=request.start,
        end=request.end,
        lookback_days=request.lookback_days,
        rebalance_frequency=request.rebalance_frequency,
        optimize_mode=request_opt.optimize_mode if request_opt is not None else "blend",
        risk_aversion=request_opt.risk_aversion if request_opt is not None else 5.0,
        target_tracking_error=request_opt.target_tracking_error if request_opt is not None else 0.10,
        bounds=bounds,
        allocation_rebalance_frequency=(
            request_opt.allocation_rebalance_frequency if request_opt is not None else "monthly"
        ),
    )


def _job_response(job_id: str) -> AccountingJobResponse:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"unknown job {job_id!r}")
    return AccountingJobResponse(
        status=job.status,
        completed=job.completed,
        total=job.total,
        phase=job.phase,
        result=job.result if isinstance(job.result, AccountingBacktestResponse) else None,
        error=job.error,
    )


def _start_accounting_job(work) -> dict:
    job = create_job()

    def runner(progress_cb):
        try:
            return work(progress_cb)
        except Exception as exc:  # noqa: BLE001 - surface job errors through job status
            return AccountingBacktestResponse(
                ok=False, error=safe_error_message(exc, "accounting_job")
            )

    run_in_background(job, runner)
    return {"job_id": job.id}


def _run_name(request, default_kind: str, result=None) -> str:
    name = getattr(request, "name", None)
    if name:
        return str(name)
    start = getattr(request, "start", None)
    end = getattr(request, "end", None)
    nav = getattr(result, "nav", None)
    if nav is not None and len(nav):
        try:
            start = nav.index[0].date()
            end = nav.index[-1].date()
        except Exception:  # noqa: BLE001 - fall back to request dates
            pass
    universe = getattr(request, "universe_index", None) or ", ".join(getattr(request, "symbols", None) or [])
    if universe:
        return f"{universe} ({start}..{end})"
    return f"{default_kind} ({start}..{end})"


def _sleeve_signature(items) -> list[tuple]:
    return sorted(
        (
            str(getattr(s, "name", "") or ""),
            str(getattr(s, "code", "") or ""),
            round(float(getattr(s, "weight", 0.0) or 0.0), 8),
            tuple(getattr(s, "symbols", None) or []),
            str(getattr(s, "universe_index", None) or ""),
        )
        for s in items
    )


def _request_matches_linked_portfolio(project, request) -> bool:
    from app.core import portfolio_store

    sleeves = getattr(request, "sleeves", None)
    if sleeves is None:
        return False
    wanted = _sleeve_signature(sleeves)
    portfolios = {p.id: p for p in portfolio_store.list_portfolios()}
    for portfolio_id in project.portfolio_ids:
        saved = portfolios.get(portfolio_id)
        if saved is None:
            continue
        if _sleeve_signature(saved.sleeves) == wanted and any(
            getattr(s, "layer_type", "alpha") == "beta" for s in saved.sleeves
        ) and any(getattr(s, "layer_type", "alpha") == "alpha" for s in saved.sleeves):
            return True
    return False


def _research_request_error(
    request, *, allow_oos: bool = False, oos_kind: str | None = None
) -> str | None:
    """Validate optional project/split-stage metadata, date immutability, freeze lifecycle and
    the one-time OOS lock.

    `allow_oos=True` permits the frozen one-time OOS stage on the saved layered portfolio.
    `oos_kind="optimize"` further requires a completed Validation optimization run on the
    project (the Risk & Optimization OOS path); plain portfolio OOS treats risk optimization as
    skipped/ignored and needs no validation-optimization record.
    """
    project_id = getattr(request, "project_id", None)
    stage = getattr(request, "split_stage", None)
    if not project_id and not stage:
        return None
    if stage and not project_id:
        return "split_stage requires project_id"
    if not project_id:
        return None
    project = project_store.get_project(project_id)
    if project is None:
        return f"Unknown project {project_id!r}."
    if project.splits is None:
        return f"Project {project.name!r} has no train/validation/OOS date splits configured."
    start = getattr(request, "start", None)
    end = getattr(request, "end", None)
    if stage:
        mismatch = validate_stage_window(project.splits, stage, start, end)
        if mismatch:
            return mismatch

    oos_start = date.fromisoformat(project.splits.oos.start)
    if project.status == "building":
        # OOS data is inaccessible under any circumstances while the project is still being
        # built; even custom dates may not extend into/through the OOS window.
        touches_oos = stage == "oos"
        if start is not None and end is not None:
            try:
                touches_oos = touches_oos or date.fromisoformat(str(end)) >= oos_start
            except (TypeError, ValueError):
                touches_oos = True
        if touches_oos:
            return (
                "OOS data is locked until the project is frozen. Use Train or Validation dates "
                f"(end on or before {project.splits.validation.end}); freeze the fully layered "
                "project to unlock the one-time OOS test."
            )
        return None

    # Frozen / deployed projects are immutable and deploy-only.
    if stage != "oos":
        return (
            "Project is frozen and deploy-only; only the one-time OOS test on the full layered "
            "portfolio is available before deployment."
        )
    if not allow_oos:
        return (
            "OOS test is only available on the full layered portfolio (Portfolio & Layers), not "
            "on individual strategies or optimization."
        )
    if project.oos_evaluated:
        return (
            "Out-of-sample test has already been evaluated for this project; it is a one-time "
            "test and the project is deploy-only."
        )
    if project.status != "frozen":
        return "Project must be frozen before accessing OOS data."
    if not _request_matches_linked_portfolio(project, request):
        return (
            "OOS test must run on the project's saved layered portfolio (alpha + beta sleeves). "
            "Open the linked portfolio in Portfolio & Layers and run the OOS window from there."
        )
    if oos_kind == "optimize":
        if not project.validation_optimization_run_id:
            return (
                "Run a Validation optimization for this project while it is building first, or skip "
                "optimization and run the fixed-weights one-time OOS test in Portfolio & Layers."
            )
        recorded_mode = project.validation_optimization_mode
        req_mode = getattr(request, "optimize_mode", None)
        if recorded_mode and req_mode and str(req_mode) != str(recorded_mode):
            return (
                f"OOS optimization must use the recorded Validation optimize_mode "
                f"{recorded_mode!r}, not {req_mode!r}."
            )
        recorded_te = project.validation_optimization_target_tracking_error
        req_te = getattr(request, "target_tracking_error", None)
        if recorded_te is not None and req_te is not None:
            try:
                if abs(float(req_te) - float(recorded_te)) > 1e-9:
                    return (
                        "OOS optimization must use the recorded Validation target_tracking_error "
                        f"{float(recorded_te)!r}, not {float(req_te)!r}."
                    )
            except (TypeError, ValueError):
                return "target_tracking_error must match the recorded Validation optimization."
        recorded_freq = project.validation_optimization_allocation_rebalance_frequency
        req_freq = getattr(request, "allocation_rebalance_frequency", None)
        if recorded_freq and req_freq and str(req_freq) != str(recorded_freq):
            return (
                "OOS optimization must use the recorded Validation "
                f"allocation_rebalance_frequency {recorded_freq!r}, not {req_freq!r}."
            )
    return None


def _oos_summary_metrics(summary: dict) -> dict:
    keys = (
        "initial_capital", "final_nav", "total_return", "annualized_return",
        "annualized_vol", "sharpe", "sortino", "calmar", "max_drawdown",
        "trading_days", "fills", "rejected",
    )
    out: dict = {}
    for key in keys:
        if key in summary and summary[key] is not None:
            out[key] = summary[key]
    return out


def _finalize_run(result, *, kind: str, request, request_dict: dict) -> AccountingBacktestResponse:
    payload = _serialize_result(result)
    project_id = getattr(request, "project_id", None)
    split_stage = getattr(request, "split_stage", None)
    if payload.ok:
        run_name = _run_name(request, kind, result)
        try:
            payload.run_id = run_store.save_run(
                result,
                kind=kind,
                name=run_name,
                serialized=payload.model_dump(),
                request=request_dict,
                settings=load_settings().model_dump(),
            )
        except Exception as exc:  # noqa: BLE001 - don't fail the backtest on persistence issues
            payload.run_id = None
            payload.diagnostics = {
                **payload.diagnostics,
                "run_save_error": safe_error_message(exc, "save_run"),
            }
        if project_id and split_stage:
            payload.diagnostics = {
                **payload.diagnostics,
                "research_window": {
                    "project_id": project_id,
                    "split_stage": split_stage,
                },
            }
        if project_id and split_stage == "validation" and kind == "optimize":
            try:
                opt_diag = result.diagnostics.get("optimization") or {}
                project_store.record_validation_optimization(
                    project_id,
                    run_id=payload.run_id,
                    name=run_name,
                    summary=_oos_summary_metrics(payload.summary),
                    mode=opt_diag.get("optimize_mode"),
                    target_tracking_error=opt_diag.get("target_tracking_error"),
                    allocation_rebalance_frequency=opt_diag.get(
                        "allocation_rebalance_frequency"
                    ),
                )
            except Exception as exc:  # noqa: BLE001 - metadata failure must not fail the run
                payload.diagnostics = {
                    **payload.diagnostics,
                    "validation_optimization_record_error": safe_error_message(
                        exc, "record_validation_optimization"
                    ),
                }
        if project_id and split_stage == "oos":
            try:
                updated, oos_error = project_store.record_oos_evaluation(
                    project_id,
                    run_id=payload.run_id,
                    kind=kind,
                    name=run_name,
                    summary=_oos_summary_metrics(payload.summary),
                    framework="risk_optimization" if kind == "optimize" else "fixed_layers",
                )
            except Exception as exc:  # noqa: BLE001 - surface recording failures cleanly
                updated, oos_error = None, safe_error_message(exc, "record_oos_evaluation")
            if oos_error:
                payload = payload.model_copy(update={"ok": False, "error": oos_error})
            elif updated is not None:
                payload.diagnostics = {
                    **payload.diagnostics,
                    "oos_evaluated": True,
                    "oos_evaluated_at": updated.oos_evaluated_at,
                    "oos_evaluation_run_id": updated.oos_evaluation_run_id,
                    "oos_framework": updated.oos_framework,
                }
    return payload


@router.post("/backtest/run", response_model=AccountingBacktestResponse)
def run_accounting_backtest_route(request: AccountingBacktestRequest) -> AccountingBacktestResponse:
    stage_error = _research_request_error(request)
    if stage_error:
        return AccountingBacktestResponse(ok=False, error=stage_error)
    try:
        data = _build_backtest_data(request)
        result = run_accounting_backtest(data)
    except Exception as exc:  # noqa: BLE001 - surface errors cleanly, same as /backtest/run
        return AccountingBacktestResponse(
            ok=False, error=safe_error_message(exc, "accounting_backtest")
        )
    return _finalize_run(result, kind="backtest", request=request, request_dict=request.model_dump(mode="json"))


@router.post("/backtest/start")
def start_accounting_backtest_route(request: AccountingBacktestRequest) -> dict:
    def work(progress_cb):
        stage_error = _research_request_error(request)
        if stage_error:
            return AccountingBacktestResponse(ok=False, error=stage_error)
        data = _build_backtest_data(request)
        result = run_accounting_backtest(data, progress_cb=progress_cb)
        return _finalize_run(
            result, kind="backtest", request=request,
            request_dict=request.model_dump(mode="json"),
        )
    return _start_accounting_job(work)


@router.post("/portfolio/start")
def start_portfolio_backtest_route(request: PortfolioRunRequest) -> dict:
    def work(progress_cb):
        stage_error = _research_request_error(request, allow_oos=True)
        if stage_error:
            return AccountingBacktestResponse(ok=False, error=stage_error)
        data = _build_portfolio_data(request)
        result = run_accounting_portfolio(data, progress_cb=progress_cb)
        return _finalize_run(
            result, kind="portfolio", request=request,
            request_dict=request.model_dump(mode="json"),
        )
    return _start_accounting_job(work)


@router.post("/optimize/start")
def start_optimize_route(request: OptimizeRequest) -> dict:
    def work(progress_cb):
        stage_error = _research_request_error(request, allow_oos=True, oos_kind="optimize")
        if stage_error:
            return AccountingBacktestResponse(ok=False, error=stage_error)
        data = _build_portfolio_data(request, optimize=True, request_opt=request)
        result = run_accounting_optimize(data, progress_cb=progress_cb)
        return _finalize_run(
            result, kind="optimize", request=request,
            request_dict=request.model_dump(mode="json"),
        )
    return _start_accounting_job(work)


@router.get("/jobs/{job_id}", response_model=AccountingJobResponse)
def get_accounting_job(job_id: str) -> AccountingJobResponse:
    return _job_response(job_id)


def _to_sleeves(sleeves: list[SleeveInput]) -> list[SleeveRequestData]:
    return [
        SleeveRequestData(
            name=s.name, code=s.code, symbols=s.symbols,
            universe_index=s.universe_index, weight=s.weight,
        )
        for s in sleeves
    ]


@router.post("/portfolio/run", response_model=AccountingBacktestResponse)
def run_portfolio_backtest_route(request: PortfolioRunRequest) -> AccountingBacktestResponse:
    stage_error = _research_request_error(request, allow_oos=True)
    if stage_error:
        return AccountingBacktestResponse(ok=False, error=stage_error)
    try:
        data = _build_portfolio_data(request)
        result = run_accounting_portfolio(data)
    except Exception as exc:  # noqa: BLE001
        return AccountingBacktestResponse(
            ok=False, error=safe_error_message(exc, "accounting_portfolio")
        )
    return _finalize_run(result, kind="portfolio", request=request, request_dict=request.model_dump(mode="json"))


@router.post("/optimize", response_model=AccountingBacktestResponse)
def run_optimize_route(request: OptimizeRequest) -> AccountingBacktestResponse:
    stage_error = _research_request_error(request, allow_oos=True, oos_kind="optimize")
    if stage_error:
        return AccountingBacktestResponse(ok=False, error=stage_error)
    try:
        data = _build_portfolio_data(request, optimize=True, request_opt=request)
        result = run_accounting_optimize(data)
    except Exception as exc:  # noqa: BLE001
        return AccountingBacktestResponse(
            ok=False, error=safe_error_message(exc, "accounting_optimize")
        )
    return _finalize_run(result, kind="optimize", request=request, request_dict=request.model_dump(mode="json"))


@router.get("/runs/{run_id}")
def get_accounting_run(run_id: str) -> dict:
    run = run_store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"unknown run {run_id!r}")
    result = run.get("result") or {}
    existing_pnl = result.get("pnl_attribution") if isinstance(result, dict) else None
    if isinstance(result, dict) and (
        not isinstance(existing_pnl, dict) or "assets" not in existing_pnl
    ):
        nav_values = [
            float(p.get("nav"))
            for p in (result.get("nav") or [])
            if isinstance(p, dict) and p.get("nav") is not None
        ]
        avg_nav = sum(nav_values) / len(nav_values) if nav_values else None
        result = {
            **result,
            "pnl_attribution": build_pnl_attribution_from_serialized(
                result, avg_nav=avg_nav, summary=run.get("summary") or {}
            ),
        }
        run = {**run, "result": result}
    return run


@router.get("/runs/{run_id}/holdings")
def get_run_holdings(run_id: str, date: str | None = None) -> dict:
    if run_store.get_run(run_id) is None:
        raise HTTPException(status_code=404, detail=f"unknown run {run_id!r}")
    return run_store.get_holdings(run_id, date)


@router.get("/runs/{run_id}/ledger")
def get_run_ledger(
    run_id: str,
    date_from: str | None = None,
    date_to: str | None = None,
    account: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
) -> dict:
    if run_store.get_run(run_id) is None:
        raise HTTPException(status_code=404, detail=f"unknown run {run_id!r}")
    return run_store.get_ledger(
        run_id, date_from=date_from, date_to=date_to, account=account,
        page=page, page_size=page_size,
    )


@router.get("/runs/{run_id}/events")
def get_run_events(run_id: str) -> dict:
    if run_store.get_run(run_id) is None:
        raise HTTPException(status_code=404, detail=f"unknown run {run_id!r}")
    return {"events": run_store.get_events(run_id)}


@router.get("/runs/{run_id}/trades")
def get_run_trades(run_id: str) -> dict:
    if run_store.get_run(run_id) is None:
        raise HTTPException(status_code=404, detail=f"unknown run {run_id!r}")
    return run_store.get_trades(run_id)


@router.get("/runs/{run_id}/export")
def export_run(
    run_id: str,
    format: str = Query("csv", pattern="^(csv|excel|pdf)$"),
    template: str = Query("board_review", pattern="^(board_review|ic_pack|fact_sheet)$"),
) -> Response:
    """Export latest-run artifacts; PDF templates: board_review (default), ic_pack, fact_sheet."""
    if run_store.get_run(run_id) is None:
        raise HTTPException(status_code=404, detail=f"unknown run {run_id!r}")
    try:
        if format == "csv":
            data = run_reporting.export_csv_zip(run_id)
            return Response(content=data, media_type="application/zip", headers={
                "Content-Disposition": f'attachment; filename="heimdall_{run_id}.zip"'
            })
        if format == "excel":
            data = run_reporting.export_excel(run_id)
            return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={
                "Content-Disposition": f'attachment; filename="heimdall_{run_id}.xlsx"'
            })
        data = run_reporting.export_pdf(run_id, template=template)
        return Response(content=data, media_type="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="heimdall_{run_id}_{template}.pdf"'
        })
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=safe_error_message(exc, "export_run")) from exc


@router.get("/books")
def list_books() -> list[dict]:
    if not _DB_PATH.exists():
        return []
    with LedgerStore(_DB_PATH) as store:
        return store.list_books()


@router.get("/books/{book_id}/trial-balance")
def get_trial_balance(book_id: str) -> dict:
    if not _DB_PATH.exists():
        raise HTTPException(status_code=404, detail="no accounting books exist yet")
    with LedgerStore(_DB_PATH) as store:
        try:
            ledger = store.load_ledger(book_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"unknown book {book_id!r}") from exc
    tb = ledger.trial_balance()
    return {
        "book_id": book_id,
        "base_currency": ledger.base_currency,
        "balanced": tb["balanced"],
        "total_debit": float(tb["total_debit"]),
        "total_credit": float(tb["total_credit"]),
        "rows": [
            {
                "account": r.account,
                "account_type": r.account_type,
                "debit": float(r.debit),
                "credit": float(r.credit),
            }
            for r in tb["rows"]
        ],
        "equity_and_earnings": {
            k: float(v) for k, v in ledger.equity_and_earnings().items()
        },
        "entries": len(ledger.entries),
    }
