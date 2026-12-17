import asyncio
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.accounting import router as accounting_router
from app.api.backtest import router as backtest_router
from app.api.agent import router as agent_router
from app.api.data_coverage import router as data_coverage_router
from app.api.data_status import router as data_status_router
from app.api.live import router as live_router
from app.api.portfolio import router as portfolio_router
from app.api.portfolio_library import router as portfolio_library_router
from app.api.risk import router as risk_router
from app.api.research import router as research_router
from app.api.routes import router
from app.api.settings import router as settings_router
from app.api.strategies import router as strategies_router
from app.api.strategy_library import router as strategy_library_router
from app.api.symbols import router as symbols_router
from app.api.universes import router as universes_router
from app.api.weighting_library import router as weighting_library_router
from app.core import auto_sync
from app.core.config import settings
from app.data.ndu_control import auto_start_ndu_if_needed


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Keeps the Norgate/risk-free-rate cache fresh for as long as this server runs -- see
    # app/core/auto_sync.py's module docstring. Cancelled cleanly on shutdown rather than left
    # to be killed mid-subprocess-launch by process exit. Skipped when disabled (containers:
    # the sync scripts are Windows/NDU-bound and not shipped in the image -- see
    # HEIMDALL_AUTO_SYNC_ENABLED / docker-compose.yml).
    if settings.auto_sync_enabled:
        task = asyncio.create_task(auto_sync.run_auto_sync_loop())
    else:
        task = None
    # Try to bring the Norgate Data Updater up in the background if it isn't reachable. Skipped
    # under pytest so hermetic tests never launch host applications or wait on the NDU socket.
    if settings.ndu_auto_start and "PYTEST_CURRENT_TEST" not in os.environ:
        threading.Thread(target=auto_start_ndu_if_needed, daemon=True, name="ndu-autostart").start()
    try:
        yield
    finally:
        if task is not None:
            task.cancel()


app = FastAPI(title=settings.app_name, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api")
app.include_router(settings_router, prefix="/api")
app.include_router(strategies_router, prefix="/api")
app.include_router(backtest_router, prefix="/api")
app.include_router(accounting_router, prefix="/api")
app.include_router(research_router, prefix="/api")
app.include_router(portfolio_router, prefix="/api")
app.include_router(portfolio_library_router, prefix="/api")
app.include_router(risk_router, prefix="/api")
app.include_router(strategy_library_router, prefix="/api")
app.include_router(universes_router, prefix="/api")
app.include_router(data_coverage_router, prefix="/api")
app.include_router(data_status_router, prefix="/api")
app.include_router(symbols_router, prefix="/api")
app.include_router(weighting_library_router, prefix="/api")
app.include_router(live_router, prefix="/api")
app.include_router(agent_router, prefix="/api")

# MCP streamable-HTTP transport -- opt-in via HEIMDALL_MCP_ENABLE and HEIMDALL_MCP_TOKEN
# (empty token = stdio-only; the mount refuses to start without one, see
# app/mcp/server.py::build_http_app). stdio (`python -m app.mcp`) is always available
# regardless, since a local agent spawns it itself.
if settings.mcp_enabled:
    from app.mcp.server import build_http_app

    app.mount("/mcp", build_http_app())
