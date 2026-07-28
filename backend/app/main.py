from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.backtest import router as backtest_router
from app.api.data_coverage import router as data_coverage_router
from app.api.live import router as live_router
from app.api.portfolio import router as portfolio_router
from app.api.portfolio_library import router as portfolio_library_router
from app.api.risk import router as risk_router
from app.api.routes import router
from app.api.settings import router as settings_router
from app.api.strategies import router as strategies_router
from app.api.strategy_library import router as strategy_library_router
from app.api.symbols import router as symbols_router
from app.api.universes import router as universes_router
from app.api.weighting_library import router as weighting_library_router
from app.core.config import settings

app = FastAPI(title=settings.app_name)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api")
app.include_router(settings_router, prefix="/api")
app.include_router(strategies_router, prefix="/api")
app.include_router(backtest_router, prefix="/api")
app.include_router(portfolio_router, prefix="/api")
app.include_router(portfolio_library_router, prefix="/api")
app.include_router(risk_router, prefix="/api")
app.include_router(strategy_library_router, prefix="/api")
app.include_router(universes_router, prefix="/api")
app.include_router(data_coverage_router, prefix="/api")
app.include_router(symbols_router, prefix="/api")
app.include_router(weighting_library_router, prefix="/api")
app.include_router(live_router, prefix="/api")
