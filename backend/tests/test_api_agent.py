"""Tests for the two-step live path's human side: `api/agent.py` (pending list, confirm,
cancel). The MCP side that *stages* actions is covered in test_mcp_tools.py; here the pending
action is created directly against the store, then the endpoints' behavior -- execute exactly
once, refuse cancelled/expired/unknown, release on failure -- is verified against the
`FakeIBKRExecutionAdapter` the whole API suite shares."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core import pending_actions_store, portfolio_store
from tests.conftest import EQUAL_WEIGHT_CODE, FakeIBKRExecutionAdapter


@pytest.fixture(autouse=True)
def isolated_pending_store(tmp_path, monkeypatch):
    monkeypatch.setattr(
        pending_actions_store, "PENDING_ACTIONS_PATH", tmp_path / "pending_actions.json"
    )


@pytest.fixture(autouse=True)
def isolated_portfolio_store(tmp_path, monkeypatch):
    monkeypatch.setattr(portfolio_store, "PORTFOLIOS_PATH", tmp_path / "portfolios.json")


def _create_portfolio() -> str:
    portfolio = portfolio_store.create_portfolio(
        portfolio_store.SavedPortfolio(
            name="Agent Test Blend",
            benchmark_symbol="SPY",
            sleeves=[
                portfolio_store.SavedPortfolioSleeve(
                    name="equal_weight", code=EQUAL_WEIGHT_CODE, symbols=["AAA", "BBB"], weight=1.0,
                ),
            ],
        )
    )
    return portfolio.id


def _stage_action(portfolio_id: str, **kwargs) -> str:
    action = pending_actions_store.create_pending_action(
        portfolio_id=portfolio_id,
        portfolio_name="Agent Test Blend",
        target_weights={"AAA": 0.5, "BBB": 0.5},
        trades=[
            {
                "symbol": "AAA", "side": "BUY", "quantity": 5, "current_qty": 0,
                "target_qty": 5, "current_weight": 0.0, "target_weight": 0.5,
                "order_type": "MOC", "price": 100.0, "market_value": 500.0,
                "estimated_commission": 1.0, "estimated_slippage": 0.15,
                "estimated_cost": 1.15, "commission_source": "formula",
            }
        ],
        estimated_cost=1.15,
        **kwargs,
    )
    return action.id


def test_pending_lists_staged_actions_newest_first(client: TestClient):
    portfolio_id = _create_portfolio()
    first = _stage_action(portfolio_id, idempotency_key="k1")
    second = _stage_action(portfolio_id, idempotency_key="k2")

    resp = client.get("/api/agent/pending").json()
    assert resp["ok"] is True
    ids = [a["id"] for a in resp["pending_actions"]]
    assert ids == [second, first]  # newest first
    assert resp["pending_actions"][0]["expired"] is False
    assert resp["pending_actions"][0]["trades"][0]["symbol"] == "AAA"


def test_confirm_executes_submission_exactly_once(
    client: TestClient, fake_ibkr_adapter: type[FakeIBKRExecutionAdapter]
):
    portfolio_id = _create_portfolio()
    action_id = _stage_action(portfolio_id)

    resp = client.post("/api/agent/confirm", json={"pending_action_id": action_id}).json()
    assert resp["ok"] is True
    assert resp["submitted"] is True
    assert resp["pending_status"] == "confirmed"
    assert len(fake_ibkr_adapter.submitted) == 2  # AAA + BBB

    # Retried confirm -- must NOT place orders a second time.
    again = client.post("/api/agent/confirm", json={"pending_action_id": action_id}).json()
    assert again["ok"] is False
    assert "already confirmed" in again["error"]
    assert len(fake_ibkr_adapter.submitted) == 2

    assert client.get("/api/agent/pending").json()["pending_actions"] == []


def test_confirm_records_a_blotter_entry(client: TestClient, fake_ibkr_adapter):
    portfolio_id = _create_portfolio()
    action_id = _stage_action(portfolio_id)

    client.post("/api/agent/confirm", json={"pending_action_id": action_id}).json()

    blotter = client.get("/api/live/blotter").json()
    assert blotter["ok"] is True
    assert len(blotter["entries"]) == 1
    assert blotter["entries"][0]["portfolio_id"] == portfolio_id


def test_confirm_unknown_id(client: TestClient):
    resp = client.post("/api/agent/confirm", json={"pending_action_id": "nope"}).json()
    assert resp["ok"] is False
    assert "No pending action" in resp["error"]


def test_confirm_expired_action_refused(client: TestClient):
    portfolio_id = _create_portfolio()
    action_id = _stage_action(portfolio_id, ttl_hours=-1)

    resp = client.post("/api/agent/confirm", json={"pending_action_id": action_id}).json()
    assert resp["ok"] is False
    assert "expired" in resp["error"]


def test_confirm_cancelled_action_refused(client: TestClient):
    portfolio_id = _create_portfolio()
    action_id = _stage_action(portfolio_id)
    client.post(f"/api/agent/pending/{action_id}/cancel")

    resp = client.post("/api/agent/confirm", json={"pending_action_id": action_id}).json()
    assert resp["ok"] is False
    assert "cancelled" in resp["error"]


def test_failed_submission_releases_back_to_pending(
    client: TestClient, fake_ibkr_adapter: type[FakeIBKRExecutionAdapter], monkeypatch
):
    portfolio_id = _create_portfolio()
    action_id = _stage_action(portfolio_id)

    def _boom(*args, **kwargs):
        raise RuntimeError("broker unreachable")

    monkeypatch.setattr(fake_ibkr_adapter, "submit_target_weights", _boom)

    resp = client.post("/api/agent/confirm", json={"pending_action_id": action_id}).json()
    assert resp["ok"] is False
    assert resp["submitted"] is False

    # Nothing was executed and the action is back to pending for a retry.
    pending = client.get("/api/agent/pending").json()["pending_actions"]
    assert [a["id"] for a in pending] == [action_id]
    assert client.get("/api/live/blotter").json()["entries"] == []


def test_cancel_dismisses_without_trading(
    client: TestClient, fake_ibkr_adapter: type[FakeIBKRExecutionAdapter]
):
    portfolio_id = _create_portfolio()
    action_id = _stage_action(portfolio_id)

    resp = client.post(f"/api/agent/pending/{action_id}/cancel").json()
    assert resp["ok"] is True
    assert resp["cancelled"] is True
    assert fake_ibkr_adapter.submitted == []

    # A cancelled action is gone from the pending list and can't be confirmed.
    assert client.get("/api/agent/pending").json()["pending_actions"] == []
    again = client.post(f"/api/agent/pending/{action_id}/cancel").json()
    assert again["ok"] is False


def test_cancel_unknown_id(client: TestClient):
    resp = client.post("/api/agent/pending/nope/cancel").json()
    assert resp["ok"] is False
