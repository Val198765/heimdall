"""Unit tests for `core/pending_actions_store` -- the durable record behind the two-step
live-rebalance path (MCP preview stages, human confirm executes). Every test isolates the
store path in tmp_path, never touching the real `backend/data/pending_actions.json`."""

from __future__ import annotations

import pytest

from app.core import pending_actions_store as pas


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(pas, "PENDING_ACTIONS_PATH", tmp_path / "pending_actions.json")
    return pas


def _create(store, **kwargs) -> pas.PendingAction:
    defaults = dict(
        portfolio_id="pf-1",
        portfolio_name="Test Portfolio",
        target_weights={"SPY": 0.6, "QQQ": 0.4},
        trades=[
            {
                "symbol": "SPY", "side": "BUY", "quantity": 10, "current_qty": 0,
                "target_qty": 10, "current_weight": 0.0, "target_weight": 0.6,
                "order_type": "MOC", "price": 500.0, "market_value": 5000.0,
                "estimated_commission": 1.0, "estimated_slippage": 1.5,
                "estimated_cost": 2.5, "commission_source": "formula",
            }
        ],
        estimated_cost=2.5,
    )
    defaults.update(kwargs)
    return store.create_pending_action(**defaults)


def test_create_and_roundtrip(store):
    action = _create(store)
    assert action.status == "pending"
    assert action.id and action.origin == "mcp"
    assert action.trades[0]["symbol"] == "SPY"

    loaded = store.get_pending_action(action.id)
    assert loaded is not None
    assert loaded.id == action.id
    assert loaded.portfolio_name == "Test Portfolio"
    assert loaded.estimated_cost == 2.5


def test_idempotency_key_dedupes(store):
    a1 = _create(store, idempotency_key="preview-1")
    a2 = _create(store, idempotency_key="preview-1")
    assert a1.id == a2.id
    assert len(store.load_pending_actions()) == 1

    a3 = _create(store, idempotency_key="preview-2")
    assert a3.id != a1.id
    assert len(store.load_pending_actions()) == 2


def test_claim_complete_transitions_exactly_once(store):
    action = _create(store)
    claimed = store.claim_pending_action(action.id)
    assert claimed is not None and claimed.status == "confirming"

    # A second claim (a racing retried confirm) is refused -- execute exactly once.
    assert store.claim_pending_action(action.id) is None

    completed = store.complete_pending_action(action.id, result={"ok": True})
    assert completed is not None and completed.status == "confirmed"
    assert completed.confirmed_at is not None
    assert completed.result == {"ok": True}

    # After completion nothing else can claim/complete it.
    assert store.claim_pending_action(action.id) is None
    assert store.complete_pending_action(action.id) is None


def test_release_after_failed_submission_returns_to_pending(store):
    action = _create(store)
    store.claim_pending_action(action.id)
    released = store.release_pending_action(action.id)
    assert released is not None and released.status == "pending"
    # Now claimable again for a retry.
    assert store.claim_pending_action(action.id) is not None


def test_live_claim_blocks_second_claim(store):
    """A recent (in-flight) claim can't be double-claimed even if it stays confirming."""
    action = _create(store)
    store.claim_pending_action(action.id)
    assert store.claim_pending_action(action.id) is None


def test_stale_claim_is_reclaimed_after_grace(store, monkeypatch):
    """A confirm that crashed mid-flight strands the action in `confirming`; after the
    stale-claim grace a retried confirm reclaims it instead of being stuck forever."""
    action = _create(store)
    store.claim_pending_action(action.id)
    # Pretend the claiming process died 11 minutes ago.
    from datetime import UTC, datetime, timedelta

    stale = (datetime.now(UTC) - timedelta(minutes=pas.STALE_CLAIM_MINUTES + 1)).isoformat()
    actions = store.load_pending_actions()
    actions[0].claimed_at = stale
    store._save(actions)

    reclaimed = store.claim_pending_action(action.id)
    assert reclaimed is not None and reclaimed.status == "confirming"
    # The reclaimed claim has a fresh timestamp.
    fresh = datetime.fromisoformat(store.get_pending_action(action.id).claimed_at)
    assert (datetime.now(UTC) - fresh).total_seconds() < 60


def test_claim_expired_action_refused(store):
    action = _create(store, ttl_hours=-1)  # already expired
    assert pas.is_expired(action)
    assert store.claim_pending_action(action.id) is None
    assert store.get_pending_action(action.id).status == "pending"


def test_cancel_then_claim_refused(store):
    action = _create(store)
    cancelled = store.cancel_pending_action(action.id)
    assert cancelled is not None and cancelled.status == "cancelled"
    assert cancelled.cancelled_at is not None
    assert store.claim_pending_action(action.id) is None
    assert store.cancel_pending_action(action.id) is None  # already cancelled


def test_cancel_unknown_or_expired_returns_none(store):
    assert store.cancel_pending_action("nope") is None
    expired = _create(store, ttl_hours=-1)
    assert store.cancel_pending_action(expired.id) is None
    # A claimed (in-flight) action cannot be cancelled either.
    inflight = _create(store, idempotency_key="k-inflight")
    store.claim_pending_action(inflight.id)
    assert store.cancel_pending_action(inflight.id) is None


def test_list_filters_status_newest_first(store):
    older = _create(store, idempotency_key="k-older")
    newer = _create(store, idempotency_key="k-newer")
    assert [a.id for a in store.list_pending_actions()] == [newer.id, older.id]
    assert [a.id for a in store.list_pending_actions(status="pending")] == [newer.id, older.id]

    store.claim_pending_action(older.id)
    store.complete_pending_action(older.id)
    assert [a.id for a in store.list_pending_actions(status="pending")] == [newer.id]
    assert [a.id for a in store.list_pending_actions(status="confirmed")] == [older.id]
