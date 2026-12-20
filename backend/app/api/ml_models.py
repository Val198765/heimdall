"""Saved ML model artifact endpoints (read-only JSON artifact library)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.core import ml_model_store

router = APIRouter(prefix="/ml-models", tags=["ml-models"])


@router.get("")
def get_ml_models() -> list[dict[str, Any]]:
    return [record.summary() for record in ml_model_store.list_ml_models()]


@router.get("/{identifier}")
def get_ml_model_route(identifier: str) -> dict[str, Any]:
    record = ml_model_store.get_ml_model(identifier)
    if record is None:
        raise HTTPException(status_code=404, detail=f"ML model artifact {identifier!r} not found")
    return record.model_dump()


@router.delete("/{identifier}")
def delete_ml_model_route(identifier: str) -> dict[str, bool]:
    if not ml_model_store.delete_ml_model(identifier):
        raise HTTPException(status_code=404, detail=f"ML model artifact {identifier!r} not found")
    return {"ok": True}
