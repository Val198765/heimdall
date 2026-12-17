from fastapi.testclient import TestClient

from app.core import auto_sync  # noqa: F401 (module kept for reference)
from app.data import norgate_feed


def test_data_status_reports_connected_when_ndu_reachable(client: TestClient, monkeypatch):
    monkeypatch.setattr(norgate_feed, "check_ndu_connection", lambda: True)
    resp = client.get("/api/data-status")
    assert resp.status_code == 200
    assert resp.json() == {"ndu_connected": True}


def test_data_status_reports_disconnected_when_ndu_unreachable(client: TestClient, monkeypatch):
    monkeypatch.setattr(norgate_feed, "check_ndu_connection", lambda: False)
    resp = client.get("/api/data-status")
    assert resp.status_code == 200
    assert resp.json() == {"ndu_connected": False}


def test_check_ndu_connection_returns_false_without_raising_when_norgatedata_errors(monkeypatch):
    import sys
    import types

    fake_module = types.ModuleType("norgatedata")

    def _raise():
        raise RuntimeError("no NDU here")

    fake_module.status = _raise
    monkeypatch.setitem(sys.modules, "norgatedata", fake_module)
    assert norgate_feed.check_ndu_connection() is False


def test_local_cache_sync_endpoints_removed(client: TestClient):
    assert client.get("/api/data-status/auto-sync").status_code == 404
    assert client.post("/api/data-status/auto-sync/trigger").status_code == 404
