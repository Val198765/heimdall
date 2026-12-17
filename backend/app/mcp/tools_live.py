"""Phase 3 live tools (docs/AUDIT_PLAN.md §6.1 "Phase 3") -- gated behind
`HEIMDALL_MCP_ENABLE_LIVE_TOOLS` alongside the live *reads* in tools_read.py.

The rule this module exists to enforce: **no tool can place or modify an order.** `preview_rebalance`
computes the real trade list and *stages* it as a pending action in
`core/pending_actions_store.py` -- it returns the pending action id and never touches the
broker. Only a human click in the web UI (`POST /api/agent/confirm`, the "Pending
confirmations" panel in the /live page) can execute a staged action. The one removal tool,
`cancel_all_orders`, is explicitly **remove-only** (the operator asked for it 2026-08-08): it
cancels outstanding orders and can never place or modify one -- it is the panic button for a
bad staged submission, recorded in the MCP audit log. The PaperGuardError port guard
(live/execution.py) protects against misconfiguration, not against an LLM deciding to
rebalance -- this two-step handoff is the real control.
"""

from typing import Any

from app.api import live as live_api
from app.core import mcp_audit, pending_actions_store, portfolio_store
from app.mcp._broker_thread import run_broker_call


def preview_rebalance(
    portfolio_id: str,
    min_cash_pct: float | None = None,
    max_gross_leverage: float | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Stage a live/paper rebalance for a saved portfolio for HUMAN confirmation. Computes
    the exact MOC trade list + estimated cost against the account's current holdings and
    writes it to the pending-actions store -- **no orders are placed by this tool**. A human
    must confirm in the /live UI (POST /api/agent/confirm) for anything to reach the broker.
    Returns `{pending_action_id, status, expires_at, portfolio_id, trades, estimated_cost,
    ...}`. `idempotency_key` (optional): re-calling with the same key returns the already
    staged action instead of staging a duplicate. The submission itself is recomputed fresh
    at confirm time, so the stored trades are what the human reviews, not necessarily the
    final fill."""
    response = run_broker_call(
        live_api.preview_rebalance, portfolio_id, min_cash_pct, max_gross_leverage
    )
    if not response.ok:
        return {"error": response.error or "preview failed."}

    portfolio = next(
        (p for p in portfolio_store.list_portfolios() if p.id == portfolio_id), None
    )
    action = pending_actions_store.create_pending_action(
        portfolio_id=portfolio_id,
        portfolio_name=portfolio.name if portfolio else portfolio_id,
        min_cash_pct=response.min_cash_pct,
        max_gross_leverage=response.max_gross_leverage,
        net_liquidation=response.net_liquidation,
        target_weights=response.target_weights,
        trades=[t.model_dump(mode="json") for t in response.trades],
        stats=response.stats.model_dump(mode="json") if response.stats else None,
        rebalance_frequency=response.rebalance_frequency,
        estimated_cost=response.estimated_cost,
        estimated_cost_bps=response.estimated_cost_bps,
        origin="mcp",
        idempotency_key=idempotency_key,
    )
    # Idempotency-key dedupe may have returned an action that is no longer confirmable
    # (already confirmed/cancelled) -- staging it as a fresh pending action would be wrong.
    if action.status != "pending":
        return {
            "error": (
                f"idempotency_key {idempotency_key!r} was already used by a {action.status} "
                "action -- use a fresh key to stage a new rebalance."
            )
        }
    return {
        "pending_action_id": action.id,
        "status": action.status,
        "expires_at": action.expires_at,
        "portfolio_id": action.portfolio_id,
        "portfolio_name": action.portfolio_name,
        "trades": action.trades,
        "stats": action.stats,
        "net_liquidation": action.net_liquidation,
        "target_weights": action.target_weights,
        "estimated_cost": action.estimated_cost,
        "estimated_cost_bps": action.estimated_cost_bps,
    }


def list_pending_actions() -> dict:
    """Every staged live rebalance awaiting human confirmation, newest first. Read-only: no
    tool can execute or cancel these -- only the human endpoints (`POST /api/agent/confirm`,
    `POST /api/agent/pending/{id}/cancel`) can."""
    return {
        "pending_actions": [
            a.model_dump(mode="json")
            for a in pending_actions_store.list_pending_actions(status="pending")
        ]
    }


def cancel_all_orders() -> dict:
    """Cancel EVERY open order on the live/paper account right now -- remove-only: this tool
    can never place a new order or modify an existing one, and it also cancels orders placed
    from other clients (TWS, etc.), not just this app's. It is the panic button if a staged
    submission went out wrong. Best-effort before the exchange's MOC cancel cutoff
    (~15:45-15:50 ET): after that IBKR itself rejects cancels, which surfaces as an error
    here. Recorded in the MCP audit log (unlike read tools)."""
    result = run_broker_call(live_api.cancel_all_orders)
    if result.ok:
        mcp_audit.record_audit("cancel_all_orders", {})
    return result.model_dump(mode="json")


# Phase 3 live tools -- registered together with LIVE_READ_TOOLS when
# HEIMDALL_MCP_ENABLE_LIVE_TOOLS is set (default off). preview_rebalance/list_pending_actions
# never touch the broker; cancel_all_orders is remove-only and audited. No submit tool.
LIVE_TOOLS: dict[str, Any] = {
    "preview_rebalance": preview_rebalance,
    "list_pending_actions": list_pending_actions,
    "cancel_all_orders": cancel_all_orders,
}
