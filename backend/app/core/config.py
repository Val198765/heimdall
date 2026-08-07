from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="HEIMDALL_")

    app_name: str = "Heimdall"
    environment: str = "development"

    # Norgate Data connection is handled by the norgatedata library itself
    # (via the locally installed Norgate Data Updater), no API key needed here -- this also
    # covers scripts/sync_risk_free_rates.py, which pulls the risk-free rate from Norgate too.

    # IB Gateway/TWS connection -- no credentials here, the running Gateway process already
    # holds an authenticated session; this is just the local socket to reach it. Defaults to
    # IB Gateway's paper-trading port. Live ports (7496 TWS / 4001 Gateway) are deliberately
    # not the default -- see app/live/ibkr_client.py's PAPER_PORTS guard.
    ibkr_host: str = "127.0.0.1"
    ibkr_port: int = 4002

    # clientId management: IBKRClient checks out an id from this small fixed range (via
    # app/live/client_id_pool.py) instead of picking a fresh random one per connection, so a
    # session settles on reusing a handful of ids instead of IB Gateway's connected-clients list
    # growing unbounded. Bump the pool size if real concurrent usage regularly exhausts it.
    ibkr_client_id_base: int = 1000
    ibkr_client_id_pool_size: int = 8

    # MCP server (docs/AUDIT_PLAN.md §6): read-only tools are always available over stdio
    # (`python -m app.mcp`, spawned by a local agent). `mcp_enabled` additionally mounts the
    # streamable-HTTP transport on the FastAPI app -- which refuses to start without
    # `mcp_token` set (bearer token; empty token = stdio-only). Write/live tool flags default
    # off and are for the later phases.
    mcp_enabled: bool = False
    mcp_token: str = ""
    mcp_enable_write_tools: bool = False
    mcp_enable_live_tools: bool = False

    # Auto-sync loop (app/core/auto_sync.py): spawns the Norgate cache-sync scripts as
    # subprocesses once per day. Default true. In Docker the scripts are shipped in the image
    # and reach the host's Windows-only NDU via HEIMDALL_NORGATE_API_URL, so the container
    # refreshes the shared data volume itself; set false to prefer host-side sync only.
    auto_sync_enabled: bool = True

    # CORS origins allowed to call the API from the browser. Defaults cover the local
    # frontend under both spellings of the loopback -- browsers may open either
    # "http://localhost:3000" or "http://127.0.0.1:3000", and the fetch fails (CORS block)
    # if the page's origin isn't whitelisted. Env-overridable as a JSON list, e.g.
    # HEIMDALL_CORS_ORIGINS='["https://app.example.com"]'.
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    # Base URL of the Norgate Data Updater's local HTTP API, as the `norgatedata` package
    # sees it (applied in app/data/norgate_feed.py). Default = the package's own localhost
    # base. Containers set this to http://host.docker.internal:38889/api/v1/ so the backend
    # can probe and fall back live to the Windows-only NDU running on the host (docker-compose).
    norgate_api_url: str = "http://localhost:38889/api/v1/"


settings = Settings()
