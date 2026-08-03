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
