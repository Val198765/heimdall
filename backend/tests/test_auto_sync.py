import json
from datetime import date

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
