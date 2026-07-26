from fastapi import APIRouter

from app.core.risk_free_rates import sync_status
from app.core.settings_store import EngineSettings, load_settings, save_settings

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("", response_model=EngineSettings)
def get_settings() -> EngineSettings:
    return load_settings()


@router.put("", response_model=EngineSettings)
def put_settings(settings: EngineSettings) -> EngineSettings:
    save_settings(settings)
    return settings


@router.get("/risk-free-rate-status")
def get_risk_free_rate_status() -> dict:
    """Whether `scripts/sync_risk_free_rates.py` has been run -- drives the Settings page's
    indicator for whether Sharpe/Sortino and financing costs use the historical FRED series
    or the flat `risk_free_rate`/`financing_base_rate` fallbacks."""
    return sync_status()
