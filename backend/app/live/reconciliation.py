"""Read-only reconciliation preview: actual IBKR paper account vs the app's local blotter.

Compares the current broker account snapshot, open orders, and broker executions against the
append-only blotter (`core/blotter_store.py`) to surface mismatches for a human to inspect. This
module is purely read-only and never places, modifies, or cancels orders.

Executions are fetched with `ib_async`'s blocking `IB.reqExecutions()` (see
`IBKRClient.get_executions`) and are scoped to what the current IB Gateway/TWS session can serve
(typically the current trading day/session), so older blotter entries may not have matching
executions after a Gateway restart. Actual commissions come from asynchronous IBKR
`CommissionReport` messages attached to fills after a brief wait -- ib_async has no synchronous
`reqCommissionReport`, so commissions are best-effort and may be absent (reported as `None`,
never assumed zero). Both limitations are explicit in `LIMITATIONS`.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.core.blotter_store import BlotterEntry
from app.live.ibkr_client import AccountSnapshot, ExecutionSnapshot, OrderStatusSnapshot

EPSILON = 1e-6
PRICE_EPSILON = 1e-4
COMMISSION_EPSILON = 0.005

LIMITATIONS = [
    "Read-only preview: no orders are placed, modified, or cancelled.",
    "Broker positions are compared with blotter filled quantities at the current broker "
    "snapshot; pre-existing or externally-held positions appear as informational differences.",
    "Open-order and execution state is scoped to what the current IB Gateway/TWS session can "
    "serve (IB.reqExecutions typically returns today/session executions, not historical Flex "
    "Query data); older blotter orders/executions may appear as missing or unmatched.",
    "Actual IBKR commissions arrive asynchronously as CommissionReport messages after fills "
    "and are read best-effort with a brief wait (no synchronous reqCommissionReport exists); "
    "executions without a report have commission=None rather than zero.",
    "Blotter cost/commission fields are submission-time estimates; commission variance is "
    "checked only when an actual broker commission is available.",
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
    estimated_commission: float = 0.0
    commission_source: str = ""


class BrokerExecutionOut(BaseModel):
    exec_id: str = ""
    time: str = ""
    symbol: str = ""
    side: str = ""
    shares: float = 0.0
    price: float = 0.0
    order_id: int | None = None
    exchange: str = ""
    commission: float | None = None
    commission_currency: str = ""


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


class CommissionSummaryOut(BaseModel):
    currency: str = ""
    estimated_commission_total: float = 0.0
    actual_commission_total: float = 0.0
    variance: float = 0.0  # actual - estimated across matched blotter trades
    blotter_trades_compared: int = 0
    executions_with_commission: int = 0
    executions_without_commission: int = 0


class ReconciliationReport(BaseModel):
    ok: bool = True
    read_only: bool = True
    as_of: str = ""
    account: BrokerAccountOut | None = None
    cash_summary: CashSummaryOut | None = None
    blotter_trades: list[BlotterTradeOut] = Field(default_factory=list)
    open_orders: list[OpenOrderOut] = Field(default_factory=list)
    broker_executions: list[BrokerExecutionOut] = Field(default_factory=list)
    commission_summary: CommissionSummaryOut | None = None
    positions: list[PositionComparisonOut] = Field(default_factory=list)
    checks: list[ReconciliationCheckOut] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=lambda: list(LIMITATIONS))
    error: str | None = None


def _fmt_qty(value: float) -> str:
    return f"{value:g}"


def _normalize_side(side: str) -> str:
    normalized = (side or "").strip().upper()
    if normalized in ("BUY", "BOT"):
        return "BUY"
    if normalized in ("SELL", "SLD"):
        return "SELL"
    return normalized


def _signed_filled(side: str, filled: float) -> float:
    normalized = _normalize_side(side)
    if normalized == "BUY":
        return filled
    if normalized == "SELL":
        return -filled
    return 0.0


def build_reconciliation_report(
    account: AccountSnapshot,
    blotter_entries: list[BlotterEntry] | None = None,
    open_orders: list[OrderStatusSnapshot] | None = None,
    open_orders_error: str | None = None,
    now: datetime | None = None,
    executions: list[ExecutionSnapshot] | None = None,
    executions_error: str | None = None,
) -> ReconciliationReport:
    """Build the read-only reconciliation report from already-fetched data (pure/testable).

    `executions=None` (with no error) means execution data was not supplied -- execution checks
    are skipped for backward compatibility with callers that only reconcile account/open orders.
    An explicit list (including `[]`) enables broker-execution reconciliation."""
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
                    estimated_commission=float(trade.estimated_commission),
                    commission_source=trade.commission_source,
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

    broker_executions_out = [
        BrokerExecutionOut(
            exec_id=e.exec_id,
            time=e.time,
            symbol=e.symbol,
            side=_normalize_side(e.side),
            shares=float(e.shares),
            price=float(e.price),
            order_id=e.order_id,
            exchange=e.exchange,
            commission=e.commission,
            commission_currency=e.commission_currency,
        )
        for e in (executions or [])
    ]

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
    if executions_error:
        checks.append(
            ReconciliationCheckOut(
                code="executions_unavailable",
                severity="warning",
                message=f"Could not read broker executions: {executions_error}",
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

    # --- Broker executions vs blotter filled trades + actual commissions ----------------
    commission_summary: CommissionSummaryOut | None = None
    executions_checked = executions is not None and not executions_error
    if executions_checked:
        broker_execs_by_order: dict[int, list[ExecutionSnapshot]] = {}
        for execution in executions or []:
            key = execution.order_id if execution.order_id is not None else 0
            broker_execs_by_order.setdefault(int(key), []).append(execution)

        matched_exec_ids: set[str] = set()
        executions_with_commission = sum(
            1 for e in (executions or []) if e.commission is not None
        )
        executions_without_commission = len(executions or []) - executions_with_commission
        compared_estimated_total = 0.0
        compared_actual_total = 0.0
        compared_trades = 0
        currencies: list[str] = []

        for trade in blotter_trades:
            if trade.order_id is None:
                continue
            matched = broker_execs_by_order.get(int(trade.order_id), [])
            if not matched:
                status_lower = (trade.order_status or "").strip().lower()
                expected_fill = (
                    (trade.filled is not None and abs(float(trade.filled)) > EPSILON)
                    or status_lower == "filled"
                )
                if expected_fill:
                    checks.append(
                        ReconciliationCheckOut(
                            code="missing_execution",
                            severity="warning",
                            symbol=trade.symbol,
                            order_id=trade.order_id,
                            message=(
                                f"Blotter order #{trade.order_id} ({trade.symbol}) records a fill"
                                f" (filled {_fmt_qty(float(trade.filled or 0.0))}) but no broker"
                                " execution is available from the current Gateway/TWS session."
                            ),
                        )
                    )
                continue

            for execution in matched:
                matched_exec_ids.add(execution.exec_id)

            mismatched_symbols = sorted(
                {e.symbol for e in matched if e.symbol and e.symbol != trade.symbol}
            )
            if mismatched_symbols:
                checks.append(
                    ReconciliationCheckOut(
                        code="execution_symbol_mismatch",
                        severity="warning",
                        symbol=trade.symbol,
                        order_id=trade.order_id,
                        message=(
                            f"Order #{trade.order_id}: blotter symbol {trade.symbol} but broker "
                            f"execution symbol(s) {', '.join(mismatched_symbols)}."
                        ),
                    )
                )

            trade_side = _normalize_side(trade.side)
            broker_sides = {_normalize_side(e.side) for e in matched if e.side}
            if trade_side and broker_sides and broker_sides != {trade_side}:
                checks.append(
                    ReconciliationCheckOut(
                        code="execution_side_mismatch",
                        severity="warning",
                        symbol=trade.symbol,
                        order_id=trade.order_id,
                        message=(
                            f"Order #{trade.order_id} ({trade.symbol}): blotter side {trade.side!r}"
                            f" vs broker execution side(s) {sorted(broker_sides)}."
                        ),
                    )
                )

            broker_shares = sum(abs(float(e.shares)) for e in matched)
            broker_notional = sum(abs(float(e.shares)) * float(e.price) for e in matched)
            broker_avg_price = broker_notional / broker_shares if broker_shares > EPSILON else 0.0

            if trade.filled is not None and abs(float(trade.filled) - broker_shares) > EPSILON:
                checks.append(
                    ReconciliationCheckOut(
                        code="execution_quantity_mismatch",
                        severity="warning",
                        symbol=trade.symbol,
                        order_id=trade.order_id,
                        message=(
                            f"Order #{trade.order_id} ({trade.symbol}): blotter filled "
                            f"{_fmt_qty(float(trade.filled))} vs broker executions "
                            f"{_fmt_qty(broker_shares)}."
                        ),
                    )
                )

            if broker_shares > EPSILON:
                if trade.avg_fill_price is None:
                    checks.append(
                        ReconciliationCheckOut(
                            code="execution_avg_price_mismatch",
                            severity="warning",
                            symbol=trade.symbol,
                            order_id=trade.order_id,
                            message=(
                                f"Order #{trade.order_id} ({trade.symbol}): blotter has no average"
                                f" fill price but broker executions average {broker_avg_price:g}."
                            ),
                        )
                    )
                elif abs(float(trade.avg_fill_price) - broker_avg_price) > PRICE_EPSILON:
                    checks.append(
                        ReconciliationCheckOut(
                            code="execution_avg_price_mismatch",
                            severity="warning",
                            symbol=trade.symbol,
                            order_id=trade.order_id,
                            message=(
                                f"Order #{trade.order_id} ({trade.symbol}): blotter avg fill price"
                                f" {float(trade.avg_fill_price):g} vs broker executions average"
                                f" {broker_avg_price:g}."
                            ),
                        )
                    )

            if matched and all(e.commission is not None for e in matched):
                actual_commission = sum(float(e.commission) for e in matched if e.commission is not None)
                estimated_commission = float(trade.estimated_commission)
                compared_estimated_total += estimated_commission
                compared_actual_total += actual_commission
                compared_trades += 1
                currencies.extend(e.commission_currency for e in matched if e.commission_currency)
                variance = actual_commission - estimated_commission
                if abs(variance) > COMMISSION_EPSILON:
                    threshold = max(0.05, 0.10 * abs(estimated_commission))
                    checks.append(
                        ReconciliationCheckOut(
                            code="commission_variance",
                            severity="warning" if abs(variance) > threshold else "info",
                            symbol=trade.symbol,
                            order_id=trade.order_id,
                            message=(
                                f"Order #{trade.order_id} ({trade.symbol}): blotter estimated "
                                f"commission {estimated_commission:g} vs broker actual "
                                f"{actual_commission:g} (variance {variance:+g})."
                            ),
                        )
                    )

        for execution in executions or []:
            if execution.exec_id in matched_exec_ids:
                continue
            checks.append(
                ReconciliationCheckOut(
                    code="execution_not_in_blotter",
                    severity="info",
                    symbol=execution.symbol,
                    order_id=execution.order_id or None,
                    message=(
                        f"Broker execution {execution.exec_id} ({execution.symbol} "
                        f"{_normalize_side(execution.side)} {_fmt_qty(float(execution.shares))} @ "
                        f"{float(execution.price):g}, order #{execution.order_id}) is not matched "
                        "to a local blotter order (placed via TWS/another client or pre-existing)."
                    ),
                )
            )

        if compared_trades > 0:
            commission_summary = CommissionSummaryOut(
                currency=currencies[0] if currencies else "",
                estimated_commission_total=compared_estimated_total,
                actual_commission_total=compared_actual_total,
                variance=compared_actual_total - compared_estimated_total,
                blotter_trades_compared=compared_trades,
                executions_with_commission=executions_with_commission,
                executions_without_commission=executions_without_commission,
            )

    return ReconciliationReport(
        ok=True,
        read_only=True,
        as_of=as_of,
        account=account_out,
        cash_summary=cash_summary,
        blotter_trades=blotter_trades,
        open_orders=open_orders_out,
        broker_executions=broker_executions_out,
        commission_summary=commission_summary,
        positions=position_comparisons,
        checks=checks,
        limitations=list(LIMITATIONS),
    )
