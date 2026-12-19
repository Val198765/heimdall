from fastapi import APIRouter, HTTPException

from app.core import project_store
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



@router.post("", response_model=SavedStrategy)
def post_strategy(strategy: SavedStrategy) -> SavedStrategy:
    return create_strategy(strategy)


@router.put("/{strategy_id}", response_model=SavedStrategy)
def put_strategy(strategy_id: str, strategy: SavedStrategy) -> SavedStrategy:
    if project_store.artifact_is_locked("strategy_ids", strategy_id):
        raise HTTPException(
            status_code=409,
            detail="Strategy belongs to a frozen project and cannot be modified.",
        )
    updated = update_strategy(strategy_id, strategy)
    if updated is None:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return updated


@router.delete("/{strategy_id}")
def delete_strategy_route(strategy_id: str) -> dict[str, bool]:
    if project_store.artifact_is_locked("strategy_ids", strategy_id):
        raise HTTPException(
            status_code=409,
            detail="Strategy belongs to a frozen project and cannot be deleted.",
        )
    deleted = delete_strategy(strategy_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return {"ok": True}
