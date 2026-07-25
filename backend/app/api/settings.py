from fastapi import APIRouter

from app.core.settings_store import EngineSettings, load_settings, save_settings

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("", response_model=EngineSettings)
def get_settings() -> EngineSettings:
    return load_settings()


@router.put("", response_model=EngineSettings)
def put_settings(settings: EngineSettings) -> EngineSettings:
    save_settings(settings)
    return settings
