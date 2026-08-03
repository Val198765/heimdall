"""Live NDU (Norgate Data Updater) reachability check -- separate from `/data-coverage`, which
only reads the static sync manifest. This one actually probes the local NDU socket on every
request (see `app.data.norgate_feed.check_ndu_connection`), so it's cheap but not free -- the
frontend nav bar polls it on an interval, not per-render.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.core import auto_sync
from app.data import norgate_feed

router = APIRouter(prefix="/data-status", tags=["data-status"])


class DataStatusResponse(BaseModel):
    ndu_connected: bool


class AutoSyncStatusResponse(BaseModel):
    last_checked_at: str | None
    last_sync_started_at: str | None
    last_sync_finished_at: str | None
    last_sync_ok: bool | None
    last_attempt_date: str | None
    last_error: str | None
    latest_cached_trading_day: str | None


@router.get("", response_model=DataStatusResponse)
def get_data_status() -> DataStatusResponse:
    return DataStatusResponse(ndu_connected=norgate_feed.check_ndu_connection())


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
    )
