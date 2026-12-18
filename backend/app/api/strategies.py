from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.schemas import SleeveRunMixin
from app.core.safe_errors import safe_error_message
from app.data.default_feed import default_feed
from app.engine.runner import StrategyRunError, run_strategy_code

router = APIRouter(prefix="/strategies", tags=["strategies"])


class RunStrategyRequest(SleeveRunMixin):
    start: date
    end: date


class Diagnostics(BaseModel):
    elapsed_seconds: float
    total_rebalance_days: int
    empty_weight_days: int
    effective_lookback_days: int
    requested_start: str | None = None
    effective_start: str | None = None
    data_coverage_start: str | None = None
    start_adjusted: bool = False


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
        return RunStrategyResponse(ok=False, error=safe_error_message(exc, "run_strategy"))
    return RunStrategyResponse(
        ok=True,
        results=results,
        diagnostics=Diagnostics(
            elapsed_seconds=diag.elapsed_seconds,
            total_rebalance_days=diag.total_rebalance_days,
            empty_weight_days=diag.empty_weight_days,
            effective_lookback_days=diag.effective_lookback_days,
            requested_start=diag.requested_start,
            effective_start=diag.effective_start,
            data_coverage_start=diag.data_coverage_start,
            start_adjusted=diag.start_adjusted,
        ),
    )
