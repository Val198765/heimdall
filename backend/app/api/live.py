"""Live (paper) rebalancing against a real IBKR account. Every endpoint here is an explicit,
human-triggered call -- preview computes and returns a trade list without touching the broker;
rebalance actually places MOC orders. Nothing in this module runs on a schedule.

Target weights are always computed fresh from the saved portfolio's strategy code (see
`live/target_weights.py`) and diffed against whatever IBKR reports the account holds *right
now* (see `live/rebalance.py`) -- there is no local positions cache to go stale."""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel

from app.core.blotter_store import BlotterEntry, BlotterTrade, load_blotter, record_entry
from app.core.nav_history_store import load_nav_history, record_snapshot
from app.core.portfolio_store import list_portfolios
from app.core.risk_free_rates import effective_risk_free_rate
from app.core.safe_errors import safe_error_message
from app.core.settings_store import load_settings
from app.data.default_feed import default_feed
from app.engine.runner import StrategyRunError
from app.live.costs import estimate_trade_cost
from app.live.ex_ante_risk import ExAnteRiskMetrics, compute_ex_ante_risk
from app.live.ex_post_performance import ExPostPerformanceResult, compute_ex_post_performance
from app.live.execution import IBKRExecutionAdapter, PaperGuardError
from app.live.pnl_drivers import PnlDriver, PnlDriversResult, compute_yesterday_drivers
from app.live.rebalance import RebalanceStats, TradeInstruction
from app.live.reconciliation import ReconciliationReport, build_reconciliation_report
from app.live.contracts import parse_futures_symbol
from app.live.target_weights import compute_live_target_portfolio, latest_close_prices

router = APIRouter(prefix="/live", tags=["live"])


class PositionOut(BaseModel):
    symbol: str
    quantity: float
    market_price: float = 0.0
    market_value: float = 0.0
    average_cost: float = 0.0
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0


class AccountResponse(BaseModel):
    ok: bool
    connected: bool = False
    account_id: str = ""
    net_liquidation: float = 0.0
    total_cash_value: float = 0.0
    buying_power: float = 0.0
    # IBKR's own real-time margin figures -- see AccountSnapshot's docstring in
    # live/ibkr_client.py. This is the account's actual broker-enforced margin state, not a
    # simulation -- `excess_liquidity` is the number that answers "how close to a real margin
    # call is this account right now" (IBKR force-liquidates when it hits 0).
    maint_margin_req: float = 0.0
    init_margin_req: float = 0.0
    available_funds: float = 0.0
    excess_liquidity: float = 0.0
    cushion: float = 0.0
    # IBKR's own real-time P&L figures (see AccountSnapshot.daily_pnl's docstring) --
    # daily_pnl is today's move (realized + unrealized), realized_pnl resets each trading day.
    daily_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0
    # Best-effort, combined interest+dividend accrual -- see AccountSnapshot.accrued_cash's
    # docstring for why this isn't a clean "financing cost" figure.
    accrued_cash: float = 0.0
    base_currency: str = "USD"
    cash_by_currency: dict[str, float] = {}
    positions: list[PositionOut] = []
    error: str | None = None


class OrderOut(BaseModel):
    order_id: int
    symbol: str
    action: str
    order_type: str
    quantity: float
    filled: float
    remaining: float
    status: str
    avg_fill_price: float
    price: float = 0.0  # latest EOD close, used to estimate value/cost for an unfilled order
    market_value: float = 0.0
    estimated_cost: float = 0.0


class OrdersResponse(BaseModel):
    ok: bool
    orders: list[OrderOut] = []
    error: str | None = None


class RebalanceResponse(BaseModel):
    ok: bool
    submitted: bool = False
    net_liquidation: float = 0.0
    target_weights: dict[str, float] = {}
    trades: list[TradeInstruction] = []
    stats: RebalanceStats | None = None
    estimated_cost: float = 0.0
    estimated_cost_bps: float = 0.0
    rebalance_frequency: str = ""
    min_cash_pct: float = 0.02
    max_gross_leverage: float = 1.0
    signal_date: str = ""
    error: str | None = None


def _with_cost_estimate(
    response_kwargs: dict,
    account_net_liquidation: float,
    stats: RebalanceStats,
    trades: list[TradeInstruction],
) -> RebalanceResponse:
    """Sums each trade's own real-order cost estimate (IBKR's fixed commission schedule + 3bps
    slippage per leg, see `live/costs.py`) rather than a flat backtest-style bps-of-turnover
    figure -- this is pricing an actual order about to be sent to a broker, not a fund's
    annualized cost drag. `estimated_cost_bps` is the resulting blended effective rate, purely
    for display (turnover-weighted average of what's usually a mix of large orders near the
    3bps slippage floor and small orders dominated by the $1 commission minimum)."""
    estimated_cost = sum(t.estimated_cost for t in trades)
    estimated_cost_bps = (
        estimated_cost / stats.turnover_dollars * 10_000 if stats.turnover_dollars else 0.0
    )
    return RebalanceResponse(
        **response_kwargs,
        net_liquidation=account_net_liquidation,
        stats=stats,
        estimated_cost=estimated_cost,
        estimated_cost_bps=estimated_cost_bps,
    )


@router.get("/account", response_model=AccountResponse)
def get_account() -> AccountResponse:
    try:
        account = IBKRExecutionAdapter().get_account()
    except Exception as exc:  # noqa: BLE001 - surface connection/broker errors to the caller
        return AccountResponse(ok=False, error=safe_error_message(exc, "live"))

    # Every successful account read doubles as today's NAV snapshot for ex-post performance
    # tracking (see core/nav_history_store.py) -- an append-only row per poll keyed by UTC
    # timestamp, so intraday history (e.g. a same-day rebalance's NAV move) is preserved instead
    # of being overwritten by the latest poll; ex-post dedupes to one value per day. This adds
    # no extra broker calls of its own (it rides along on an account read the UI already makes).
    record_snapshot(account.net_liquidation, account.total_cash_value)

    return AccountResponse(
        ok=True,
        connected=True,
        account_id=account.account_id,
        net_liquidation=account.net_liquidation,
        total_cash_value=account.total_cash_value,
        buying_power=account.buying_power,
        maint_margin_req=account.maint_margin_req,
        init_margin_req=account.init_margin_req,
        available_funds=account.available_funds,
        excess_liquidity=account.excess_liquidity,
        cushion=account.cushion,
        daily_pnl=account.daily_pnl,
        unrealized_pnl=account.unrealized_pnl,
        realized_pnl=account.realized_pnl,
        accrued_cash=account.accrued_cash,
        base_currency=account.base_currency,
        cash_by_currency=account.cash_by_currency,
        positions=[
            PositionOut(
                symbol=p.symbol,
                quantity=p.quantity,
                market_price=p.market_price,
                market_value=p.market_value,
                average_cost=p.average_cost,
                unrealized_pnl=p.unrealized_pnl,
                realized_pnl=p.realized_pnl,
            )
            for p in account.position_details
        ],
    )


@router.get("/pnl-drivers", response_model=PnlDriversResult)
def get_pnl_drivers() -> PnlDriversResult:
    """Per-position breakdown of what drove the account's P&L today (IBKR's own real
    `reqPnLSingle` figures) and yesterday (an estimate -- see `live/pnl_drivers.py`'s
    docstring for exactly what it can and can't tell you)."""
    try:
        account, daily_pnl_by_conid = IBKRExecutionAdapter().get_pnl_drivers_today()
    except Exception as exc:  # noqa: BLE001 - surface connection/broker errors to the caller
        return PnlDriversResult(ok=False, error=safe_error_message(exc, "live"))

    today_rows = sorted(
        (
            PnlDriver(symbol=p.symbol, pnl=daily_pnl_by_conid.get(p.con_id, 0.0))
            for p in account.position_details
        ),
        key=lambda r: r.pnl,
        reverse=True,
    )
    result = compute_yesterday_drivers(
        account.position_details, default_feed, load_blotter(), date.today()
    )
    result.today = today_rows
    return result


class CancelAllResponse(BaseModel):
    ok: bool
    error: str | None = None


@router.post("/orders/cancel-all", response_model=CancelAllResponse)
def cancel_all_orders() -> CancelAllResponse:
    """Cancels every open order on the account. Only meaningful before the exchange's MOC
    cancel cutoff (~15:45-15:50 ET on NYSE) -- IBKR itself will reject cancels submitted after
    that, so this endpoint doesn't try to second-guess the exact cutoff time; the frontend gates
    the button client-side and a rejected cancel just surfaces as an error here."""
    try:
        IBKRExecutionAdapter().cancel_all_orders()
    except Exception as exc:  # noqa: BLE001 - surface connection/broker errors to the caller
        return CancelAllResponse(ok=False, error=safe_error_message(exc, "live"))
    return CancelAllResponse(ok=True)


@router.get("/orders", response_model=OrdersResponse)
def get_open_orders() -> OrdersResponse:
    """Outstanding orders on the account right now -- includes anything working from TWS or
    another API client too, not just orders this app placed."""
    try:
        orders = IBKRExecutionAdapter().list_open_orders()
    except Exception as exc:  # noqa: BLE001 - surface connection/broker errors to the caller
        return OrdersResponse(ok=False, error=safe_error_message(exc, "live"))

    as_of = date.today()
    prices = latest_close_prices(default_feed, {o.symbol for o in orders}, as_of)

    return OrdersResponse(
        ok=True,
        orders=[
            OrderOut(
                order_id=o.order_id, symbol=o.symbol, action=o.action, order_type=o.order_type,
                quantity=o.quantity, filled=o.filled, remaining=o.remaining, status=o.status,
                avg_fill_price=o.avg_fill_price,
                price=prices.get(o.symbol, 0.0),
                market_value=o.quantity * prices.get(o.symbol, 0.0),
                estimated_cost=estimate_trade_cost(o.quantity, prices.get(o.symbol, 0.0)),
            )
            for o in orders
        ],
    )


@router.get("/reconciliation", response_model=ReconciliationReport)
def get_reconciliation() -> ReconciliationReport:
    """Read-only preview comparing the actual IBKR paper account against the local blotter.

    Fetches `get_account()`, `list_open_orders()`, and `get_executions()` (all read-only broker
    calls) plus the local blotter log; never places, modifies, or cancels orders. Position
    differences are marked informational because prior/external holdings are expected;
    order/execution/fill/commission gaps surface as warning/info checks. If execution fetching
    fails the endpoint still returns the existing report with an `executions_unavailable`
    warning check (never a 500). See `live/reconciliation.py` for provider limitations."""
    adapter = IBKRExecutionAdapter()
    try:
        account = adapter.get_account()
    except Exception as exc:  # noqa: BLE001 - surface connection/broker errors to the caller
        return ReconciliationReport(
            ok=False,
            as_of=datetime.now(UTC).isoformat(),
            error=safe_error_message(exc, "live"),
        )

    open_orders = []
    open_orders_error: str | None = None
    try:
        open_orders = adapter.list_open_orders()
    except Exception as exc:  # noqa: BLE001 - degrade gracefully with a warning check
        open_orders_error = safe_error_message(exc, "live")

    executions = None
    executions_error: str | None = None
    fetch_executions = getattr(adapter, "get_executions", None)
    if callable(fetch_executions):
        try:
            executions = fetch_executions()
        except Exception as exc:  # noqa: BLE001 - degrade gracefully with a warning check
            executions_error = safe_error_message(exc, "live")

    try:
        entries = load_blotter()
    except Exception as exc:  # noqa: BLE001 - surface corrupt blotter errors to the caller
        return ReconciliationReport(
            ok=False,
            as_of=datetime.now(UTC).isoformat(),
            error=safe_error_message(exc, "live"),
        )

    return build_reconciliation_report(
        account=account,
        blotter_entries=entries,
        open_orders=open_orders,
        open_orders_error=open_orders_error,
        executions=executions,
        executions_error=executions_error,
    )


@dataclass
class _PreparedRebalance:
    target_weights: dict[str, float]
    prices: dict[str, float]
    min_cash_pct: float
    max_gross_leverage: float
    rebalance_frequency: str
    contract_multipliers: dict[str, float]
    asset_classes: dict[str, str]
    signal_date: str = ""


def _live_project_block_error(portfolio_id: str) -> str | None:
    """Block live preview/rebalance for portfolios linked to a project that is not deployed.

    Live deployment is under construction and frozen (or building) projects are not eligible
    for live/IBKR actions: only an explicitly deployed project may reach the paper account.
    """
    from app.core import project_store

    try:
        projects = project_store.list_projects()
    except Exception:  # noqa: BLE001 - defensive; don't break live for unreadable project store
        return None
    for project in projects:
        if portfolio_id in (project.portfolio_ids or []) and project.status != "deployed":
            return (
                "Live deployment is under construction and this portfolio is linked to project "
                f"{project.name!r} ({project.status}); only deployed projects can use Live Paper. "
                "No orders were submitted."
            )
    return None


def _prepare_rebalance(
    portfolio_id: str, min_cash_pct: float | None, max_gross_leverage: float | None
) -> _PreparedRebalance | RebalanceResponse:
    """Shared setup for preview/rebalance: resolve the portfolio, compute target weights via
    the unified ledger/accounting signal path, price every touched symbol and resolve futures
    contract multipliers. Returns `_PreparedRebalance` on success or an error response."""
    portfolio = next((p for p in list_portfolios() if p.id == portfolio_id), None)
    if portfolio is None:
        return RebalanceResponse(ok=False, error=f"No saved portfolio with id {portfolio_id!r}.")
    blocked = _live_project_block_error(portfolio_id)
    if blocked:
        return RebalanceResponse(ok=False, error=blocked)

    settings = load_settings()
    as_of = date.today()

    try:
        target = compute_live_target_portfolio(
            portfolio, default_feed, as_of=as_of, settings=settings,
        )
    except StrategyRunError as exc:
        return RebalanceResponse(ok=False, error=safe_error_message(exc, "live"))
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return RebalanceResponse(ok=False, error=safe_error_message(exc, "live"))

    try:
        account = IBKRExecutionAdapter().get_account()
    except Exception as exc:  # noqa: BLE001 - surface connection/broker errors to the caller
        return RebalanceResponse(ok=False, error=safe_error_message(exc, "live"))

    touched = set(target.target_weights) | set(account.positions)
    prices = dict(target.prices)
    missing = touched - set(prices)
    if missing:
        prices.update(latest_close_prices(default_feed, missing, as_of))
    # If the data vendor doesn't cover a currently-held name (e.g. trial entitlement only has
    # Canadian equities while the paper account holds US stocks), fall back to IBKR's own
    # position mark for sizing the liquidation/rebalance delta instead of failing the preview.
    for detail in account.position_details:
        if detail.symbol in touched - set(prices) and detail.market_price > 0:
            prices[detail.symbol] = float(detail.market_price)
    still_missing = touched - set(prices)
    if still_missing:
        return RebalanceResponse(
            ok=False, error=f"No recent price data for: {', '.join(sorted(still_missing))}."
        )

    multipliers = dict(target.contract_multipliers)
    asset_classes = {
        symbol: inst.asset_class.value
        for symbol, inst in target.instruments.items()
    }
    for symbol in touched:
        if symbol in asset_classes:
            continue
        if parse_futures_symbol(symbol) is not None:
            asset_classes[symbol] = "future"
            multipliers.setdefault(symbol, 1.0)
        else:
            asset_classes[symbol] = "equity"
            multipliers.setdefault(symbol, 1.0)

    return _PreparedRebalance(
        target_weights=target.target_weights,
        prices=prices,
        min_cash_pct=(
            target.min_cash_pct if min_cash_pct is None else float(min_cash_pct)
        ),
        max_gross_leverage=(
            target.max_gross_leverage if max_gross_leverage is None else float(max_gross_leverage)
        ),
        rebalance_frequency=target.rebalance_frequency,
        contract_multipliers=multipliers,
        asset_classes=asset_classes,
        signal_date=target.signal_date,
    )


class RiskResponse(BaseModel):
    ok: bool
    target_weights: dict[str, float] = {}
    metrics: list[ExAnteRiskMetrics] = []
    error: str | None = None


@router.get("/portfolios/{portfolio_id}/risk", response_model=RiskResponse)
def get_ex_ante_risk(portfolio_id: str) -> RiskResponse:
    """Forward-looking risk for the portfolio's current target weights, computed entirely from
    Norgate historical data -- no IBKR connection involved, so this is safe to call as often as
    wanted without adding to the account's request load (unlike `/account`, `/orders`, and the
    rebalance endpoints, which all talk to the broker)."""
    portfolio = next((p for p in list_portfolios() if p.id == portfolio_id), None)
    if portfolio is None:
        return RiskResponse(ok=False, error=f"No saved portfolio with id {portfolio_id!r}.")
    blocked = _live_project_block_error(portfolio_id)
    if blocked:
        return RiskResponse(ok=False, error=blocked)

    settings = load_settings()
    as_of = date.today()

    try:
        target = compute_live_target_portfolio(
            portfolio, default_feed, as_of=as_of, settings=settings,
        )
        target_weights = target.target_weights
    except StrategyRunError as exc:
        return RiskResponse(ok=False, error=safe_error_message(exc, "live"))
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return RiskResponse(ok=False, error=safe_error_message(exc, "live"))

    metrics = compute_ex_ante_risk(target_weights, portfolio.benchmark_symbol, default_feed, as_of)
    return RiskResponse(ok=True, target_weights=target_weights, metrics=metrics)


@router.get("/ex-post-performance", response_model=ExPostPerformanceResult)
def get_ex_post_performance(
    benchmark_symbol: str = "SPY",
    start_date: date | None = Query(
        None,
        description=(
            "Only include NAV history on/after this date (YYYY-MM-DD) -- narrows the tracking "
            "window without discarding earlier history from the log. Omit for the full history "
            "(earliest recorded snapshot, the current default)."
        ),
    ),
) -> ExPostPerformanceResult:
    """Realized account performance since NAV history started being recorded (see
    core/nav_history_store.py) -- what actually happened, not a simulation. Reads only the
    locally logged NAV series plus Norgate benchmark prices; no broker call here either."""
    history = load_nav_history()
    if start_date is not None:
        history = [h for h in history if date.fromisoformat(h.date) >= start_date]
    settings = load_settings()
    risk_free = effective_risk_free_rate(settings.risk_free_rate)
    return compute_ex_post_performance(
        history, benchmark_symbol, default_feed,
        risk_free=risk_free if isinstance(risk_free, float) else 0.0,
    )


@router.get("/portfolios/{portfolio_id}/preview", response_model=RebalanceResponse)
def preview_rebalance(
    portfolio_id: str,
    min_cash_pct: float | None = Query(None, ge=0.0, lt=1.0),
    max_gross_leverage: float | None = Query(None, gt=0.0, le=20.0),
) -> RebalanceResponse:
    prepared = _prepare_rebalance(portfolio_id, min_cash_pct, max_gross_leverage)
    if isinstance(prepared, RebalanceResponse):
        return prepared

    try:
        account, trades, stats = IBKRExecutionAdapter().preview(
            prepared.target_weights, prepared.prices, prepared.min_cash_pct,
            prepared.max_gross_leverage, prepared.contract_multipliers,
            prepared.asset_classes,
        )
    except Exception as exc:  # noqa: BLE001 - surface connection/broker errors to the caller
        return RebalanceResponse(ok=False, error=safe_error_message(exc, "live"))

    return _with_cost_estimate(
        dict(
            ok=True, submitted=False, target_weights=prepared.target_weights, trades=trades,
            rebalance_frequency=prepared.rebalance_frequency,
            min_cash_pct=prepared.min_cash_pct,
            max_gross_leverage=prepared.max_gross_leverage,
            signal_date=prepared.signal_date,
        ),
        account.net_liquidation,
        stats,
        trades,
    )


def _execute_submission(
    portfolio_id: str,
    target_weights: dict[str, float],
    prices: dict[str, float],
    min_cash_pct: float,
    gross_leverage: float,
    rebalance_frequency: str,
    idempotency_key: str | None = None,
    contract_multipliers: dict[str, float] | None = None,
    asset_classes: dict[str, str] | None = None,
    signal_date: str = "",
) -> RebalanceResponse:
    """The actual broker-facing submit step, shared by the REST `/rebalance` endpoint and the
    two-step agent path (`POST /api/agent/confirm`). Computed fresh right before submission
    (not reused from an earlier preview call) so the cost/exposure figures returned describe
    what was actually just submitted, against the account's true state at that moment -- not a
    possibly-stale earlier preview."""
    adapter = IBKRExecutionAdapter()
    try:
        account, _preview_trades, stats = adapter.preview(
            target_weights, prices, min_cash_pct, gross_leverage,
            contract_multipliers, asset_classes,
        )
        trades, order_confirmations = adapter.submit_target_weights(
            target_weights, prices, min_cash_pct, gross_leverage,
            contract_multipliers, asset_classes,
        )
    except PaperGuardError as exc:
        return RebalanceResponse(ok=False, error=safe_error_message(exc, "live"))
    except Exception as exc:  # noqa: BLE001 - surface connection/broker errors to the caller
        return RebalanceResponse(ok=False, error=safe_error_message(exc, "live"))

    # Durable audit-trail entry, recorded only once orders are actually placed (not on preview) --
    # see core/blotter_store.py. Best-effort by design: a blotter write failing should never mask
    # a successful order submission from the caller (the orders are real either way). The blotter
    # now carries the broker's per-order confirmations (order id / status / fills) so "what was
    # actually submitted" is reconstructible, plus a submission key so a retried request with the
    # same `idempotency_key` doesn't double-log.
    portfolio = next((p for p in list_portfolios() if p.id == portfolio_id), None)
    try:
        submission_key = idempotency_key or uuid.uuid4().hex
        record_entry(
            portfolio_id=portfolio_id,
            portfolio_name=portfolio.name if portfolio else portfolio_id,
            target_weights=target_weights,
            trades=[
                BlotterTrade(
                    symbol=t.symbol, side=t.side, quantity=t.quantity,
                    price=t.price, market_value=t.market_value,
                    order_id=conf.get("order_id"),
                    order_status=conf.get("status"),
                    filled=conf.get("filled"),
                    avg_fill_price=conf.get("avg_fill_price"),
                    estimated_commission=t.estimated_commission,
                    estimated_slippage=t.estimated_slippage,
                    estimated_cost=t.estimated_cost,
                    commission_source=t.commission_source,
                    asset_class=t.asset_class,
                    multiplier=t.multiplier,
                )
                for t, conf in zip(trades, order_confirmations)
            ],
            net_liquidation=account.net_liquidation,
            submission_key=submission_key,
        )
    except Exception:  # noqa: BLE001 - never fail a successful submission over a logging error
        pass

    return _with_cost_estimate(
        dict(
            ok=True, submitted=True, target_weights=target_weights, trades=trades,
            rebalance_frequency=rebalance_frequency, min_cash_pct=min_cash_pct,
            max_gross_leverage=gross_leverage, signal_date=signal_date,
        ),
        account.net_liquidation,
        stats,
        trades,
    )


@router.post("/portfolios/{portfolio_id}/rebalance", response_model=RebalanceResponse)
def submit_rebalance(
    portfolio_id: str,
    min_cash_pct: float | None = Query(None, ge=0.0, lt=1.0),
    max_gross_leverage: float | None = Query(None, gt=0.0, le=20.0),
    idempotency_key: str | None = None,
) -> RebalanceResponse:
    """Submits a rebalance. `idempotency_key` (optional): send the same value when retrying the
    same submission so the blotter records it only once (a retried HTTP request must not
    double-log).  Cash floor / leverage come from the global Settings unless explicitly passed."""
    prepared = _prepare_rebalance(portfolio_id, min_cash_pct, max_gross_leverage)
    if isinstance(prepared, RebalanceResponse):
        return prepared

    return _execute_submission(
        portfolio_id, prepared.target_weights, prepared.prices, prepared.min_cash_pct,
        prepared.max_gross_leverage, prepared.rebalance_frequency,
        idempotency_key=idempotency_key,
        contract_multipliers=prepared.contract_multipliers,
        asset_classes=prepared.asset_classes,
        signal_date=prepared.signal_date,
    )


class BlotterResponse(BaseModel):
    ok: bool
    entries: list[BlotterEntry] = []
    # Sum of every trade's estimated_cost across the WHOLE blotter (not just the returned/limited
    # page) -- cumulative trading cost to date, so the UI doesn't need to page through history to
    # total it. Same commission-estimate caveat as BlotterTrade.estimated_cost: sized/gated at
    # submission time, not a post-fact reconciliation against IBKR's actual charged commission.
    total_estimated_cost: float = 0.0
    error: str | None = None


@router.get("/blotter", response_model=BlotterResponse)
def get_blotter(limit: int = 100) -> BlotterResponse:
    """Every live rebalance actually submitted, most recent first -- read-only audit trail, see
    core/blotter_store.py. No broker call here (reads only the local log), safe to poll freely."""
    entries = load_blotter()
    entries.sort(key=lambda e: e.timestamp, reverse=True)
    total_estimated_cost = sum(t.estimated_cost for e in entries for t in e.trades)
    return BlotterResponse(ok=True, entries=entries[:limit], total_estimated_cost=total_estimated_cost)


@router.get("/blotter/export")
def export_blotter() -> Response:
    """The full trade blotter as a downloadable CSV -- one row per trade (not per submission),
    so it opens flat in a spreadsheet. This is this app's own durable record; it survives an
    IB Gateway restart even though the broker-side order/execution history for past sessions
    doesn't (see `IBKRClient.get_open_orders`'s docstring -- open-order/execution state is only
    ever what the *current* Gateway session knows)."""
    entries = load_blotter()
    entries.sort(key=lambda e: e.timestamp)

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "submission_timestamp", "submission_id", "portfolio_id", "portfolio_name",
            "net_liquidation_at_decision", "symbol", "side", "quantity", "price", "market_value",
            "order_id", "order_status", "filled", "avg_fill_price",
            "estimated_commission", "estimated_slippage", "estimated_cost", "commission_source",
        ]
    )
    for entry in entries:
        for t in entry.trades:
            writer.writerow(
                [
                    entry.timestamp, entry.id, entry.portfolio_id, entry.portfolio_name,
                    entry.net_liquidation, t.symbol, t.side, t.quantity, t.price, t.market_value,
                    t.order_id, t.order_status, t.filled, t.avg_fill_price,
                    t.estimated_commission, t.estimated_slippage, t.estimated_cost,
                    t.commission_source,
                ]
            )

    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=heimdall-trade-blotter.csv"},
    )
