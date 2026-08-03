"""Live execution adapter, matching the same interface the backtest engine uses internally
so a Strategy never knows whether it's running historically or live.

`IBKRExecutionAdapter` is the concrete implementation, composing `ibkr_client` (broker
connection) and `rebalance.generate_trade_list` (the target-weights-vs-actual-holdings diff).
It intentionally does *not* know about `SavedPortfolio`/strategy code -- the caller (the API
layer) computes `target_weights` via `live/target_weights.py` and hands them in, keeping this
module's job strictly "given target weights and current prices, reconcile the real account
against them."

Margin monitoring for this path (2026-08-03): `AccountSnapshot` now surfaces IBKR's own
real-time margin figures (`maint_margin_req`, `init_margin_req`, `available_funds`,
`excess_liquidity`, `cushion` -- see that dataclass's docstring), read from `accountSummary()`'s
existing response with no extra broker round trip. `excess_liquidity` is the number that answers
"how close to a real margin call is this account right now" -- IBKR force-liquidates when it
hits 0, which is the actual enforcement mechanism for this account, today, regardless of
anything this codebase computes.

Deliberately NOT built: a live equivalent of `engine/margin_ledger.py`'s Reg T *simulation*
(persistent margin-debit/revolver-balance walk, forced-liquidation modeling). That module exists
to price/diagnose a *backtest*, which has no broker to ask; a live/paper account already has one,
and re-deriving IBKR's own margin math independently would only risk drifting from the number
that actually governs the account, for no benefit over reading it directly (as this now does).
Revisit only if a concrete need emerges for something IBKR's own figures don't answer -- e.g.
projecting a *future* maintenance requirement under a not-yet-submitted rebalance, which
`IBKRExecutionAdapter.preview`'s what-if commission call is the natural place to extend.
"""

from __future__ import annotations

from typing import Protocol

from app.live.ibkr_client import PAPER_PORTS, AccountSnapshot, IBKRClient, OrderStatusSnapshot
from app.live.rebalance import (
    RebalanceStats,
    TradeInstruction,
    compute_rebalance_stats,
    generate_trade_list,
)


class ExecutionAdapter(Protocol):
    def submit_target_weights(self, weights: dict[str, float]) -> None:
        """Rebalances the live account to the given target weights, at the close/MOC auction."""
        ...


class PaperGuardError(Exception):
    """Raised instead of ever placing a live order -- this build only submits to a port IBKR
    reserves for paper accounts (see `ibkr_client.PAPER_PORTS`), independent of whatever the
    configured host/port happens to be. Placing real orders is a deliberate future decision,
    not something a config typo should be able to trigger."""


class IBKRExecutionAdapter:
    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        client_id: int | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.client_id = client_id

    def _client(self) -> IBKRClient:
        return IBKRClient(self.host, self.port, self.client_id)

    def get_account(self) -> AccountSnapshot:
        with self._client() as client:
            return client.get_account_snapshot()

    def list_open_orders(self) -> list[OrderStatusSnapshot]:
        with self._client() as client:
            return client.get_open_orders()

    def cancel_all_orders(self) -> None:
        with self._client() as client:
            client.cancel_all_orders()

    def preview(
        self,
        target_weights: dict[str, float],
        prices: dict[str, float],
        min_cash_pct: float = 0.0,
        max_gross_leverage: float = 1.0,
    ) -> tuple[AccountSnapshot, list[TradeInstruction], RebalanceStats]:
        """Computes the trade list and portfolio-level before/after exposure without placing
        any orders. Each trade's commission is upgraded from the local formula estimate to
        IBKR's own real, account-specific figure via a what-if order request (one connection,
        reused across every trade in the list -- not one connect/disconnect cycle per symbol)."""
        with self._client() as client:
            account = client.get_account_snapshot()
            trades = generate_trade_list(
                target_weights, account.positions, prices, account.net_liquidation,
                min_cash_pct, max_gross_leverage,
            )
            trades = [self._enrich_commission(client, t) for t in trades]

        stats = compute_rebalance_stats(
            trades, target_weights, account.positions, prices, account.net_liquidation,
            min_cash_pct, max_gross_leverage,
        )
        return account, trades, stats

    @staticmethod
    def _enrich_commission(client: IBKRClient, trade: TradeInstruction) -> TradeInstruction:
        """Replaces the formula-based commission estimate with IBKR's real what-if figure when
        available, keeping the 3bps slippage buffer untouched -- that's a separate allowance for
        the MOC fill landing worse than the closing price actually used to size the trade, not
        something IBKR's commission API has any opinion on."""
        commission = client.whatif_commission(trade.symbol, trade.side, trade.quantity)
        if commission is None:
            return trade
        return trade.model_copy(
            update={
                "estimated_commission": commission,
                "estimated_cost": commission + trade.estimated_slippage,
                "commission_source": "ibkr_whatif",
            }
        )

    def submit_target_weights(
        self,
        target_weights: dict[str, float],
        prices: dict[str, float],
        min_cash_pct: float = 0.0,
        max_gross_leverage: float = 1.0,
    ) -> list[TradeInstruction]:
        """Places one MOC order per nonzero delta between current IBKR holdings and
        `target_weights`. Refuses outright unless connecting to a known paper-trading port."""
        with self._client() as client:
            if client.port not in PAPER_PORTS:
                raise PaperGuardError(
                    f"Refusing to submit orders: port {client.port} is not a recognized paper "
                    f"port ({sorted(PAPER_PORTS)}). This build only supports paper trading."
                )
            account = client.get_account_snapshot()
            trades = generate_trade_list(
                target_weights, account.positions, prices, account.net_liquidation,
                min_cash_pct, max_gross_leverage,
            )
            for trade in trades:
                client.place_moc_order(trade.symbol, trade.side, trade.quantity)
            return trades
