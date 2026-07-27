from fastapi import APIRouter, HTTPException

from app.core.weighting_store import (
    SavedWeightingScript,
    create_weighting_script,
    delete_weighting_script,
    list_weighting_scripts,
    update_weighting_script,
)

router = APIRouter(prefix="/weighting-library", tags=["weighting-library"])


@router.get("", response_model=list[SavedWeightingScript])
def get_weighting_scripts() -> list[SavedWeightingScript]:
    return list_weighting_scripts()


@router.post("", response_model=SavedWeightingScript)
def post_weighting_script(script: SavedWeightingScript) -> SavedWeightingScript:
    return create_weighting_script(script)


@router.put("/{script_id}", response_model=SavedWeightingScript)
def put_weighting_script(script_id: str, script: SavedWeightingScript) -> SavedWeightingScript:
    updated = update_weighting_script(script_id, script)
    if updated is None:
        raise HTTPException(status_code=404, detail="Weighting script not found")
    return updated


@router.delete("/{script_id}")
def delete_weighting_script_route(script_id: str) -> dict[str, bool]:
    deleted = delete_weighting_script(script_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Weighting script not found")
    return {"ok": True}
