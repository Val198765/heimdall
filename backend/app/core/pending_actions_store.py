"""Pending-action store for the two-step live rebalance path (docs/AUDIT_PLAN.md §6.1 "Phase 3").

MCP's `preview_rebalance` tool computes a real trade list for a live portfolio but **never
places orders** -- it writes a *pending action* here, and only a human click in the web UI
(`POST /api/agent/confirm`) executes it. This store is the durable record of that handoff:

- One JSON file (`data/pending_actions.json`), lock-protected atomic writes (same pattern as
  `blotter_store.py`).
- Entries are created (`status=pending`), then transition once to `confirmed` or `cancelled`
  under the lock -- a confirmed action can never be re-executed (the exact idempotency
  guarantee the two-step design needs), and a cancelled one is never executed.
- A TTL (`DEFAULT_TTL_HOURS`, 24h) means stale previews expire instead of lingering; the
  confirm endpoint re-checks status + expiry and recomputes the submission fresh anyway
  (see `api/live.py`'s "computed fresh right before submission" rule).
- A claim that dies mid-flight (process crash between claim and complete) can't strand the
  action forever: `claim_pending_action` reclaims a `confirming` entry whose claim is older
  than `STALE_CLAIM_MINUTES` (10m), so a human retry after a crash re-runs the confirm.

Concurrency note: the claim lock is `threading.Lock` — process-local, like the MCP
one-compute-job semaphore. That is exactly as strong as this deployment needs (the backend
runs a single uvicorn worker — see backend/Dockerfile); if the app ever moves to multiple
workers, the claim must become a cross-process file lock (`core/auto_sync.py`'s `sync_lock`
is the existing pattern) or "exactly once" silently degrades to per-process.
- `origin` records *who* created the action ("mcp" for the agent path; the store is also
  reusable by future agent surfaces). The full trade list is stored so the human reviewing
  the pending panel sees exactly what the agent was shown.
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel

from app.core.atomic_store import write_text_atomic

PENDING_ACTIONS_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "pending_actions.json"
)

# How long a staged action stays confirmable before it expires (safety courtesy: prices move).
DEFAULT_TTL_HOURS = 24

# A claim older than this is treated as abandoned (the confirming process died mid-flight)
# and can be reclaimed by a retried confirm. Shorter than the TTL on purpose: the human
# retry window shouldn't depend on the preview's freshness.
STALE_CLAIM_MINUTES = 10

# Serializes read-modify-write cycles so concurrent confirm/cancel calls can't race a status
# transition -- "confirmed exactly once" is the core guarantee this store exists to provide.
_lock = threading.Lock()


class PendingAction(BaseModel):
    id: str = ""
    seq: int | None = None  # monotonic total order (1, 2, ...) -- stable even on same-ms creates
    created_at: str  # ISO 8601, UTC
    expires_at: str  # ISO 8601, UTC -- confirm past this is refused
    status: str = "pending"  # "pending" | "confirming" | "confirmed" | "cancelled"
    claimed_at: str | None = None  # when the in-flight confirm claimed it (stale-claim recovery)
    portfolio_id: str
    portfolio_name: str
    origin: str = "mcp"  # who staged it (mcp / future agent surfaces)
    min_cash_pct: float = 0.0
    max_gross_leverage: float = 1.0
    net_liquidation: float = 0.0
    target_weights: dict[str, float] = {}
    trades: list[dict] = []  # TradeInstruction dumps -- what the human is being asked to approve
    stats: dict | None = None  # RebalanceStats dump (before/after exposure)
    rebalance_frequency: str = ""
    estimated_cost: float = 0.0
    estimated_cost_bps: float = 0.0
    confirmed_at: str | None = None
    cancelled_at: str | None = None
    # Idempotency key: re-running the same preview (same key) returns the existing action
    # instead of staging a duplicate for double-confirmation.
    idempotency_key: str | None = None
    # What the confirm actually submitted (the fresh RebalanceResponse dump) -- kept so the
    # record shows the executed result, which may differ from the preview if prices moved.
    result: dict | None = None


def load_pending_actions() -> list[PendingAction]:
    if not PENDING_ACTIONS_PATH.exists():
        return []
    raw = json.loads(PENDING_ACTIONS_PATH.read_text(encoding="utf-8"))
    return [PendingAction.model_validate(item) for item in raw]


def is_expired(action: PendingAction, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    return now > datetime.fromisoformat(action.expires_at)


def get_pending_action(action_id: str) -> PendingAction | None:
    return next((a for a in load_pending_actions() if a.id == action_id), None)


def list_pending_actions(status: str | None = None) -> list[PendingAction]:
    """All actions, newest first by monotonic `seq`. `status` filters (e.g. "pending" for the
    confirm panel)."""
    actions = load_pending_actions()
    if status is not None:
        actions = [a for a in actions if a.status == status]
    actions.sort(key=lambda a: a.seq if a.seq is not None else 0, reverse=True)
    return actions


def create_pending_action(
    portfolio_id: str,
    portfolio_name: str,
    *,
    min_cash_pct: float = 0.0,
    max_gross_leverage: float = 1.0,
    net_liquidation: float = 0.0,
    target_weights: dict[str, float],
    trades: list[dict],
    stats: dict | None = None,
    rebalance_frequency: str = "",
    estimated_cost: float = 0.0,
    estimated_cost_bps: float = 0.0,
    origin: str = "mcp",
    ttl_hours: int = DEFAULT_TTL_HOURS,
    idempotency_key: str | None = None,
) -> PendingAction:
    """Stages a new pending action. `idempotency_key`: re-creating with the same key returns
    the already-staged action instead of writing a duplicate (mirrors blotter dedupe)."""
    with _lock:
        if idempotency_key:
            existing = next(
                (a for a in load_pending_actions() if a.idempotency_key == idempotency_key),
                None,
            )
            if existing is not None:
                return existing
        now = datetime.now(UTC)
        actions = load_pending_actions()
        action = PendingAction(
            id=uuid.uuid4().hex,
            seq=len(actions) + 1,
            created_at=now.isoformat(),
            expires_at=(now + timedelta(hours=ttl_hours)).isoformat(),
            portfolio_id=portfolio_id,
            portfolio_name=portfolio_name,
            origin=origin,
            min_cash_pct=min_cash_pct,
            max_gross_leverage=max_gross_leverage,
            net_liquidation=net_liquidation,
            target_weights=target_weights,
            trades=trades,
            stats=stats,
            rebalance_frequency=rebalance_frequency,
            estimated_cost=estimated_cost,
            estimated_cost_bps=estimated_cost_bps,
            idempotency_key=idempotency_key,
        )
        _save(actions + [action])
    return action


def claim_pending_action(action_id: str) -> PendingAction | None:
    """Atomically claims a pending action for execution (pending -> confirming). Returns the
    action, or `None` if it can't be claimed (unknown, already confirmed/cancelled, expired,
    or another *live* confirm already claimed it). A `confirming` entry whose claim is older
    than `STALE_CLAIM_MINUTES` is treated as abandoned (the claiming process crashed before
    completing/releasing) and is reclaimed. The claim is what makes "execute exactly once"
    hold for racing confirms -- the actual submission happens after the claim, and only the
    claimant may complete or release it.

    Caveat (paper-only scope): if a crash happened *after* the broker accepted orders but
    *before* the store transition, a stale reclaim lets a human retry re-submit. The blotter
    + Outstanding Orders panels let the human verify before retrying; this is a paper-trading
    build (PAPER_PORTS guard) and the two-step handoff keeps the human in the loop."""
    now = datetime.now(UTC)
    with _lock:
        actions = load_pending_actions()
        action = next((a for a in actions if a.id == action_id), None)
        if action is None or is_expired(action, now):
            return None
        if action.status == "confirming":
            claimed_at = datetime.fromisoformat(action.claimed_at) if action.claimed_at else None
            if claimed_at is None or (now - claimed_at).total_seconds() <= STALE_CLAIM_MINUTES * 60:
                return None  # a live confirm owns it
            # else: abandoned claim -- fall through and reclaim.
        elif action.status != "pending":
            return None
        action.status = "confirming"
        action.claimed_at = now.isoformat()
        _save(actions)
    return action


def complete_pending_action(action_id: str, result: dict | None = None) -> PendingAction | None:
    """Marks a claimed action `confirmed` (only valid from `confirming`) and stores what the
    submission actually returned. Returns the updated action, or `None` if it wasn't in a
    claimable state."""
    with _lock:
        actions = load_pending_actions()
        action = next((a for a in actions if a.id == action_id), None)
        if action is None or action.status != "confirming":
            return None
        action.status = "confirmed"
        action.confirmed_at = datetime.now(UTC).isoformat()
        action.result = result
        _save(actions)
    return action


def release_pending_action(action_id: str) -> PendingAction | None:
    """Returns a claimed action to `pending` after a *failed* submission, so the human can
    retry (nothing was executed). Only valid from `confirming`."""
    with _lock:
        actions = load_pending_actions()
        action = next((a for a in actions if a.id == action_id), None)
        if action is None or action.status != "confirming":
            return None
        action.status = "pending"
        _save(actions)
    return action


def cancel_pending_action(action_id: str) -> PendingAction | None:
    """Dismisses a pending action without executing anything. Returns the updated action, or
    `None` if it was already confirmed/cancelled/expired."""
    with _lock:
        actions = load_pending_actions()
        action = next((a for a in actions if a.id == action_id), None)
        if action is None or action.status != "pending" or is_expired(action):
            return None
        action.status = "cancelled"
        action.cancelled_at = datetime.now(UTC).isoformat()
        _save(actions)
    return action


def _save(actions: list[PendingAction]) -> None:
    write_text_atomic(
        PENDING_ACTIONS_PATH,
        json.dumps([a.model_dump() for a in actions], indent=2),
    )
