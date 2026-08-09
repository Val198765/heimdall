import pytest
from fastapi.testclient import TestClient

from app.core import strategy_store
from tests.conftest import EQUAL_WEIGHT_CODE


@pytest.fixture(autouse=True)
def isolated_strategy_store(tmp_path, monkeypatch):
    monkeypatch.setattr(strategy_store, "STRATEGIES_PATH", tmp_path / "strategies.json")


def test_run_strategy_returns_ok_with_diagnostics(client: TestClient):
    resp = client.post(
        "/api/strategies/run",
        json={
            "code": EQUAL_WEIGHT_CODE,
            "symbols": ["AAA", "BBB"],
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["error"] is None
    assert len(body["results"]) > 0
    assert body["diagnostics"]["elapsed_seconds"] >= 0


def test_run_strategy_rejects_both_symbols_and_universe_index(client: TestClient):
    resp = client.post(
        "/api/strategies/run",
        json={
            "code": EQUAL_WEIGHT_CODE,
            "symbols": ["AAA"],
            "universe_index": "Dow Jones Industrial Average",
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 422


def test_run_strategy_surfaces_code_error_as_ok_false(client: TestClient):
    resp = client.post(
        "/api/strategies/run",
        json={
            "code": "def on_rebalance(state):\n    raise ValueError('boom')\n",
            "symbols": ["AAA"],
            "start": "2024-01-01",
            "end": "2024-02-15",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["error"] is not None


def _payload(**overrides):
    payload = {"name": "Momentum sleeve", "code": EQUAL_WEIGHT_CODE, "symbols": ["AAA", "BBB"]}
    payload.update(overrides)
    return payload


def test_strategy_library_create_list_update_delete_roundtrip(client: TestClient):
    assert client.get("/api/strategy-library").json() == []

    created = client.post("/api/strategy-library", json=_payload()).json()
    assert created["id"] != ""
    assert client.get("/api/strategy-library").json() == [created]

    updated = client.put(
        f"/api/strategy-library/{created['id']}",
        json=_payload(name="Momentum sleeve v2"),
    ).json()
    assert updated["name"] == "Momentum sleeve v2"
    assert updated["id"] == created["id"]

    assert client.put("/api/strategy-library/nonexistent-id", json=_payload()).status_code == 404

    assert client.delete(f"/api/strategy-library/{created['id']}").json() == {"ok": True}
    assert client.get("/api/strategy-library").json() == []
    assert client.delete(f"/api/strategy-library/{created['id']}").status_code == 404


def test_strategy_library_rejects_both_symbols_and_universe_index(client: TestClient):
    resp = client.post(
        "/api/strategy-library",
        json=_payload(symbols=["AAA"], universe_index="Dow Jones Industrial Average"),
    )
    assert resp.status_code == 422
