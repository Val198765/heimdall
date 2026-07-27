from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="HEIMDALL_")

    app_name: str = "Heimdall"
    environment: str = "development"

    # Norgate Data connection is handled by the norgatedata library itself
    # (via the locally installed Norgate Data Updater), no API key needed here.

    # Optional: scripts/sync_risk_free_rates.py prefers the official FRED API
    # (api.stlouisfed.org) when this is set, since it's the stable, versioned way to pull
    # series data -- falling back to FRED's public (undocumented, key-less) CSV export
    # endpoint when it's not. Get a free key at https://fred.stlouisfed.org/docs/api/api_key.html
    fred_api_key: str | None = None


settings = Settings()
