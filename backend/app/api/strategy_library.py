from fastapi import APIRouter, HTTPException

from app.core.strategy_examples import list_examples
from app.core.strategy_store import (
    SavedStrategy,
    create_strategy,
    delete_strategy,
    list_strategies,
    update_strategy,
)

router = APIRouter(prefix="/strategy-library", tags=["strategy-library"])


@router.get("", response_model=list[SavedStrategy])
def get_strategies() -> list[SavedStrategy]:
    return list_strategies()


@router.get("/examples")
def get_strategy_examples() -> list[dict]:
    """Simple example strategies to load into the Strategy Console and optionally save."""
    return list_examples()


@router.post("", response_model=SavedStrategy)
def post_strategy(strategy: SavedStrategy) -> SavedStrategy:
    return create_strategy(strategy)


@router.put("/{strategy_id}", response_model=SavedStrategy)
def put_strategy(strategy_id: str, strategy: SavedStrategy) -> SavedStrategy:
    updated = update_strategy(strategy_id, strategy)
    if updated is None:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return updated


@router.delete("/{strategy_id}")
def delete_strategy_route(strategy_id: str) -> dict[str, bool]:
    deleted = delete_strategy(strategy_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return {"ok": True}
