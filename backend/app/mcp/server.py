"""FastMCP server wiring for Heimdall.

- Registers the read-only tools from `tools_read`; when `HEIMDALL_MCP_ENABLE_LIVE_TOOLS` is
  set, the live reads too; when `HEIMDALL_MCP_ENABLE_WRITE_TOOLS` is set (default off), the
  write tools from `tools_write` (save/update/delete strategies, update settings -- every
  accepted mutation goes to the append-only audit log).
- Default transport is **stdio**: `python -m app.mcp` blocks serving an MCP client on
  stdin/stdout -- how a local agent (Claude Code/Desktop, etc.) spawns it. Zero network.
- Optional **streamable-HTTP** transport for remote clients: `build_http_app()` returns a
  Starlette app wrapped in a bearer-token check. Per docs/AUDIT_PLAN.md §6.3, it refuses to
  run without `HEIMDALL_MCP_TOKEN` set; with no token, stdio is the only transport.

Also registers the `heimdall://` resources and a `summarize-strategy` prompt from §6.
"""

from __future__ import annotations

import logging

from mcp.server.fastmcp import FastMCP
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.config import settings
from app.mcp import tools_read
from app.mcp.tools_live import LIVE_TOOLS
from app.mcp.tools_read import LIVE_READ_TOOLS, READ_TOOLS
from app.mcp.tools_write import WRITE_TOOLS

logger = logging.getLogger(__name__)

MCP_SERVER_NAME = "heimdall"


def build_mcp() -> FastMCP:
    instructions = (
        "Heimdall quant portfolio terminal -- access to its local data cache, "
        "saved strategies/portfolios, project workspaces, saved ML model artifacts, backtests, "
        "optimizations, reports, and live reads. Projects carry immutable Train/Validation/OOS "
        "splits and a lifecycle "
        "(building -> frozen -> deployed): OOS data is locked until freeze, OOS is evaluated "
        "once on the layered portfolio, and deployment unlocks after OOS. "
        "Use run_backtest/run_portfolio_backtest/optimize_portfolio to start heavy compute "
        "and poll with the matching *_result tool. Use run_accounting_backtest for the "
        "authoritative ledger-backed backtest (optionally project_id + split_stage), then read "
        "the latest run with get_latest_accounting_run/get_accounting_holdings/"
        "get_accounting_ledger/get_accounting_events/export_accounting_fact_sheet. Reports come "
        "back base64-encoded."
    )
    if settings.mcp_enable_write_tools:
        instructions += (
            " Write tools are enabled (save/update/delete_strategy with layer_type alpha|beta,"
            " create/update/freeze/deploy/delete_project, update_settings) -- every accepted "
            "write is recorded to the MCP audit log."
        )
    if settings.mcp_enable_live_tools:
        instructions += (
            " Live tools are enabled: preview_rebalance stages a live rebalance as a pending"
            " action that ONLY a human can execute (confirm in the /live UI) -- you can never"
            " place orders. cancel_all_orders removes ALL outstanding orders (remove-only,"
            " audited); it can never place or modify an order. The staging-vs-execution split"
            " is the safety model: no tool places orders, ever."
        )
    mcp = FastMCP(MCP_SERVER_NAME, instructions=instructions)

    for name, fn in READ_TOOLS.items():
        mcp.tool(name=name)(fn)
    if settings.mcp_enable_write_tools:
        for name, fn in WRITE_TOOLS.items():
            mcp.tool(name=name)(fn)
    else:
        logger.info("MCP write tools disabled (HEIMDALL_MCP_ENABLE_WRITE_TOOLS unset).")
    if settings.mcp_enable_live_tools:
        for name, fn in LIVE_READ_TOOLS.items():
            mcp.tool(name=name)(fn)
        for name, fn in LIVE_TOOLS.items():
            mcp.tool(name=name)(fn)
    else:
        logger.info("MCP live tools disabled (HEIMDALL_MCP_ENABLE_LIVE_TOOLS unset).")

    _register_resources(mcp)
    _register_prompts(mcp)
    return mcp


def _register_resources(mcp) -> None:
    """Read-only resources from docs/AUDIT_PLAN.md §6.1 -- thin wrappers over the same
    handlers the tools use, so a client can subscribe instead of poll."""
    mcp.resource("heimdall://strategies", name="Saved strategies")(
        tools_read.list_strategies
    )
    mcp.resource("heimdall://projects", name="Project workspaces")(
        tools_read.list_projects
    )
    mcp.resource("heimdall://ml-models", name="Saved ML models")(
        tools_read.list_ml_models
    )
    mcp.resource("heimdall://settings", name="Engine settings")(tools_read.get_settings)
    mcp.resource("heimdall://data-coverage", name="Cached data coverage")(
        tools_read.get_data_coverage
    )


def _register_prompts(mcp) -> None:
    @mcp.prompt(name="summarize-strategy")
    def summarize_strategy(code: str) -> str:
        """Ask a model to explain what a saved strategy does before it runs anything."""
        return (
            "Explain this strategy in plain terms: what signal it computes, how it weights "
            "the universe, and its expected behavior/risks. Quote the relevant code lines.\n\n"
            f"Strategy code:\n```python\n{code}\n```"
        )


# ---------------------------------------------------------------------------
# HTTP transport (opt-in, token-gated)
# ---------------------------------------------------------------------------


class _BearerTokenMiddleware(BaseHTTPMiddleware):
    """Minimal bearer-token gate for the streamable-HTTP mount. The MCP spec's own auth is
    OAuth-based -- heavier than this single-operator tool needs; a static token check is the
    documented §6.3 #2 approach (token in backend/.env, never NEXT_PUBLIC_*)."""

    def __init__(self, app, token: str) -> None:
        super().__init__(app)
        self._token = token

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint):
        auth = request.headers.get("authorization", "")
        if auth != f"Bearer {self._token}":
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)


def build_http_app():
    """The streamable-HTTP Starlette app, wrapped in the bearer-token check. Raises
    RuntimeError if no token is configured (empty token = stdio-only)."""
    if not settings.mcp_token:
        raise RuntimeError(
            "HEIMDALL_MCP_TOKEN is not set -- the MCP HTTP transport refuses to start without "
            "a bearer token (see docs/AUDIT_PLAN.md §6.3). stdio remains available via "
            "`python -m app.mcp`."
        )
    mcp = build_mcp()
    return _BearerTokenMiddleware(mcp.streamable_http_app(), settings.mcp_token)


def main() -> None:
    """stdio entry point: `python -m app.mcp`."""
    mcp = build_mcp()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
