"""Read-only reconciliation preview: actual IBKR paper account vs the app's local blotter.

Compares the current broker account snapshot and open orders against the append-only blotter
(`core/blotter_store.py`) to surface mismatches for a human to inspect. This module is purely
read-only and never places, modifies, or cancels orders.

Deliberately no `reqExecutions`/commission-report pull in this version: `ib_async`'s execution
and commission-report state is session-scoped and the commission report arrives asynchronously
after fills, so it is not a reliable synchronous reconciliation source across Gateway restarts
or older blotter entries. We reconcile from `get_account()` + `list_open_orders()` + the blotter
and report the limitation explicitly; fill/commission gaps show up as checks.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.core.blotter_store import BlotterEntry
from app.live.ibkr_client import AccountSnapshot, OrderStatusSnapshot

EPSILON = 1e-6

LIMITATIONS = [
    "Read-only preview: no orders are placed, modified, or cancelled.",
    "Broker positions are compared with blotter filled quantities at the current broker "
    "snapshot; pre-existing or externally-held positions appear as informational differences.",
    "Open-order state is scoped to the current IB Gateway/TWS session. Completed orders, "
    "executions, and actual IBKR commission reports are not fetched.",
    "Blotter cost/commission fields are submission-time estimates, not reconciled against "
    "actual broker commissions.",
    "Cash figures are broker-reported only; there is no local cash ledger to reconcile against.",
]

# Blotter statuses that imply an order should still be working at the broker. Used only to flag
# an informational "not in current open orders" check (completed orders are not fetched).
_WORKING_STATUSES = {
    "submitted",
    "presubmitted",
    "pendingSubmit".lower(),
    "apipending",
    "pendingcancel",
}


class BrokerPositionOut(BaseModel):
    symbol: str
    quantity: float
    market_price: float = 0.0
    market_value: float = 0.0
    average_cost: float = 0.0


class BrokerAccountOut(BaseModel):
    account_id: str = ""
    net_liquidation: float = 0.0
    total_cash_value: float = 0.0
    buying_power: float = 0.0
    base_currency: str = "USD"
    cash_by_currency: dict[str, float] = Field(default_factory=dict)
    positions: list[BrokerPositionOut] = Field(default_factory=list)


class BlotterTradeOut(BaseModel):
    submission_id: str = ""
    timestamp: str = ""
    portfolio_id: str = ""
    portfolio_name: str = ""
    symbol: str
    side: str
    quantity: float
    price: float = 0.0
    order_id: int | None = None
    order_status: str | None = None
    filled: float | None = None
    avg_fill_price: float | None = None


class OpenOrderOut(BaseModel):
    order_id: int
    symbol: str
    action: str
    order_type: str
    quantity: float
    filled: float
    remaining: float
    status: str
    avg_fill_price: float


class PositionComparisonOut(BaseModel):
    symbol: str
    broker_quantity: float
    blotter_filled_net_quantity: float
    difference: float
    matches: bool
    note: str = ""


class ReconciliationCheckOut(BaseModel):
    code: str
    severity: str = "info"  # "info" | "warning"
    symbol: str | None = None
    order_id: int | None = None
    message: str


class CashSummaryOut(BaseModel):
    net_liquidation: float = 0.0
    total_cash_value: float = 0.0
    buying_power: float = 0.0
    base_currency: str = "USD"
    cash_by_currency: dict[str, float] = Field(default_factory=dict)


class ReconciliationReport(BaseModel):
    ok: bool = True
    read_only: bool = True
    as_of: str = ""
    account: BrokerAccountOut | None = None
    cash_summary: CashSummaryOut | None = None
    blotter_trades: list[BlotterTradeOut] = Field(default_factory=list)
    open_orders: list[OpenOrderOut] = Field(default_factory=list)
    positions: list[PositionComparisonOut] = Field(default_factory=list)
    checks: list[ReconciliationCheckOut] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=lambda: list(LIMITATIONS))
    error: str | None = None


def _fmt_qty(value: float) -> str:
    return f"{value:g}"


def _signed_filled(side: str, filled: float) -> float:
    normalized = (side or "").strip().upper()
    if normalized in ("BUY", "BOT"):
        return filled
    if normalized in ("SELL", "SLD"):
        return -filled
    return 0.0


def build_reconciliation_report(
    account: AccountSnapshot,
    blotter_entries: list[BlotterEntry] | None = None,
    open_orders: list[OrderStatusSnapshot] | None = None,
    open_orders_error: str | None = None,
    now: datetime | None = None,
) -> ReconciliationReport:
    """Build the read-only reconciliation report from already-fetched data (pure/testable)."""
    blotter_entries = blotter_entries or []
    open_orders = open_orders or []
    as_of = (now or datetime.now(UTC)).astimezone(UTC).isoformat()

    # --- Broker snapshot ---------------------------------------------------------------
    broker_positions: dict[str, BrokerPositionOut] = {}
    for symbol, quantity in account.positions.items():
        if abs(float(quantity)) > EPSILON:
            broker_positions[symbol] = BrokerPositionOut(
                symbol=symbol, quantity=float(quantity)
            )
    for detail in account.position_details:
        broker_positions[detail.symbol] = BrokerPositionOut(
            symbol=detail.symbol,
            quantity=float(detail.quantity),
            market_price=float(detail.market_price),
            market_value=float(detail.market_value),
            average_cost=float(detail.average_cost),
        )
    broker_positions = {
        symbol: pos for symbol, pos in broker_positions.items() if abs(pos.quantity) > EPSILON
    }

    account_out = BrokerAccountOut(
        account_id=account.account_id,
        net_liquidation=account.net_liquidation,
        total_cash_value=account.total_cash_value,
        buying_power=account.buying_power,
        base_currency=account.base_currency,
        cash_by_currency=dict(account.cash_by_currency),
        positions=[broker_positions[s] for s in sorted(broker_positions)],
    )
    cash_summary = CashSummaryOut(
        net_liquidation=account.net_liquidation,
        total_cash_value=account.total_cash_value,
        buying_power=account.buying_power,
        base_currency=account.base_currency,
        cash_by_currency=dict(account.cash_by_currency),
    )

    # --- Blotter flattening + expected net filled quantities ---------------------------
    blotter_trades: list[BlotterTradeOut] = []
    filled_net_by_symbol: dict[str, float] = {}
    traded_symbols: set[str] = set()
    blotter_order_ids: set[int] = set()
    for entry in blotter_entries:
        for trade in entry.trades:
            blotter_trades.append(
                BlotterTradeOut(
                    submission_id=entry.id,
                    timestamp=entry.timestamp,
                    portfolio_id=entry.portfolio_id,
                    portfolio_name=entry.portfolio_name,
                    symbol=trade.symbol,
                    side=trade.side,
                    quantity=float(trade.quantity),
                    price=float(trade.price),
                    order_id=trade.order_id,
                    order_status=trade.order_status,
                    filled=trade.filled,
                    avg_fill_price=trade.avg_fill_price,
                )
            )
            traded_symbols.add(trade.symbol)
            filled_net_by_symbol.setdefault(trade.symbol, 0.0)
            if trade.filled is not None:
                filled_net_by_symbol[trade.symbol] += _signed_filled(trade.side, trade.filled)
            if trade.order_id is not None:
                blotter_order_ids.add(trade.order_id)

    open_orders_out = [
        OpenOrderOut(
            order_id=o.order_id,
            symbol=o.symbol,
            action=o.action,
            order_type=o.order_type,
            quantity=o.quantity,
            filled=o.filled,
            remaining=o.remaining,
            status=o.status,
            avg_fill_price=o.avg_fill_price,
        )
        for o in open_orders
    ]
    open_orders_by_id = {o.order_id: o for o in open_orders}

    # --- Checks ------------------------------------------------------------------------
    checks: list[ReconciliationCheckOut] = []

    if open_orders_error:
        checks.append(
            ReconciliationCheckOut(
                code="open_orders_unavailable",
                severity="warning",
                message=f"Could not read broker open orders: {open_orders_error}",
            )
        )

    all_symbols = sorted(set(broker_positions) | set(filled_net_by_symbol))
    position_comparisons: list[PositionComparisonOut] = []
    for symbol in all_symbols:
        broker_qty = broker_positions[symbol].quantity if symbol in broker_positions else 0.0
        blotter_net = filled_net_by_symbol.get(symbol, 0.0)
        difference = broker_qty - blotter_net
        matches = abs(difference) <= EPSILON
        note = (
            "Matches blotter filled net quantity."
            if matches
            else "Difference may reflect pre-existing or externally-held positions; "
            "informational only."
        )
        position_comparisons.append(
            PositionComparisonOut(
                symbol=symbol,
                broker_quantity=broker_qty,
                blotter_filled_net_quantity=blotter_net,
                difference=difference,
                matches=matches,
                note=note,
            )
        )
        if not matches:
            checks.append(
                ReconciliationCheckOut(
                    code="position_difference",
                    severity="info",
                    symbol=symbol,
                    message=(
                        f"{symbol}: broker quantity {_fmt_qty(broker_qty)} vs blotter-filled net "
                        f"{_fmt_qty(blotter_net)} (difference {_fmt_qty(difference)})."
                    ),
                )
            )
        if abs(broker_qty) > EPSILON and symbol not in traded_symbols:
            checks.append(
                ReconciliationCheckOut(
                    code="orphan_broker_position",
                    severity="info",
                    symbol=symbol,
                    message=(
                        f"Broker holds {_fmt_qty(broker_qty)} {symbol} with no blotter trades "
                        "referencing it (pre-existing or externally-held position)."
                    ),
                )
            )

    for trade in blotter_trades:
        if trade.order_id is None:
            checks.append(
                ReconciliationCheckOut(
                    code="missing_order_id",
                    severity="warning",
                    symbol=trade.symbol,
                    message=(
                        f"Blotter trade {trade.symbol} {trade.side} "
                        f"{_fmt_qty(trade.quantity)} has no broker order_id "
                        "(rejected before assignment or confirmation missing)."
                    ),
                )
            )
            continue

        if trade.filled is None:
            checks.append(
                ReconciliationCheckOut(
                    code="missing_fill",
                    severity="warning",
                    symbol=trade.symbol,
                    order_id=trade.order_id,
                    message=(
                        f"Blotter order #{trade.order_id} ({trade.symbol}) has no recorded "
                        "filled quantity."
                    ),
                )
            )

        open_order = open_orders_by_id.get(trade.order_id)
        if open_order is None:
            if (trade.order_status or "").strip().lower() in _WORKING_STATUSES:
                checks.append(
                    ReconciliationCheckOut(
                        code="order_not_open",
                        severity="info",
                        symbol=trade.symbol,
                        order_id=trade.order_id,
                        message=(
                            f"Blotter order #{trade.order_id} ({trade.symbol}) is not in the "
                            "current broker open-order book (may have completed/cancelled or "
                            "Gateway session restarted)."
                        ),
                    )
                )
            continue

        if (
            trade.order_status
            and open_order.status
            and trade.order_status.strip().lower() != open_order.status.strip().lower()
        ):
            checks.append(
                ReconciliationCheckOut(
                    code="order_status_mismatch",
                    severity="warning",
                    symbol=trade.symbol,
                    order_id=trade.order_id,
                    message=(
                        f"Order #{trade.order_id} ({trade.symbol}): blotter recorded status "
                        f"{trade.order_status!r} but broker open order reports "
                        f"{open_order.status!r}."
                    ),
                )
            )

        if trade.filled is not None and abs(float(trade.filled) - float(open_order.filled)) > EPSILON:
            checks.append(
                ReconciliationCheckOut(
                    code="filled_quantity_mismatch",
                    severity="warning",
                    symbol=trade.symbol,
                    order_id=trade.order_id,
                    message=(
                        f"Order #{trade.order_id} ({trade.symbol}): blotter filled "
                        f"{_fmt_qty(float(trade.filled))} vs broker open order filled "
                        f"{_fmt_qty(float(open_order.filled))}."
                    ),
                )
            )

    for open_order in open_orders:
        if open_order.order_id not in blotter_order_ids:
            checks.append(
                ReconciliationCheckOut(
                    code="broker_order_not_in_blotter",
                    severity="info",
                    symbol=open_order.symbol,
                    order_id=open_order.order_id,
                    message=(
                        f"Broker open order #{open_order.order_id} ({open_order.symbol} "
                        f"{open_order.action} {_fmt_qty(open_order.quantity)}) is not in the "
                        "local blotter (placed via TWS/another client or pre-existing)."
                    ),
                )
            )

    return ReconciliationReport(
        ok=True,
        read_only=True,
        as_of=as_of,
        account=account_out,
        cash_summary=cash_summary,
        blotter_trades=blotter_trades,
        open_orders=open_orders_out,
        positions=position_comparisons,
        checks=checks,
        limitations=list(LIMITATIONS),
    )
