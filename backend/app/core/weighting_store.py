"""Persisted library of named, reusable portfolio-weighting scripts -- the `compute_weights`
functions Risk & Optimization's "Custom script" mode runs (see app/engine/weighting.py). Mirrors
app/core/strategy_store.py's pattern exactly, one level up: a `compute_weights` script written
once can be reloaded into future optimizer/walk-forward runs instead of re-pasting it, so a PM
can build up a real portfolio-management script over time rather than starting from scratch
each session."""

from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path

from pydantic import BaseModel

from app.core.atomic_store import write_text_atomic

WEIGHTING_SCRIPTS_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "weighting_scripts.json"

# Serializes read-modify-write cycles so two concurrent saves can't lose each other's update.
_lock = threading.Lock()


class SavedWeightingScript(BaseModel):
    id: str = ""
    name: str
    code: str


def _load_all() -> list[SavedWeightingScript]:
    if not WEIGHTING_SCRIPTS_PATH.exists():
        return []
    raw = json.loads(WEIGHTING_SCRIPTS_PATH.read_text())
    return [SavedWeightingScript.model_validate(item) for item in raw]


def _save_all(scripts: list[SavedWeightingScript]) -> None:
    write_text_atomic(WEIGHTING_SCRIPTS_PATH, json.dumps([s.model_dump() for s in scripts], indent=2))


def list_weighting_scripts() -> list[SavedWeightingScript]:
    return _load_all()


def create_weighting_script(script: SavedWeightingScript) -> SavedWeightingScript:
    with _lock:
        scripts = _load_all()
        script.id = uuid.uuid4().hex
        scripts.append(script)
        _save_all(scripts)
    return script


def update_weighting_script(script_id: str, script: SavedWeightingScript) -> SavedWeightingScript | None:
    with _lock:
        scripts = _load_all()
        for i, existing in enumerate(scripts):
            if existing.id == script_id:
                script.id = script_id
                scripts[i] = script
                _save_all(scripts)
                return script
    return None


def delete_weighting_script(script_id: str) -> bool:
    with _lock:
        scripts = _load_all()
        remaining = [s for s in scripts if s.id != script_id]
        if len(remaining) == len(scripts):
            return False
        _save_all(remaining)
    return True
