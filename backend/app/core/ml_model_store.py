"""Persisted library of named, serialized ML model artifacts.

Artifacts are plain JSON (feature spec, scaler statistics, coefficients, hyperparameters and
optional validation metrics) — never pickles or executable code — so a model fitted in a
Research Lab notebook can be loaded read-only by Strategy Console / OOS / live code. Mirrors the
atomic JSON store pattern used by the strategy/portfolio/project libraries.
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.core.atomic_store import write_text_atomic

ML_MODELS_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "ml_models.json"

_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_name(value: str) -> str:
    cleaned = str(value or "").strip()
    if not cleaned:
        raise ValueError("Model name cannot be empty.")
    return cleaned


class SavedMlModel(BaseModel):
    id: str = ""
    name: str
    description: str = ""
    artifact: dict[str, Any]
    metrics: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        return _clean_name(value)

    def summary(self) -> dict[str, Any]:
        features = self.artifact.get("feature_columns") or []
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "model_type": self.artifact.get("model_type"),
            "label_column": self.artifact.get("label_column"),
            "feature_columns": list(features) if isinstance(features, list) else [],
            "n_features": len(features) if isinstance(features, list) else 0,
            "metrics": self.metrics,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def _load_all() -> list[SavedMlModel]:
    if not ML_MODELS_PATH.exists():
        return []
    try:
        raw = json.loads(ML_MODELS_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        return []
    if not isinstance(raw, list):
        return []
    models: list[SavedMlModel] = []
    for item in raw:
        try:
            models.append(SavedMlModel.model_validate(item))
        except Exception:
            # Ignore malformed entries rather than breaking the library.
            continue
    return models


def _save_all(models: list[SavedMlModel]) -> None:
    write_text_atomic(ML_MODELS_PATH, json.dumps([m.model_dump() for m in models], indent=2))


def list_ml_models() -> list[SavedMlModel]:
    return _load_all()


def get_ml_model(identifier: str) -> SavedMlModel | None:
    key = str(identifier or "").strip()
    if not key:
        return None
    for model in _load_all():
        if model.id == key or model.name == key:
            return model
    return None


def save_ml_model(
    name: str,
    artifact: dict[str, Any],
    *,
    description: str = "",
    metrics: dict[str, Any] | None = None,
    overwrite: bool = False,
) -> SavedMlModel:
    cleaned = _clean_name(name)
    if not isinstance(artifact, dict):
        raise ValueError("Model artifact must be a JSON-serializable mapping.")
    try:
        json.dumps(artifact)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Model artifact is not JSON-serializable: {exc}") from exc
    metrics_clean = dict(metrics or {})
    try:
        json.dumps(metrics_clean)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Model metrics are not JSON-serializable: {exc}") from exc

    with _lock:
        models = _load_all()
        existing = next((m for m in models if m.name == cleaned), None)
        if existing is not None and not overwrite:
            raise ValueError(
                f"ML model artifact {cleaned!r} already exists; pass overwrite=True to replace it."
            )
        now = _now()
        if existing is not None:
            existing.description = description
            existing.artifact = artifact
            existing.metrics = metrics_clean
            existing.updated_at = now
            record = existing
        else:
            record = SavedMlModel(
                id=uuid.uuid4().hex,
                name=cleaned,
                description=description,
                artifact=artifact,
                metrics=metrics_clean,
                created_at=now,
                updated_at=now,
            )
            models.append(record)
        _save_all(models)
    return record


def delete_ml_model(identifier: str) -> bool:
    key = str(identifier or "").strip()
    with _lock:
        models = _load_all()
        remaining = [m for m in models if m.id != key and m.name != key]
        if len(remaining) == len(models):
            return False
        _save_all(remaining)
    return True
