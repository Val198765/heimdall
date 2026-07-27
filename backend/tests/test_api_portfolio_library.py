import pytest
from fastapi.testclient import TestClient

from app.core import portfolio_store


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(portfolio_store, "PORTFOLIOS_PATH", tmp_path / "portfolios.json")


def _payload(**overrides):
    payload = {
        "name": "Balanced blend",
        "benchmark_symbol": "SPY",
        "sleeves": [
            {"name": "sleeve-a", "code": "def on_rebalance(s): return {}", "symbols": ["AAPL"], "weight": 0.5}
        ],
    }
    payload.update(overrides)
    return payload


def test_create_list_update_delete_roundtrip(client: TestClient):
    assert client.get("/api/portfolio-library").json() == []

    created = client.post("/api/portfolio-library", json=_payload()).json()
    assert created["id"] != ""
    assert client.get("/api/portfolio-library").json() == [created]

    updated = client.put(
        f"/api/portfolio-library/{created['id']}",
        json=_payload(name="Balanced blend v2"),
    ).json()
    assert updated["name"] == "Balanced blend v2"
    assert updated["id"] == created["id"]

    assert client.put("/api/portfolio-library/nonexistent-id", json=_payload()).status_code == 404

    assert client.delete(f"/api/portfolio-library/{created['id']}").json() == {"ok": True}
    assert client.get("/api/portfolio-library").json() == []
    assert client.delete(f"/api/portfolio-library/{created['id']}").status_code == 404
