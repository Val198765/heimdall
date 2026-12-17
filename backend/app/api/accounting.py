"""Accounting API: ledger-backed backtests, Norgate capability probe and book reports."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from app.accounting.execution import ExecutionConfig
from app.accounting.service import AccountingBacktestRequestData, run_accounting_backtest
from app.accounting.store import LedgerStore
from app.core.safe_errors import safe_error_message
from app.data.norgate_live_source import NorgateLiveSource

router = APIRouter(prefix="/accounting", tags=["accounting"])

_DB_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "accounting.sqlite"


class ExecutionParams(BaseModel):
    max_participation_rate: float = Field(0.03, gt=0, le=1)
    adv_window: int = Field(30, ge=1, le=252)
    auction_spread_bps: float = Field(2.0, ge=0)
    slippage_bps: float = Field(3.0, ge=0)
    impact_bps: float = Field(5.0, ge=0)
    commission_per_share: float = Field(0.005, ge=0)
    min_commission: float = Field(1.0, ge=0)
    commission_bps: float = Field(0.0, ge=0)
    futures_commission_per_contract: float = Field(2.5, ge=0)
    min_price: float = Field(1.0, ge=0)
    min_adv_dollars: float = Field(1_000_000.0, ge=0)
    carry_residual: bool = True
    max_residual_calendar_days: int = Field(5, ge=0, le=60)

    def to_dataclass(self) -> ExecutionConfig:
        return ExecutionConfig(**self.model_dump())


class AccountingBacktestRequest(BaseModel):
    code: str
    symbols: list[str] | None = None
    universe_index: str | None = None
    start: date
    end: date
    base_currency: str = Field("USD", min_length=3, max_length=3)
    initial_capital: float = Field(1_000_000.0, gt=0)
    lookback_days: int = Field(0, ge=0, le=3650)
    rebalance_frequency: str | None = None
    execution: ExecutionParams = Field(default_factory=ExecutionParams)
    cash_parking_spread: float = Field(0.0, ge=0)
    margin_spread: float = Field(0.01, ge=0)
    fx_spread_bps: float = Field(5.0, ge=0)
    allow_margin: bool = True
    mer_annual: float = Field(0.0, ge=0)
    default_policy_rate: float = Field(0.0, ge=-0.25, le=1.0)
    policy_rate_symbols: dict[str, str] = Field(default_factory=dict)
    fx_symbols: dict[str, str] = Field(default_factory=dict)
    max_workers: int = Field(8, ge=1, le=32)

    @model_validator(mode="after")
    def _validate(self) -> "AccountingBacktestRequest":
        if bool(self.symbols) == bool(self.universe_index):
            raise ValueError("Provide exactly one of `symbols` or `universe_index`")
        if self.start >= self.end:
            raise ValueError("`start` must be before `end`")
        if self.rebalance_frequency not in (None, "daily", "weekly", "monthly"):
            raise ValueError("rebalance_frequency must be daily, weekly or monthly")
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


@router.post("/backtest/run", response_model=AccountingBacktestResponse)
def run_accounting_backtest_route(request: AccountingBacktestRequest) -> AccountingBacktestResponse:
    data = AccountingBacktestRequestData(
        code=request.code,
        symbols=request.symbols,
        universe_index=request.universe_index,
        start=request.start,
        end=request.end,
        base_currency=request.base_currency.upper(),
        initial_capital=request.initial_capital,
        lookback_days=request.lookback_days,
        rebalance_frequency=request.rebalance_frequency,
        execution=request.execution.to_dataclass(),
        cash_parking_spread=request.cash_parking_spread,
        margin_spread=request.margin_spread,
        fx_spread_bps=request.fx_spread_bps,
        allow_margin=request.allow_margin,
        mer_annual=request.mer_annual,
        default_policy_rate=request.default_policy_rate,
        policy_rate_symbols=dict(request.policy_rate_symbols),
        fx_symbols=dict(request.fx_symbols),
        max_workers=request.max_workers,
    )
    try:
        result = run_accounting_backtest(data)
    except Exception as exc:  # noqa: BLE001 - surface errors cleanly, same as /backtest/run
        return AccountingBacktestResponse(
            ok=False, error=safe_error_message(exc, "accounting_backtest")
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
