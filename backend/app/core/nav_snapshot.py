"""Background EOD NAV snapshot scheduler.

NAV history used to only grow when the UI happened to poll `GET /api/live/account`. This
lightweight loop captures a `final=True` snapshot once per weekday after the configured UTC
cutoff (default 21:05 UTC -- after the US equity close in both EST and EDT), independent of UI
activity. It calls the same `IBKRExecutionAdapter().get_account()` and
`nav_history_store.record_snapshot()` path the API uses, from a daemon thread so a blocking
broker connection can never stall the FastAPI event loop.

Designed to be safe in tests: `app/main.py` skips starting the thread under pytest and when
`HEIMDALL_NAV_SNAPSHOT_ENABLED=false`; broker errors are caught and logged (never crash the
process), and at most one attempt is made per UTC day.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import UTC, date, datetime, time

from app.core import nav_history_store
from app.core.config import settings
from app.core.safe_errors import safe_error_message
from app.live.execution import IBKRExecutionAdapter

logger = logging.getLogger(__name__)

# Serializes capture attempts so a manual/overlapping check can't double-record in-process.
_capture_lock = threading.Lock()


@dataclass
class NavSnapshotStatus:
    last_checked_at: datetime | None = None
    last_attempt_date: date | None = None
    last_snapshot_at: datetime | None = None
    last_error: str | None = None


status = NavSnapshotStatus()


def _normalize_now(now: datetime | None) -> datetime:
    """UTC-aware datetime; naive inputs are treated as UTC (for deterministic tests)."""
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _parse_time_utc(value: str) -> time:
    try:
        hour_text, minute_text = value.strip().split(":", 1)
        return time(int(hour_text), int(minute_text))
    except (TypeError, ValueError):
        logger.warning(
            "Invalid HEIMDALL_NAV_SNAPSHOT_TIME_UTC=%r -- falling back to 21:05 UTC.", value
        )
        return time(21, 5)


def should_capture(now: datetime | None = None) -> bool:
    """True when a scheduled EOD snapshot is due: weekday, at/after the configured UTC time,
    and no attempt has been made yet for that UTC calendar day."""
    current = _normalize_now(now)
    if current.weekday() >= 5:  # Saturday/Sunday
        return False
    if status.last_attempt_date == current.date():
        return False
    return current.time() >= _parse_time_utc(settings.nav_snapshot_time_utc)


def capture_nav_snapshot(now: datetime | None = None) -> bool:
    """Attempt today's EOD snapshot. Returns True only when a new row was recorded.

    Skips if today was already attempted or a `final=True` snapshot already exists for today's
    UTC date. All broker/store failures are logged and swallowed -- a scheduled background task
    must never crash the backend or hammer Gateway repeatedly.
    """
    current = _normalize_now(now)
    today = current.date()
    with _capture_lock:
        if status.last_attempt_date == today:
            return False

        try:
            existing = nav_history_store.load_nav_history()
            has_final_today = any(
                snapshot.date == today.isoformat() and snapshot.final for snapshot in existing
            )
        except Exception:  # noqa: BLE001 - a corrupt history read must not crash the scheduler
            logger.exception("NAV snapshot scheduler could not read existing history")
            has_final_today = False

        status.last_attempt_date = today
        status.last_error = None
        if has_final_today:
            logger.info("NAV snapshot for %s already recorded as final -- skipping.", today)
            return False

        try:
            account = IBKRExecutionAdapter().get_account()
            nav_history_store.record_snapshot(
                account.net_liquidation,
                account.total_cash_value,
                as_of=today,
                final=True,
            )
        except Exception as exc:  # noqa: BLE001 - scheduled task must swallow all failures
            status.last_error = safe_error_message(exc, "nav-snapshot")
            return False

        status.last_snapshot_at = datetime.now(UTC)
        status.last_error = None
        logger.info(
            "Recorded EOD NAV snapshot for %s: net_liquidation=%.2f",
            today,
            account.net_liquidation,
        )
        return True


def run_check(now: datetime | None = None) -> bool:
    """One scheduler tick: check the flag/schedule and capture if due."""
    current = _normalize_now(now)
    status.last_checked_at = current
    if not settings.nav_snapshot_enabled:
        return False
    if not should_capture(current):
        return False
    return capture_nav_snapshot(current)


def run_loop(stop_event: threading.Event | None = None) -> None:
    """Runs until `stop_event` is set (used as a daemon thread from `app/main.py`)."""
    event = stop_event or threading.Event()
    while not event.is_set():
        try:
            run_check()
        except Exception:  # noqa: BLE001 - loop itself must never die from a transient error
            logger.exception("Unexpected error in NAV snapshot scheduler")
        interval = max(1.0, float(settings.nav_snapshot_check_interval_seconds))
        if event.wait(interval):
            break
