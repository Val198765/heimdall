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

    @model_validator(mode="after")
    def _validate(self) -> "AccountingBacktestRequest":
        if bool(self.symbols) == bool(self.universe_index):
            raise ValueError("Provide exactly one of `symbols` or `universe_index`")
        if self.start >= self.end:
            raise ValueError("`start` must be before `end`")
        if self.rebalance_frequency not in (None, "daily", "weekly", "monthly"):
            raise ValueError("rebalance_frequency must be daily, weekly or monthly")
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

    @model_validator(mode="after")
    def _validate(self) -> "PortfolioRunRequest":
        if not self.sleeves:
            raise ValueError("At least one sleeve is required")
        if self.start >= self.end:
            raise ValueError("`start` must be before `end`")
        if self.rebalance_frequency not in (None, "daily", "weekly", "monthly"):
            raise ValueError("rebalance_frequency must be daily, weekly or monthly")
        return self


class OptimizeRequest(PortfolioRunRequest):
    optimize_mode: str = "risk_aversion"
    risk_aversion: float = Field(5.0, gt=0)
    target_tracking_error: float = Field(0.10, gt=0, le=2.0)
    bounds: dict[str, list[float]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_mode(self) -> "OptimizeRequest":
        if self.optimize_mode not in ("risk_aversion", "target_te"):
            raise ValueError("optimize_mode must be risk_aversion or target_te")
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


def _finalize_run(result, *, kind: str, request, request_dict: dict) -> AccountingBacktestResponse:
    payload = _serialize_result(result)
    if payload.ok:
        try:
            payload.run_id = run_store.save_run(
                result,
                kind=kind,
                name=_run_name(request, kind, result),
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
    return payload


@router.post("/backtest/run", response_model=AccountingBacktestResponse)
def run_accounting_backtest_route(request: AccountingBacktestRequest) -> AccountingBacktestResponse:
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
