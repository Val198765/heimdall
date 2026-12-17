import threading
from datetime import UTC, datetime

import pytest

from app.core import nav_history_store, nav_snapshot
from app.core.config import settings
from app.live.ibkr_client import AccountSnapshot


class FakeAdapter:
    account = AccountSnapshot(50_000.0, 10_000.0, 40_000.0, {}, "DU1234567")
    error: Exception | None = None
    calls = 0

    def __init__(self, *args, **kwargs):
        pass

    def get_account(self) -> AccountSnapshot:
        type(self).calls += 1
        if type(self).error is not None:
            raise type(self).error
        return type(self).account


@pytest.fixture(autouse=True)
def isolated_scheduler(tmp_path, monkeypatch):
    monkeypatch.setattr(nav_history_store, "NAV_HISTORY_PATH", tmp_path / "nav_history.json")
    monkeypatch.setattr(nav_snapshot, "IBKRExecutionAdapter", FakeAdapter)
    FakeAdapter.account = AccountSnapshot(50_000.0, 10_000.0, 40_000.0, {}, "DU1234567")
    FakeAdapter.error = None
    FakeAdapter.calls = 0
    original_status = nav_snapshot.status
    nav_snapshot.status = nav_snapshot.NavSnapshotStatus()
    monkeypatch.setattr(settings, "nav_snapshot_enabled", True)
    monkeypatch.setattr(settings, "nav_snapshot_time_utc", "21:05")
    yield
    nav_snapshot.status = original_status


def test_run_check_skipped_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "nav_snapshot_enabled", False)
    due = datetime(2026, 8, 3, 21, 30, tzinfo=UTC)  # Monday
    assert nav_snapshot.run_check(due) is False
    assert FakeAdapter.calls == 0
    assert nav_history_store.load_nav_history() == []


def test_should_capture_respects_weekend_time_and_attempt_date():
    friday_due = datetime(2026, 7, 31, 21, 5, tzinfo=UTC)
    saturday = datetime(2026, 8, 1, 21, 5, tzinfo=UTC)
    monday_before = datetime(2026, 8, 3, 21, 4, tzinfo=UTC)
    monday_due = datetime(2026, 8, 3, 21, 5, tzinfo=UTC)

    assert friday_due.weekday() == 4
    assert nav_snapshot.should_capture(friday_due) is True
    assert nav_snapshot.should_capture(saturday) is False
    assert nav_snapshot.should_capture(monday_before) is False
    assert nav_snapshot.should_capture(monday_due) is True

    nav_snapshot.status.last_attempt_date = monday_due.date()
    assert nav_snapshot.should_capture(monday_due) is False


def test_run_check_records_final_snapshot_and_marks_attempt():
    due = datetime(2026, 8, 3, 21, 5, tzinfo=UTC)
    assert nav_snapshot.run_check(due) is True

    assert FakeAdapter.calls == 1
    history = nav_history_store.load_nav_history()
    assert len(history) == 1
    assert history[0].date == "2026-08-03"
    assert history[0].net_liquidation == 50_000.0
    assert history[0].total_cash_value == 10_000.0
    assert history[0].final is True
    assert nav_snapshot.status.last_attempt_date == datetime(2026, 8, 3).date()
    assert nav_snapshot.status.last_snapshot_at is not None
    assert nav_snapshot.status.last_error is None


def test_second_check_same_day_does_not_duplicate_snapshot():
    first = datetime(2026, 8, 3, 21, 5, tzinfo=UTC)
    second = datetime(2026, 8, 3, 22, 0, tzinfo=UTC)
    assert nav_snapshot.run_check(first) is True
    assert nav_snapshot.run_check(second) is False

    assert FakeAdapter.calls == 1
    assert len(nav_history_store.load_nav_history()) == 1


def test_capture_skips_when_final_snapshot_already_exists_for_today():
    today = datetime.now(UTC).date()
    nav_history_store.record_snapshot(49_000.0, 9_000.0, as_of=today, final=True)

    now = datetime.now(UTC).replace(hour=22, minute=0, second=0, microsecond=0)
    assert nav_snapshot.capture_nav_snapshot(now) is False
    assert FakeAdapter.calls == 0
    assert len(nav_history_store.load_nav_history()) == 1
    assert nav_snapshot.status.last_attempt_date == now.date()


def test_broker_error_is_caught_and_does_not_record():
    FakeAdapter.error = ConnectionRefusedError("Gateway refused connection")
    due = datetime(2026, 8, 3, 21, 10, tzinfo=UTC)

    assert nav_snapshot.run_check(due) is False
    assert FakeAdapter.calls == 1
    assert nav_history_store.load_nav_history() == []
    assert nav_snapshot.status.last_error is not None
    assert "refused" in nav_snapshot.status.last_error
    assert nav_snapshot.status.last_attempt_date == due.date()
    # Failed attempt is not retried every check interval on the same day.
    assert nav_snapshot.run_check(due.replace(minute=30)) is False
    assert FakeAdapter.calls == 1


def test_run_loop_stops_cleanly_when_event_set(monkeypatch):
    called: list[bool] = []
    stop_event = threading.Event()

    def fake_run_check(now=None):
        called.append(True)
        stop_event.set()
        return True

    monkeypatch.setattr(nav_snapshot, "run_check", fake_run_check)
    nav_snapshot.run_loop(stop_event)

    assert called == [True]
