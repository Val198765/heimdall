"""Accounting API: ledger-backed backtests, Norgate capability probe and book reports."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from app.accounting.service import (
    AccountingBacktestRequestData,
    MultiSleeveRequestData,
    SleeveRequestData,
    run_accounting_backtest,
    run_accounting_optimize,
    run_accounting_portfolio,
)
from app.accounting.store import LedgerStore
from app.core.safe_errors import safe_error_message
from app.core.settings_store import load_settings
from app.data.norgate_live_source import NorgateLiveSource

router = APIRouter(prefix="/accounting", tags=["accounting"])

_DB_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "accounting.sqlite"


class AccountingBacktestRequest(BaseModel):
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
    diagnostics: dict = {}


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
    return AccountingBacktestResponse(
        ok=True,
        nav=nav,
        returns=returns,
        cost_totals=result.cost_totals,
        summary=result.summary(),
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
        diagnostics=result.diagnostics,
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


@router.post("/backtest/run", response_model=AccountingBacktestResponse)
def run_accounting_backtest_route(request: AccountingBacktestRequest) -> AccountingBacktestResponse:
    settings = load_settings()
    data = AccountingBacktestRequestData.from_settings(
        settings,
        code=request.code,
        symbols=request.symbols,
        universe_index=request.universe_index,
        start=request.start,
        end=request.end,
        lookback_days=request.lookback_days,
        rebalance_frequency=request.rebalance_frequency,
    )
    try:
        result = run_accounting_backtest(data)
    except Exception as exc:  # noqa: BLE001 - surface errors cleanly, same as /backtest/run
        return AccountingBacktestResponse(
            ok=False, error=safe_error_message(exc, "accounting_backtest")
        )
    return _serialize_result(result)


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
    settings = load_settings()
    data = MultiSleeveRequestData.from_settings(
        settings,
        sleeves=_to_sleeves(request.sleeves),
        start=request.start,
        end=request.end,
        lookback_days=request.lookback_days,
        rebalance_frequency=request.rebalance_frequency,
        optimize_mode="blend",
    )
    try:
        result = run_accounting_portfolio(data)
    except Exception as exc:  # noqa: BLE001
        return AccountingBacktestResponse(
            ok=False, error=safe_error_message(exc, "accounting_portfolio")
        )
    return _serialize_result(result)


@router.post("/optimize", response_model=AccountingBacktestResponse)
def run_optimize_route(request: OptimizeRequest) -> AccountingBacktestResponse:
    settings = load_settings()
    bounds = {
        name: (float(pair[0]), float(pair[1]))
        for name, pair in request.bounds.items()
        if len(pair) == 2
    }
    data = MultiSleeveRequestData.from_settings(
        settings,
        sleeves=_to_sleeves(request.sleeves),
        start=request.start,
        end=request.end,
        lookback_days=request.lookback_days,
        rebalance_frequency=request.rebalance_frequency,
        optimize_mode=request.optimize_mode,
        risk_aversion=request.risk_aversion,
        target_tracking_error=request.target_tracking_error,
        bounds=bounds,
    )
    try:
        result = run_accounting_optimize(data)
    except Exception as exc:  # noqa: BLE001
        return AccountingBacktestResponse(
            ok=False, error=safe_error_message(exc, "accounting_optimize")
        )
    return _serialize_result(result)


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
