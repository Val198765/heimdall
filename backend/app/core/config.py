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


settings = Settings()
