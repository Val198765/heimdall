from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel, model_validator

from app.data.default_feed import default_feed
from app.engine.runner import StrategyRunError, run_strategy_code

router = APIRouter(prefix="/strategies", tags=["strategies"])


class RunStrategyRequest(BaseModel):
    code: str
    symbols: list[str] | None = None
    universe_index: str | None = None
    start: date
    end: date
    lookback_days: int = 0
    # Only meaningful with `universe_index` -- see BacktestEngine.run's docstring. Off by
    # default (today's behavior: a departed name simply disappears from view the day it leaves).
    enforce_membership_eligibility: bool = False

    @model_validator(mode="after")
    def _exactly_one_universe_source(self) -> "RunStrategyRequest":
        if bool(self.symbols) == bool(self.universe_index):
            raise ValueError("Provide exactly one of `symbols` or `universe_index`.")
        return self


class Diagnostics(BaseModel):
    elapsed_seconds: float
    total_rebalance_days: int
    empty_weight_days: int
    effective_lookback_days: int


class RunStrategyResponse(BaseModel):
    ok: bool
    results: list[dict] = []
    diagnostics: Diagnostics | None = None
    error: str | None = None


@router.post("/run", response_model=RunStrategyResponse)
def run_strategy(request: RunStrategyRequest) -> RunStrategyResponse:
    try:
        results, diag = run_strategy_code(
            request.code,
            default_feed,
            request.symbols,
            request.start,
            request.end,
            universe_index=request.universe_index,
            lookback_days=request.lookback_days,
            enforce_membership_eligibility=request.enforce_membership_eligibility,
        )
    except StrategyRunError as exc:
        return RunStrategyResponse(ok=False, error=str(exc))
    return RunStrategyResponse(
        ok=True,
        results=results,
        diagnostics=Diagnostics(
            elapsed_seconds=diag.elapsed_seconds,
            total_rebalance_days=diag.total_rebalance_days,
            empty_weight_days=diag.empty_weight_days,
            effective_lookback_days=diag.effective_lookback_days,
        ),
    )
