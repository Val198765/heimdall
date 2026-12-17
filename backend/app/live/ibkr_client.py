"""Thin wrapper around `ib_async.IB` for the one thing this terminal needs from a broker
connection: read the account's real current state (positions, cash) and place MOC orders. No
credentials live here -- IB Gateway/TWS already holds an authenticated session; this only
reaches it over its local API socket (host/port/clientId).

Deliberately not a general-purpose IBKR client -- no market data streaming, no historical data,
no combo/options support. Just what a daily MOC rebalance needs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from ib_async import IB, Contract, Order, Trade
from ib_async.objects import UNSET_DOUBLE

from app.core.config import settings
from app.live import client_id_pool
from app.live.contracts import (
    contract_from_norgate,
    is_fx_pair,
    norgate_symbol_from_ib_contract,
    parse_futures_symbol,
)

# Ports IBKR reserves for paper accounts (IB Gateway and TWS respectively), plus the
# containerized Gateway's socat-forwarded paper socket (4004 -- ghcr.io/gnzsnz/ib-gateway
# exposes the paper API on 4004 inside the docker network; see docker-compose.yml). Anything
# else -- notably 4001/7496, the live-account ports -- is refused by the paper-only guard in
# app/live/execution.py before an order is ever placed.
PAPER_PORTS = {4002, 7497, 4004}


def _pnl_value(x: float) -> float:
    """`PnL.dailyPnL`/`unrealizedPnL`/`realizedPnL` are `UNSET_DOUBLE` (or nan) until IB
    Gateway delivers the first push update for a `reqPnL` subscription -- treated as 0.0
    rather than propagating a sentinel/NaN into the API response."""
    if x is None or x == UNSET_DOUBLE or x != x:  # `x != x` is the NaN check
        return 0.0
    return float(x)


@dataclass
class PositionDetail:
    """Per-position detail from `IB.portfolio()` -- richer than the bare qty in
    `AccountSnapshot.positions`, which stays qty-only because that's all the rebalance diff
    (`live/rebalance.py`) needs and existing callers already depend on its type."""

    symbol: str
    quantity: float
    market_price: float
    market_value: float
    average_cost: float
    unrealized_pnl: float
    realized_pnl: float
    con_id: int = 0  # IBKR's contract id -- the key `reqPnLSingle` needs for a per-position P&L
    # subscription (see `IBKRClient.get_position_daily_pnl`); symbol alone isn't a stable/unique
    # key across exchanges the way conId is.


@dataclass
class AccountSnapshot:
    net_liquidation: float
    total_cash_value: float
    buying_power: float
    positions: dict[str, float]  # symbol -> quantity (whole shares, can be negative for a short)
    account_id: str = ""
    # IBKR's own real-time margin figures -- the actual enforcement mechanism for this account
    # (unlike engine/margin_ledger.py's Reg T simulation, which only prices/diagnoses a
    # *backtest*). `accountSummary()` already fetches these in its default tag set (see
    # `reqAccountSummaryAsync`'s hardcoded `tags` string in ib_async), so reading them here is
    # free -- no extra broker round trip.
    maint_margin_req: float = 0.0  # current Reg T/portfolio-margin maintenance requirement
    init_margin_req: float = 0.0  # current initial margin requirement
    available_funds: float = 0.0  # equity available above the initial margin requirement
    excess_liquidity: float = 0.0  # equity cushion above the maintenance requirement -- IBKR
    # force-liquidates the account when this hits 0, so this is the single number that answers
    # "how close is this account to a real margin call right now."
    cushion: float = 0.0  # excess_liquidity / net_liquidation, IBKR's own 0-1 health ratio
    position_details: list[PositionDetail] = field(default_factory=list)
    daily_pnl: float = 0.0  # today's P&L across the whole account (realized + unrealized change)
    unrealized_pnl: float = 0.0  # total open-position P&L, marked to the latest price
    realized_pnl: float = 0.0  # today's realized P&L (IBKR resets this at the start of each day)
    # IBKR's own accrued-cash figure -- interest and dividend accruals combined into one number
    # (accountSummary()'s "AccruedCash" tag doesn't separate them out, and the IBKR API has no
    # other live source for margin interest specifically; a true financing-cost breakdown is a
    # Flex Query / Activity Statement feature, not available here). Best-effort, not a financing
    # cost model -- free from this same accountSummary() call, no extra broker round trip.
    accrued_cash: float = 0.0
    # Multi-currency cash breakdown (e.g. CAD + USD in a Canadian IBKR account) and the
    # account's base currency used for NetLiquidation/TotalCashValue summary tags.
    base_currency: str = "USD"
    cash_by_currency: dict[str, float] = field(default_factory=dict)


@dataclass
class OrderStatusSnapshot:
    order_id: int
    symbol: str
    action: str  # "BUY" | "SELL"
    order_type: str
    quantity: float
    filled: float
    remaining: float
    status: str
    avg_fill_price: float


@dataclass
class ExecutionSnapshot:
    """One broker execution (fill) as reported by IBKR, read-only.

    `commission` is `None` when no `CommissionReport` has been received for this execution.
    IBKR sends commission reports asynchronously *after* `execDetails` (there is no synchronous
    request for them), so this is best-effort: when available we attach the actual commission,
    otherwise callers must treat it as unknown rather than zero. `order_id` is `0` for manual/TWS
    orders where IBKR leaves it unset (ib_async normalizes that to 0)."""

    exec_id: str
    time: str
    symbol: str
    side: str  # normalized "BUY" | "SELL"
    shares: float
    price: float
    order_id: int
    exchange: str = ""
    commission: float | None = None
    commission_currency: str = ""


def _normalize_execution_side(side: object) -> str:
    normalized = str(side or "").strip().upper()
    if normalized in ("BUY", "BOT"):
        return "BUY"
    if normalized in ("SELL", "SLD"):
        return "SELL"
    return normalized


def _execution_time_iso(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value or "")


def _fill_commission(fill: object, exec_id: str) -> tuple[float | None, str]:
    """Extract an actual commission report from an ib_async `Fill`, only if one was populated.

    `Fill.commissionReport` is always a `CommissionReport` object (constructed with blank
    defaults until IBKR pushes the real report), so a default 0.0 commission is *not* proof of a
    zero commission. Require the report to identify this execution or carry a currency."""
    report = getattr(fill, "commissionReport", None)
    if report is None:
        return None, ""
    report_exec_id = str(getattr(report, "execId", "") or "")
    currency = str(getattr(report, "currency", "") or "")
    if report_exec_id != exec_id and not currency:
        return None, ""
    try:
        commission = float(getattr(report, "commission", 0.0))
    except (TypeError, ValueError):
        return None, currency
    return commission, currency


def execution_snapshots_from_fills(fills: list) -> list[ExecutionSnapshot]:
    """Convert ib_async `Fill` objects into `ExecutionSnapshot`s (pure/testable)."""
    snapshots: list[ExecutionSnapshot] = []
    for fill in fills:
        execution = getattr(fill, "execution", None)
        contract = getattr(fill, "contract", None)
        if execution is None:
            continue
        exec_id = str(getattr(execution, "execId", "") or "")
        commission, currency = _fill_commission(fill, exec_id)
        try:
            order_id = int(getattr(execution, "orderId", 0) or 0)
        except (TypeError, ValueError):
            order_id = 0
        snapshots.append(
            ExecutionSnapshot(
                exec_id=exec_id,
                time=_execution_time_iso(getattr(execution, "time", "")),
                symbol=norgate_symbol_from_ib_contract(contract) if contract is not None else "",
                side=_normalize_execution_side(getattr(execution, "side", "")),
                shares=float(getattr(execution, "shares", 0.0) or 0.0),
                price=float(getattr(execution, "price", 0.0) or 0.0),
                order_id=order_id,
                exchange=str(getattr(execution, "exchange", "") or ""),
                commission=commission,
                commission_currency=currency,
            )
        )
    return snapshots


def summarize_account_rows(rows: list) -> tuple[str, dict[str, float], dict[str, float]]:
    """Extract (base_currency, base_currency_summary_values, cash_by_currency) from IBKR
    `accountSummary()` rows.  IBKR reports per-currency cash balances alongside the base
    currency's NetLiquidation/BuyingPower/margin tags; the old code filtered everything to
    USD only, dropping CAD cash/positions value context in multi-currency accounts."""
    base_currency = next(
        (str(av.currency) for av in rows if getattr(av, "tag", None) == "NetLiquidation"
         and getattr(av, "currency", "")),
        "USD",
    )
    values: dict[str, float] = {}
    cash_by_currency: dict[str, float] = {}
    for av in rows:
        tag = getattr(av, "tag", None)
        ccy = getattr(av, "currency", "") or ""
        try:
            value = float(av.value)
        except (TypeError, ValueError):
            continue
        if tag in ("TotalCashValue", "CashBalance") and ccy:
            # TotalCashValue is the balance incl. accruals; prefer it over CashBalance.
            if ccy not in cash_by_currency or tag == "TotalCashValue":
                cash_by_currency[ccy] = value
        if ccy in ("", base_currency):
            values[tag] = value
    return base_currency, values, cash_by_currency


class IBKRClient:
    """One connection per call site -- `with IBKRClient() as client:` connects on enter and
    disconnects on exit. IB Gateway sessions are cheap to open/close and this keeps the API
    layer's request/response endpoints stateless, matching the rest of the codebase (no
    long-lived connection pool to manage)."""

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        client_id: int | None = None,
    ) -> None:
        self.host = host or settings.ibkr_host
        self.port = port if port is not None else settings.ibkr_port
        # IB Gateway allows only one connection per clientId at a time -- since every API
        # request here (account read, preview, submit) opens and closes its own short-lived
        # connection, and the UI polls account/orders on a timer while a preview/submit may be
        # in flight at the same moment, a fixed clientId collides with itself ("clientId already
        # in use") under any real concurrency. Checking one out of a small reusable pool (see
        # `client_id_pool.py`) sidesteps that collision without needing to serialize requests
        # through a shared connection, while keeping IB Gateway's connected-clients list bounded
        # instead of growing by one for every request the session ever makes. An explicitly
        # passed `client_id` bypasses the pool entirely (e.g. a caller that wants a fixed id).
        self._pooled = client_id is None
        self.client_id = client_id if client_id is not None else client_id_pool.acquire()
        self.ib = IB()

    def __enter__(self) -> "IBKRClient":
        try:
            self.ib.connect(self.host, self.port, clientId=self.client_id)
        except Exception:
            if self._pooled:
                client_id_pool.release(self.client_id)
            raise
        return self

    def __exit__(self, *exc_info: object) -> None:
        try:
            self.ib.disconnect()
        finally:
            if self._pooled:
                client_id_pool.release(self.client_id)

    def get_account_snapshot(self) -> AccountSnapshot:
        base_currency, values, cash_by_currency = summarize_account_rows(self.ib.accountSummary())
        positions: dict[str, float] = {}
        for pos in self.ib.positions():
            if pos.position == 0:
                continue
            key = norgate_symbol_from_ib_contract(pos.contract)
            positions[key] = positions.get(key, 0.0) + float(pos.position)
        position_details = [
            PositionDetail(
                symbol=norgate_symbol_from_ib_contract(item.contract),
                quantity=item.position,
                market_price=item.marketPrice,
                market_value=item.marketValue,
                average_cost=item.averageCost,
                unrealized_pnl=item.unrealizedPNL,
                realized_pnl=item.realizedPNL,
                con_id=item.contract.conId,
            )
            for item in self.ib.portfolio()
            if item.position != 0
        ]
        accounts = self.ib.managedAccounts()
        account_id = accounts[0] if accounts else ""
        daily_pnl = unrealized_pnl = realized_pnl = 0.0
        if account_id:
            # Account-level P&L is a push subscription, not a request/response call -- request
            # it, give IB Gateway a moment to deliver the first update, then read and tear it
            # down. `dailyPnL`/`unrealizedPnL`/`realizedPnL` stay UNSET_DOUBLE (nan) until that
            # first update arrives, which `_pnl_value` below treats as 0 rather than nan.
            pnl = self.ib.reqPnL(account_id)
            self.ib.sleep(1)
            daily_pnl = _pnl_value(pnl.dailyPnL)
            unrealized_pnl = _pnl_value(pnl.unrealizedPnL)
            realized_pnl = _pnl_value(pnl.realizedPnL)
            self.ib.cancelPnL(account_id)
        return AccountSnapshot(
            net_liquidation=float(values.get("NetLiquidation", 0.0)),
            total_cash_value=float(values.get("TotalCashValue", 0.0)),
            buying_power=float(values.get("BuyingPower", 0.0)),
            positions=positions,
            position_details=position_details,
            account_id=account_id,
            maint_margin_req=float(values.get("MaintMarginReq", 0.0)),
            init_margin_req=float(values.get("InitMarginReq", 0.0)),
            available_funds=float(values.get("AvailableFunds", 0.0)),
            excess_liquidity=float(values.get("ExcessLiquidity", 0.0)),
            cushion=float(values.get("Cushion", 0.0)),
            daily_pnl=daily_pnl,
            unrealized_pnl=unrealized_pnl,
            realized_pnl=realized_pnl,
            accrued_cash=float(values.get("AccruedCash", 0.0)),
            base_currency=base_currency,
            cash_by_currency=cash_by_currency,
        )

    def get_position_daily_pnl(self, account_id: str, con_ids: list[int]) -> dict[int, float]:
        """Today's real per-position P&L, keyed by conId -- IBKR's own `reqPnLSingle`
        subscription per position (there's no bulk "all positions" variant the way `reqPnL` is
        account-wide). Like `reqPnL`, this is a live "since this morning" figure with no history
        of its own -- it answers "what's driving P&L today", not any earlier day (see
        `live/pnl_drivers.py` for how "yesterday" is approximated instead)."""
        if not con_ids:
            return {}
        subs = {con_id: self.ib.reqPnLSingle(account_id, "", con_id) for con_id in con_ids}
        self.ib.sleep(1)
        result = {con_id: _pnl_value(sub.dailyPnL) for con_id, sub in subs.items()}
        for con_id in con_ids:
            self.ib.cancelPnLSingle(account_id, "", con_id)
        return result

    def get_open_orders(self) -> list[OrderStatusSnapshot]:
        """All open orders on the account, not just ones this client placed -- includes anything
        working from TWS/another API client too, so "outstanding orders" in the UI reflects the
        whole account's live book, not just this app's view of it."""
        self.ib.reqAllOpenOrders()
        self.ib.sleep(1)
        return [
            OrderStatusSnapshot(
                order_id=t.order.orderId,
                symbol=norgate_symbol_from_ib_contract(t.contract),
                action=t.order.action,
                order_type=t.order.orderType,
                quantity=t.order.totalQuantity,
                filled=t.orderStatus.filled,
                remaining=t.orderStatus.remaining,
                status=t.orderStatus.status,
                avg_fill_price=t.orderStatus.avgFillPrice,
            )
            for t in self.ib.openTrades()
        ]

    def get_executions(self) -> list[ExecutionSnapshot]:
        """Read-only execution history available from the current IB Gateway/TWS session.

        `IB.reqExecutions()` is blocking and returns the fills IBKR serves for the request
        (typically the current trading day/session; historical executions are a Flex Query /
        Activity Statement feature, not a TWS API request). We then wait briefly with
        `IB.sleep` so asynchronous `commissionReport` messages pushed by IBKR after `execDetails`
        can attach to the fills. There is no synchronous `reqCommissionReport` in ib_async; we
        merge `IB.fills()` (the session fill objects that receive the in-place commission report
        updates) over the `reqExecutions()` return list so commission data already received for
        a fill is not lost to a fresh blank `Fill`. Any execution still lacking a populated
        commission report is returned with `commission=None` -- unknown, not zero."""
        returned_fills = self.ib.reqExecutions()
        self.ib.sleep(1)
        fills_by_exec_id: dict[str, object] = {}
        for fill in returned_fills or []:
            execution = getattr(fill, "execution", None)
            exec_id = str(getattr(execution, "execId", "") or "")
            if exec_id:
                fills_by_exec_id[exec_id] = fill
        for fill in self.ib.fills():
            execution = getattr(fill, "execution", None)
            exec_id = str(getattr(execution, "execId", "") or "")
            if not exec_id:
                continue
            existing = fills_by_exec_id.get(exec_id)
            # Prefer the session Fill (its commissionReport is mutated in place by ib_async's
            # async handler), unless that copy lacks a report while the reqExecutions copy has one.
            if existing is None or _fill_commission(fill, exec_id)[0] is not None:
                fills_by_exec_id[exec_id] = fill
        return execution_snapshots_from_fills(list(fills_by_exec_id.values()))

    def _load_norgate_instrument(self, symbol: str):
        # Lazy import so tests / non-futures paths never need Norgate metadata.
        from app.data.norgate_live_source import NorgateLiveSource

        return NorgateLiveSource(max_workers=1).fetch_instrument(symbol)

    @staticmethod
    def _order_type_for_symbol(symbol: str) -> str:
        """Equities use Market-on-Close (auction); futures/FX do not support MOC at IBKR, so
        use plain market orders for them."""
        if parse_futures_symbol(symbol) is not None or is_fx_pair(symbol):
            return "MKT"
        return "MOC"

    def qualify(self, symbol: str) -> Contract:
        """Resolve a Norgate symbol to a qualified IBKR contract across asset classes.

        Canadian `.ca` equities, dated futures (`ES-2026H`) and FX pairs map via
        `app.live.contracts.contract_from_norgate`; plain tickers remain US SMART stocks.
        Raises ValueError if IBKR cannot qualify the contract (conId == 0 / empty result)
        instead of returning an unresolved contract that crashes later during order placement.
        """
        contract = contract_from_norgate(
            symbol, instrument_loader=self._load_norgate_instrument
        )
        qualified_list = self.ib.qualifyContracts(contract)
        if not qualified_list or qualified_list[0] is None or not getattr(qualified_list[0], "conId", 0):
            raise ValueError(f"IBKR could not qualify contract for Norgate symbol {symbol!r}")
        return qualified_list[0]

    def place_moc_order(self, symbol: str, action: str, quantity: float) -> Trade:
        """`action` is "BUY" or "SELL"; `quantity` is a positive share/contract count. Equities
        use Market-on-Close (fills at the closing auction); futures/FX use market orders."""
        contract = self.qualify(symbol)
        order = Order(
            action=action, totalQuantity=abs(quantity),
            orderType=self._order_type_for_symbol(symbol), tif="DAY",
        )
        return self.ib.placeOrder(contract, order)

    def whatif_commission(self, symbol: str, action: str, quantity: float) -> float | None:
        """The account's real, IBKR-computed commission for this exact order -- via a "what-if"
        request, which returns commission/margin impact without ever placing anything (`IB
        .whatIfOrder`, blocking, doesn't modify or transmit the order). Reflects this account's
        actual commission schedule/tier, so it's a better number than a hardcoded formula when
        it's available.

        IBKR doesn't always return a single `commission` figure -- for some order sizes it only
        commits to a `[minCommission, maxCommission]` range (rate depends on execution venue,
        decided at the close). When that happens this returns the midpoint of that range rather
        than `None`, since a range midpoint is still a materially better estimate than a generic
        per-share formula with no account-specific information at all. Returns `None` only if
        IBKR provided neither a point estimate nor a range (e.g. the what-if request itself
        failed some other way)."""
        contract = self.qualify(symbol)
        order = Order(
            action=action, totalQuantity=abs(quantity),
            orderType=self._order_type_for_symbol(symbol), tif="DAY",
        )
        state = self.ib.whatIfOrder(contract, order)
        if state.commission != UNSET_DOUBLE:
            return state.commission
        if state.minCommission != UNSET_DOUBLE and state.maxCommission != UNSET_DOUBLE:
            return (state.minCommission + state.maxCommission) / 2
        return None

    def whatif_margin_impact(self, symbol: str, action: str, quantity: float) -> tuple[float, float]:
        """Projects what this exact MOC order would do to the account's margin picture, via a
        what-if request (no order placed): returns `(maint_margin_change, equity_with_loan_change)`.

        These are IBKR's own deltas for a fill of `quantity` at the current market -- the
        caller (`live/execution.py`'s pre-trade margin gate) sums them across a rebalance's
        order list to project post-trade `ExcessLiquidity` without re-deriving IBKR's margin
        math independently. `UNSET_DOUBLE` (IBKR's "no value") is treated as 0 -- a genuinely
        zero-impact order is the safest read for a gate that only refuses on a *negative*
        projection."""
        contract = self.qualify(symbol)
        order = Order(
            action=action, totalQuantity=abs(quantity),
            orderType=self._order_type_for_symbol(symbol), tif="DAY",
        )
        state = self.ib.whatIfOrder(contract, order)
        maint_change = state.maintMarginChange if state.maintMarginChange != UNSET_DOUBLE else 0.0
        equity_change = state.equityWithLoanChange if state.equityWithLoanChange != UNSET_DOUBLE else 0.0
        return float(maint_change), float(equity_change)

    def cancel_all_orders(self) -> None:
        """Cancels every open order on the account (not just ones this client placed) --
        `reqGlobalCancel` is IBKR's own account-wide cancel, so this doesn't need each order's
        `Order` object the way `IB.cancelOrder` does. Only useful before the exchange's MOC
        cancel cutoff -- after that, IBKR itself will reject the cancel request."""
        self.ib.reqGlobalCancel()
