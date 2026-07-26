import pytest
from fastapi.testclient import TestClient

from app.core import weighting_store


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(weighting_store, "WEIGHTING_SCRIPTS_PATH", tmp_path / "weighting_scripts.json")


def _payload(**overrides):
    payload = {
        "name": "Min variance",
        "code": "def compute_weights(mu, cov, sleeve_returns, bounds, max_gross_leverage):\n    return {}\n",
    }
    payload.update(overrides)
    return payload


def test_create_list_update_delete_roundtrip(client: TestClient):
    assert client.get("/api/weighting-library").json() == []

    created = client.post("/api/weighting-library", json=_payload()).json()
    assert created["id"] != ""
    assert client.get("/api/weighting-library").json() == [created]

    updated = client.put(
        f"/api/weighting-library/{created['id']}",
        json=_payload(name="Min variance v2"),
    ).json()
    assert updated["name"] == "Min variance v2"
    assert updated["id"] == created["id"]

    assert client.put("/api/weighting-library/nonexistent-id", json=_payload()).status_code == 404

    assert client.delete(f"/api/weighting-library/{created['id']}").json() == {"ok": True}
    assert client.get("/api/weighting-library").json() == []
    assert client.delete(f"/api/weighting-library/{created['id']}").status_code == 404
