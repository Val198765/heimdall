import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from app.core import auto_sync


@pytest.fixture(autouse=True)
def reset_auto_sync_status():
    # `auto_sync.status` is a module-level singleton (mirrors the real running process having
    # exactly one auto-sync loop) -- reset it around each test so these don't leak state into
    # each other or into test_api_data_status.py's status-endpoint test.
    original = auto_sync.status
    auto_sync.status = auto_sync.AutoSyncStatus()
    yield
    auto_sync.status = original


def test_latest_cached_trading_day_is_none_when_manifest_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(auto_sync, "MANIFEST_PATH", tmp_path / "manifest.json")
    assert auto_sync.latest_cached_trading_day() is None


def test_latest_cached_trading_day_is_max_last_date_across_symbols(tmp_path, monkeypatch):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({
        "prices": {
            "AAA": {"first_date": "2024-01-01", "last_date": "2026-07-24"},
            "BBB": {"first_date": "2024-01-01", "last_date": "2026-07-25"},
            "CCC": {"last_error": "not found"},  # no last_date -- must be ignored, not crash
        }
    }))
    monkeypatch.setattr(auto_sync, "MANIFEST_PATH", manifest_path)
    assert auto_sync.latest_cached_trading_day() == date(2026, 7, 25)


def test_sync_needed_false_on_weekend(monkeypatch):
    auto_sync.status.last_attempt_date = None
    monkeypatch.setattr(auto_sync, "latest_cached_trading_day", lambda: date(2026, 7, 24))
    saturday = date(2026, 8, 1)
    assert saturday.weekday() == 5
    assert auto_sync._sync_needed(saturday) is False


def test_sync_needed_false_when_already_attempted_today(monkeypatch):
    monday = date(2026, 8, 3)
    auto_sync.status.last_attempt_date = monday
    monkeypatch.setattr(auto_sync, "latest_cached_trading_day", lambda: date(2026, 7, 24))
    assert auto_sync._sync_needed(monday) is False


def test_sync_needed_true_when_cache_older_than_today_on_a_weekday(monkeypatch):
    auto_sync.status.last_attempt_date = None
    monkeypatch.setattr(auto_sync, "latest_cached_trading_day", lambda: date(2026, 7, 24))
    monday = date(2026, 8, 3)
    assert monday.weekday() == 0
    assert auto_sync._sync_needed(monday) is True


def test_sync_needed_false_when_cache_already_current(monkeypatch):
    auto_sync.status.last_attempt_date = None
    today = date(2026, 8, 3)
    monkeypatch.setattr(auto_sync, "latest_cached_trading_day", lambda: today)
    assert auto_sync._sync_needed(today) is False


def test_sync_needed_true_when_nothing_cached_yet(monkeypatch):
    auto_sync.status.last_attempt_date = None
    monkeypatch.setattr(auto_sync, "latest_cached_trading_day", lambda: None)
    monday = date(2026, 8, 3)
    assert auto_sync._sync_needed(monday) is True


# ---------------------------------------------------------------------------
# Phase F #4 -- cross-process sync lock
# ---------------------------------------------------------------------------


def test_sync_lock_excludes_concurrent_acquirer(tmp_path):
    """A second acquisition on the same lock path fails while the first is held, and succeeds
    again after release -- this is what stops two uvicorn workers from launching cache-sync
    subprocesses at the same time (msvcrt/flock both refuse overlapping locks)."""
    lock_path = tmp_path / "data" / "cache" / ".sync.lock"

    with auto_sync.sync_lock(lock_path) as first:
        assert first is True
        with auto_sync.sync_lock(lock_path) as second:
            assert second is False

    with auto_sync.sync_lock(lock_path) as after_release:
        assert after_release is True


def test_sync_lock_creates_parent_dirs(tmp_path):
    lock_path = tmp_path / "deep" / "nested" / ".sync.lock"
    with auto_sync.sync_lock(lock_path) as acquired:
        assert acquired is True
    assert lock_path.exists()


# ---------------------------------------------------------------------------
# Running-state + progress snapshot + manual trigger (Settings "Sync now")
# ---------------------------------------------------------------------------


def test_is_sync_running_tracks_start_and_finish(tmp_path, monkeypatch):
    progress = tmp_path / ".sync_progress.json"
    progress.write_text(json.dumps({
        "status": "running", "updated_at": datetime.now(timezone.utc).isoformat(),
    }))
    monkeypatch.setattr(auto_sync, "SYNC_PROGRESS_PATH", progress)

    assert auto_sync.is_sync_running() is False
    auto_sync.status.last_sync_started_at = datetime.now(timezone.utc)
    auto_sync.status.last_sync_finished_at = None
    assert auto_sync.is_sync_running() is True
    auto_sync.status.last_sync_finished_at = datetime.now(timezone.utc)
    assert auto_sync.is_sync_running() is False


def test_is_sync_running_stale_snapshot_means_dead_run(tmp_path, monkeypatch):
    """A run that started but whose progress snapshot hasn't been touched in >15min is dead
    (process killed -- container restart, Docker Desktop flap). It must not stay 'running' and
    wedge the UI / manual trigger forever."""
    progress = tmp_path / ".sync_progress.json"
    stale = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
    progress.write_text(json.dumps({"status": "running", "updated_at": stale}))
    monkeypatch.setattr(auto_sync, "SYNC_PROGRESS_PATH", progress)
    auto_sync.status.last_sync_started_at = datetime.now(timezone.utc)
    auto_sync.status.last_sync_finished_at = None
    assert auto_sync.is_sync_running() is False


def test_is_sync_running_missing_snapshot_means_dead_run(tmp_path, monkeypatch):
    """Started but no snapshot at all: the subprocess died before its first progress write."""
    monkeypatch.setattr(auto_sync, "SYNC_PROGRESS_PATH", tmp_path / ".sync_progress.json")
    auto_sync.status.last_sync_started_at = datetime.now(timezone.utc)
    auto_sync.status.last_sync_finished_at = None
    assert auto_sync.is_sync_running() is False


def test_read_sync_progress_none_when_not_running(tmp_path, monkeypatch):
    auto_sync.status.last_sync_started_at = None
    auto_sync.status.last_sync_finished_at = None
    monkeypatch.setattr(auto_sync, "SYNC_PROGRESS_PATH", tmp_path / ".sync_progress.json")
    assert auto_sync.read_sync_progress() is None


def test_read_sync_progress_returns_snapshot_while_running(tmp_path, monkeypatch):
    auto_sync.status.last_sync_started_at = datetime.now(timezone.utc)
    auto_sync.status.last_sync_finished_at = None
    progress = tmp_path / ".sync_progress.json"
    progress.write_text(json.dumps({
        "status": "running", "phase": "prices", "done": 100, "total": 1000,
        "current": "AAPL", "updated_at": datetime.now(timezone.utc).isoformat(),
    }))
    monkeypatch.setattr(auto_sync, "SYNC_PROGRESS_PATH", progress)
    snapshot = auto_sync.read_sync_progress()
    assert snapshot["phase"] == "prices"
    assert snapshot["done"] == 100
    assert snapshot["total"] == 1000


def test_read_sync_progress_ignores_stale_file_when_not_running(tmp_path, monkeypatch):
    """A .sync_progress.json left by a killed run must never be surfaced when no sync is
    actually executing (in-memory status is the source of truth for is_running)."""
    auto_sync.status.last_sync_started_at = None
    auto_sync.status.last_sync_finished_at = None
    progress = tmp_path / ".sync_progress.json"
    progress.write_text(json.dumps({"status": "running", "done": 5, "total": 10}))
    monkeypatch.setattr(auto_sync, "SYNC_PROGRESS_PATH", progress)
    assert auto_sync.read_sync_progress() is None


def test_trigger_sync_now_refuses_when_already_running(monkeypatch):
    monkeypatch.setattr(auto_sync, "is_sync_running", lambda: True)
    assert asyncio.run(auto_sync.trigger_sync_now()) is False


def test_trigger_sync_now_starts_when_idle(monkeypatch):
    async def fake_run_sync() -> None:
        pass

    monkeypatch.setattr(auto_sync, "_run_sync", fake_run_sync)
    monkeypatch.setattr(auto_sync, "is_sync_running", lambda: False)
    assert asyncio.run(auto_sync.trigger_sync_now()) is True
    assert auto_sync.status.last_attempt_date is not None
    assert auto_sync.status.last_sync_started_at is not None
