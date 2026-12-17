"""Live NDU (Norgate Data Updater) reachability check -- separate from `/data-coverage`, which
only reads the static sync manifest. This one actually probes the local NDU socket on every
request (see `app.data.norgate_feed.check_ndu_connection`), so it's cheap but not free -- the
frontend nav bar polls it on an interval, not per-render.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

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
