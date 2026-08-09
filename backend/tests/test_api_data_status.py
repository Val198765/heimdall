from fastapi.testclient import TestClient

from app.core import auto_sync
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
    """`norgatedata.status()` itself should never be reached with a live socket in tests -- this
    exercises the fallback path (missing/misbehaving package) without a real NDU connection."""
    import sys
    import types

    fake_module = types.ModuleType("norgatedata")

    def _raise():
        raise RuntimeError("no NDU here")

    fake_module.status = _raise
    monkeypatch.setitem(sys.modules, "norgatedata", fake_module)
    assert norgate_feed.check_ndu_connection() is False


def test_auto_sync_status_endpoint_reports_current_state(client: TestClient, monkeypatch):
    monkeypatch.setattr(auto_sync, "latest_cached_trading_day", lambda: None)
    resp = client.get("/api/data-status/auto-sync")
    assert resp.status_code == 200
    body = resp.json()
    assert body["latest_cached_trading_day"] is None
    assert "last_checked_at" in body
    assert "last_sync_ok" in body


def test_auto_sync_status_includes_running_and_progress(client: TestClient, monkeypatch):
    monkeypatch.setattr(auto_sync, "is_sync_running", lambda: False)
    monkeypatch.setattr(auto_sync, "read_sync_progress", lambda: None)
    resp = client.get("/api/data-status/auto-sync")
    assert resp.status_code == 200
    body = resp.json()
    assert body["is_running"] is False
    assert body["sync_progress"] is None


def test_auto_sync_status_surfaces_progress_while_running(client: TestClient, monkeypatch):
    async def noop_run_sync() -> None:
        pass

    monkeypatch.setattr(auto_sync, "is_sync_running", lambda: True)
    monkeypatch.setattr(auto_sync, "read_sync_progress", lambda: {
        "status": "running", "phase": "prices", "done": 42, "total": 16019, "current": "AAPL",
    })
    monkeypatch.setattr(auto_sync, "_run_sync", noop_run_sync)
    resp = client.get("/api/data-status/auto-sync")
    assert resp.status_code == 200
    assert resp.json()["is_running"] is True
    assert resp.json()["sync_progress"]["done"] == 42


def test_trigger_auto_sync_returns_409_when_already_running(client: TestClient, monkeypatch):
    async def _busy() -> bool:
        return False

    monkeypatch.setattr(auto_sync, "trigger_sync_now", _busy)
    resp = client.post("/api/data-status/auto-sync/trigger")
    assert resp.status_code == 409


def test_trigger_auto_sync_starts_when_idle(client: TestClient, monkeypatch):
    async def _start() -> bool:
        return True

    monkeypatch.setattr(auto_sync, "trigger_sync_now", _start)
    resp = client.post("/api/data-status/auto-sync/trigger")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
