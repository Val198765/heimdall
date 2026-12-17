"""Live NDU (Norgate Data Updater) reachability check -- separate from `/data-coverage`, which
only reads the static sync manifest. This one actually probes the local NDU socket on every
request (see `app.data.norgate_feed.check_ndu_connection`), so it's cheap but not free -- the
frontend nav bar polls it on an interval, not per-render.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.core import auto_sync
from app.data import ndu_control, norgate_feed

router = APIRouter(prefix="/data-status", tags=["data-status"])


class DataStatusResponse(BaseModel):
    ndu_connected: bool


class NduStatusResponse(BaseModel):
    ndu_connected: bool
    launch_mode: str
    auto_start_enabled: bool
    supervisor_configured: bool


class NduStartResponse(BaseModel):
    ok: bool
    already_running: bool
    launched: bool
    connected: bool
    mode: str
    message: str
    elapsed_seconds: float


class AutoSyncStatusResponse(BaseModel):
    last_checked_at: str | None
    last_sync_started_at: str | None
    last_sync_finished_at: str | None
    last_sync_ok: bool | None
    last_attempt_date: str | None
    last_error: str | None
    latest_cached_trading_day: str | None
    # True while a sync is executing (started but not finished).
    is_running: bool = False
    # Live snapshot written by scripts/sync_norgate_cache.py while it runs --
    # {status, phase, done, total, current, updated_at}; None when nothing is running.
    sync_progress: dict | None = None


@router.get("", response_model=DataStatusResponse)
def get_data_status() -> DataStatusResponse:
    return DataStatusResponse(ndu_connected=norgate_feed.check_ndu_connection())


@router.get("/ndu", response_model=NduStatusResponse)
def get_ndu_status() -> NduStatusResponse:
    """NDU reachability plus how Heimdall would launch it if disconnected."""
    return NduStatusResponse(
        ndu_connected=norgate_feed.check_ndu_connection(),
        launch_mode=ndu_control.launch_mode(),
        auto_start_enabled=ndu_control.settings.ndu_auto_start,
        supervisor_configured=bool(ndu_control.settings.ndu_supervisor_url),
    )


@router.post("/ndu/start", response_model=NduStartResponse)
def start_ndu() -> NduStartResponse:
    """Launch the Norgate Data Updater if needed and wait until its status endpoint answers."""
    result = ndu_control.start_ndu()
    return NduStartResponse(**result.as_dict())


@router.get("/auto-sync", response_model=AutoSyncStatusResponse)
def get_auto_sync_status() -> AutoSyncStatusResponse:
    """Drives the Settings page's auto-sync indicator -- see app/core/auto_sync.py."""
    s = auto_sync.status
    return AutoSyncStatusResponse(
        last_checked_at=s.last_checked_at.isoformat() if s.last_checked_at else None,
        last_sync_started_at=s.last_sync_started_at.isoformat() if s.last_sync_started_at else None,
        last_sync_finished_at=s.last_sync_finished_at.isoformat() if s.last_sync_finished_at else None,
        last_sync_ok=s.last_sync_ok,
        last_attempt_date=s.last_attempt_date.isoformat() if s.last_attempt_date else None,
        last_error=s.last_error,
        latest_cached_trading_day=(
            d.isoformat() if (d := auto_sync.latest_cached_trading_day()) else None
        ),
        is_running=auto_sync.is_sync_running(),
        sync_progress=auto_sync.read_sync_progress(),
    )


@router.post("/auto-sync/trigger")
async def trigger_auto_sync() -> dict[str, bool]:
    """Start a cache sync immediately (the Settings page's "Sync now"). Returns 409 if one
    is already running, so repeated clicks can never double-start a sync."""
    started = await auto_sync.trigger_sync_now()
    if not started:
        raise HTTPException(status_code=409, detail="A cache sync is already running.")
    return {"ok": True}
