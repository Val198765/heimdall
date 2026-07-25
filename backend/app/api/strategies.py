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

    @model_validator(mode="after")
    def _exactly_one_universe_source(self) -> "RunStrategyRequest":
        if bool(self.symbols) == bool(self.universe_index):
            raise ValueError("Provide exactly one of `symbols` or `universe_index`.")
        return self


class RunStrategyResponse(BaseModel):
    ok: bool
    results: list[dict] = []
    error: str | None = None


@router.post("/run", response_model=RunStrategyResponse)
def run_strategy(request: RunStrategyRequest) -> RunStrategyResponse:
    try:
        results = run_strategy_code(
            request.code,
            default_feed,
            request.symbols,
            request.start,
            request.end,
            universe_index=request.universe_index,
        )
    except StrategyRunError as exc:
        return RunStrategyResponse(ok=False, error=str(exc))
    return RunStrategyResponse(ok=True, results=results)
