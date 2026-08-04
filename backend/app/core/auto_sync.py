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
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
MANIFEST_PATH = BACKEND_DIR / "data" / "cache" / "manifest.json"
CHECK_INTERVAL_SECONDS = 60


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


async def _run_sync() -> None:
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
