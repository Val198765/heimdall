"""Tests for NDU health probe / launch control and data-status endpoints."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.data import ndu_control, norgate_feed


def test_ndu_start_noop_when_already_connected(monkeypatch):
    monkeypatch.setattr(ndu_control, "ndu_connected", lambda timeout=1.0: True)
    res = ndu_control.start_ndu()
    assert res.ok is True
    assert res.already_running is True
    assert res.launched is False
    assert res.connected is True


def test_ndu_start_direct_launch_and_poll(monkeypatch):
    sequence = iter([False, False, False, True])
    monkeypatch.setattr(ndu_control, "ndu_connected", lambda timeout=1.0: next(sequence))
    monkeypatch.setattr(ndu_control, "launch_mode", lambda: "direct")
    monkeypatch.setattr(ndu_control, "_resolve_exe_path", lambda: "C:/fake/ndu.exe")
    launched: list[str] = []
    monkeypatch.setattr(ndu_control, "_launch_direct", lambda exe: launched.append(exe))
    res = ndu_control.start_ndu(timeout=1.0, poll_interval=0.001)
    assert res.ok is True
    assert res.launched is True
    assert res.already_running is False
    assert res.connected is True
    assert launched == ["C:/fake/ndu.exe"]
    assert "ndu.exe" in res.message


def test_ndu_start_supervisor_mode(monkeypatch):
    sequence = iter([False, False, True])
    monkeypatch.setattr(ndu_control, "ndu_connected", lambda timeout=1.0: next(sequence))
    monkeypatch.setattr(ndu_control, "launch_mode", lambda: "supervisor")
    called: list[bool] = []
    monkeypatch.setattr(
        ndu_control, "_launch_via_supervisor", lambda timeout=15.0: called.append(True) or "started via host helper"
    )
    res = ndu_control.start_ndu(timeout=1.0, poll_interval=0.001)
    assert res.ok is True
    assert res.mode == "supervisor"
    assert res.launched is True
    assert called == [True]
    assert "host helper" in res.message


def test_ndu_start_unavailable_mode_reports_instructions(monkeypatch):
    monkeypatch.setattr(ndu_control, "ndu_connected", lambda timeout=1.0: False)
    monkeypatch.setattr(ndu_control, "launch_mode", lambda: "unavailable")
    res = ndu_control.start_ndu(timeout=0.1, poll_interval=0.001)
    assert res.ok is False
    assert res.launched is False
    assert "ndu_supervisor.py" in res.message


def test_ndu_start_handles_launch_failure(monkeypatch):
    sequence = iter([False, False])
    monkeypatch.setattr(ndu_control, "ndu_connected", lambda timeout=1.0: next(sequence))
    monkeypatch.setattr(ndu_control, "launch_mode", lambda: "supervisor")

    def boom(timeout=15.0):
        raise ConnectionRefusedError("supervisor offline")

    monkeypatch.setattr(ndu_control, "_launch_via_supervisor", boom)
    res = ndu_control.start_ndu(timeout=0.1, poll_interval=0.001)
    assert res.ok is False
    assert res.launched is False
    assert "ConnectionRefusedError" in res.message


def test_ndu_start_times_out_when_launched_but_never_connects(monkeypatch):
    monkeypatch.setattr(ndu_control, "ndu_connected", lambda timeout=1.0: False)
    monkeypatch.setattr(ndu_control, "launch_mode", lambda: "direct")
    monkeypatch.setattr(ndu_control, "_resolve_exe_path", lambda: "C:/fake/ndu.exe")
    monkeypatch.setattr(ndu_control, "_launch_direct", lambda exe: None)
    res = ndu_control.start_ndu(timeout=0.05, poll_interval=0.01)
    assert res.ok is False
    assert res.launched is True
    assert res.connected is False
    assert "did not become reachable" in res.message


def test_data_status_ndu_endpoints(client: TestClient, monkeypatch):
    monkeypatch.setattr(norgate_feed, "check_ndu_connection", lambda: False)
    monkeypatch.setattr(ndu_control, "launch_mode", lambda: "direct")
    resp = client.get("/api/data-status/ndu")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ndu_connected"] is False
    assert body["launch_mode"] == "direct"
    assert body["auto_start_enabled"] is True

    result = ndu_control.NduStartResult(
        ok=True, already_running=False, launched=True, connected=True, mode="direct",
        message="launched", elapsed_seconds=1.2,
    )
    monkeypatch.setattr(ndu_control, "start_ndu", lambda: result)
    resp = client.post("/api/data-status/ndu/start")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert resp.json()["mode"] == "direct"


def test_legacy_cache_autosync_defaults_off():
    from app.core.config import Settings

    assert Settings().auto_sync_enabled is False
