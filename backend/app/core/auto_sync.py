"""Background loop that keeps the Norgate price/membership/classification cache and the
risk-free-rate series fresh automatically, so nobody has to remember to run
`scripts/sync_norgate_cache.py`/`scripts/sync_risk_free_rates.py` by hand every day.

Checks once a minute (cheap: a manifest read plus a date comparison -- see `CHECK_INTERVAL_SECONDS`)
whether today's date is newer than the cache's latest synced trading day, skipping weekends
entirely (no new EOD bar exists then regardless of whether NDU is running). At most one sync
attempt per calendar day: once attempted (success or failure), waits for the date to roll over
before trying again, so an offline NDU connection doesn't get hammered every minute for the rest
of the day.

Runs both underlying scripts as subprocesses rather than importing/calling them in-process --
reuses exactly the same, already-tested CLI path a user would run manually, and keeps the
blocking Norgate calls off the FastAPI event loop. Started from `app/main.py`'s lifespan; runs
for as long as the backend process does, no separate OS-level scheduler needed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
MANIFEST_PATH = BACKEND_DIR / "data" / "cache" / "manifest.json"
CHECK_INTERVAL_SECONDS = 60

# Cross-process lock file: two uvicorn workers (or a worker plus a manual script run) must
# not launch cache-sync subprocesses against the same Parquet files at the same time -- the
# sync scripts overwrite files in place, so a concurrent pair could interleave a torn write.
SYNC_LOCK_PATH = BACKEND_DIR / "data" / "cache" / ".sync.lock"


@dataclass
class AutoSyncStatus:
    last_checked_at: datetime | None = None
    last_sync_started_at: datetime | None = None
    last_sync_finished_at: datetime | None = None
    last_sync_ok: bool | None = None
    last_attempt_date: date | None = None  # calendar date of the most recent sync attempt
    last_error: str | None = None


status = AutoSyncStatus()


def latest_cached_trading_day() -> date | None:
    """The most recent `last_date` across every successfully cached symbol in the price
    manifest -- same aggregation `api/data_coverage.py` uses, read directly here so the
    background loop doesn't need an HTTP round trip to itself."""
    if not MANIFEST_PATH.exists():
        return None
    manifest = json.loads(MANIFEST_PATH.read_text())
    last_dates = [e["last_date"] for e in manifest.get("prices", {}).values() if "last_date" in e]
    if not last_dates:
        return None
    return date.fromisoformat(max(last_dates))


def _is_weekday(d: date) -> bool:
    return d.weekday() < 5  # Monday=0 .. Friday=4


def _sync_needed(today: date) -> bool:
    if not _is_weekday(today):
        return False
    if status.last_attempt_date == today:
        return False  # already attempted today -- wait for the date to roll over
    latest = latest_cached_trading_day()
    return latest is None or today > latest


async def _run_script(*args: str) -> tuple[bool, str]:
    process = await asyncio.create_subprocess_exec(
        sys.executable, *args,
        cwd=BACKEND_DIR,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output_bytes = await process.stdout.read() if process.stdout else b""
    await process.wait()
    return process.returncode == 0, output_bytes.decode(errors="replace")


@contextmanager
def sync_lock(lock_path: Path | None = None):
    """Advisory cross-process exclusive lock around cache-sync launches (Phase F #4).

    Yields ``True`` if this process acquired the lock, ``False`` if another process currently
    holds it (non-blocking -- the caller just skips the sync, since the holder is already
    doing it). `msvcrt.locking` on Windows / `fcntl.flock` on POSIX; on platforms with
    neither, degrades to a no-op with a warning. Testable in-process: a second acquisition on
    the same path fails while the first is held (Windows byte-range locks and `flock` both
    refuse overlapping locks regardless of process).
    """
    path = lock_path or SYNC_LOCK_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "nt":
            import msvcrt
        else:
            import fcntl  # noqa: F401 - used below; import here so ImportError is caught
    except ImportError:
        logger.warning(
            "No file-locking module available (msvcrt/fcntl) -- the auto-sync lock is disabled."
        )
        yield True
        return

    handle = open(path, "a+")
    try:
        if os.name == "nt":
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                handle.close()
                yield False
                return
        else:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                handle.close()
                yield False
                return
        try:
            yield True
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()
    except ImportError:  # pragma: no cover - same guard as above, for the late import path
        handle.close()
        yield True


async def _run_sync() -> None:
    with sync_lock() as acquired:
        if not acquired:
            logger.warning(
                "Another process is already syncing the cache -- skipping this run "
                "(lock held on %s).", SYNC_LOCK_PATH
            )
            # Resolve the status so a skipped run never looks like it's still running forever
            # (last_sync_started_at set but no finished timestamp -- e.g. a manual trigger that
            # found the lock held by a host-side sync).
            status.last_sync_finished_at = datetime.now(timezone.utc)
            status.last_sync_ok = False
            status.last_error = (
                "Another process is already syncing the cache -- this run was skipped."
            )
            return
        status.last_sync_started_at = datetime.now(timezone.utc)
        status.last_error = None
        ok_cache, output_cache = await _run_script(
            "scripts/sync_norgate_cache.py", "--all-equities", "--all-major-indices", "--sync-classifications",
        )
        ok_rates, output_rates = await _run_script("scripts/sync_risk_free_rates.py")
        status.last_sync_finished_at = datetime.now(timezone.utc)
        status.last_sync_ok = ok_cache and ok_rates
        if not status.last_sync_ok:
            # Bounded so one bad run can't grow this dict unboundedly in a long-lived process.
            status.last_error = ((output_cache if not ok_cache else "") + (output_rates if not ok_rates else ""))[-2000:]


async def run_auto_sync_loop() -> None:
    """Runs forever as a FastAPI background task (see `app/main.py`'s lifespan)."""
    while True:
        # UTC calendar day, consistent with the blotter/NAV-history timestamps -- a server west
        # of UTC would otherwise decide "is it a new day / is a sync due" on local time.
        today = datetime.now(timezone.utc).date()
        status.last_checked_at = datetime.now(timezone.utc)
        if _sync_needed(today):
            status.last_attempt_date = today
            await _run_sync()
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)


# A live sync writes progress snapshots at least every `progress_every` symbols (a minute or
# two even on slow/backoff symbols, faster with --parallel). If status says "running" but the
# snapshot is missing or hasn't been touched in this long, the sync process died (container
# restart, kill, Docker Desktop flap) without writing the finished marker -- treat it as dead
# so the Settings UI and the manual "Sync now" trigger aren't wedged until the next trading
# day. A re-launch in that window is harmless anyway: the new run hits the cross-process sync
# lock and resolves the status via the lock-skip branch.
STALE_SYNC_PROGRESS_SECONDS = 15 * 60


def is_sync_running() -> bool:
    """True while a cache sync is executing (started but not finished). Drives the Settings
    page's progress UI and the 409 guard on the manual trigger."""
    if status.last_sync_started_at is None or status.last_sync_finished_at is not None:
        return False
    try:
        if SYNC_PROGRESS_PATH.exists():
            snapshot = json.loads(SYNC_PROGRESS_PATH.read_text())
            updated = snapshot.get("updated_at")
            if updated:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(updated)).total_seconds()
                return age <= STALE_SYNC_PROGRESS_SECONDS
    except Exception:  # noqa: BLE001 - status is best-effort, never break the UI over it
        pass
    return False


# Progress snapshot written by scripts/sync_norgate_cache.py into the shared cache dir while
# it runs -- {status, phase, done, total, current, updated_at}. Read by the Settings page.
SYNC_PROGRESS_PATH = BACKEND_DIR / "data" / "cache" / ".sync_progress.json"


def read_sync_progress() -> dict | None:
    """Live progress snapshot for the auto-sync status endpoint. Returns None when no sync is
    running or no snapshot exists -- a stale file left by a killed run is never surfaced."""
    if not is_sync_running():
        return None
    try:
        if not SYNC_PROGRESS_PATH.exists():
            return None
        return json.loads(SYNC_PROGRESS_PATH.read_text())
    except Exception:  # noqa: BLE001 - progress is best-effort, never fail the status endpoint
        return None


async def trigger_sync_now() -> bool:
    """Start a cache sync immediately (the Settings page's "Sync now"), outside the daily
    schedule. Refuses (returns False) while one is already running -- the API maps that to
    HTTP 409 so the UI can't double-start a sync. Marks today as the daily attempt so the
    scheduled loop won't also fire one."""
    if is_sync_running():
        return False
    status.last_attempt_date = datetime.now(timezone.utc).date()
    status.last_sync_started_at = datetime.now(timezone.utc)  # claimed now; _run_sync refines it
    status.last_error = None
    asyncio.create_task(_run_sync())
    return True
