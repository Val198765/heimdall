"""Persisted library of named, reusable strategies — so a strategy written once in the
Strategy Console can be picked (possibly several at once) into Portfolio Builder or Risk &
Optimization sleeves, instead of re-pasting its code every time."""

from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path

from pydantic import BaseModel, model_validator

from app.core.atomic_store import write_text_atomic

STRATEGIES_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "strategies.json"

# Serializes read-modify-write cycles so two concurrent saves can't lose each other's update.
_lock = threading.Lock()


class SavedStrategy(BaseModel):
    id: str = ""
    name: str
    code: str
    symbols: list[str] | None = None
    universe_index: str | None = None

    @model_validator(mode="after")
    def _exactly_one_universe_source(self) -> "SavedStrategy":
        has_symbols = bool(self.symbols)
        has_index = bool(self.universe_index)
        if has_symbols == has_index:
            raise ValueError("Provide exactly one of `symbols` or `universe_index`.")
        return self


def _load_all() -> list[SavedStrategy]:
    if not STRATEGIES_PATH.exists():
        return []
    raw = json.loads(STRATEGIES_PATH.read_text())
    return [SavedStrategy.model_validate(item) for item in raw]


def _save_all(strategies: list[SavedStrategy]) -> None:
    write_text_atomic(STRATEGIES_PATH, json.dumps([s.model_dump() for s in strategies], indent=2))


def list_strategies() -> list[SavedStrategy]:
    return _load_all()


def create_strategy(strategy: SavedStrategy) -> SavedStrategy:
    with _lock:
        strategies = _load_all()
        strategy.id = uuid.uuid4().hex
        strategies.append(strategy)
        _save_all(strategies)
    return strategy


def update_strategy(strategy_id: str, strategy: SavedStrategy) -> SavedStrategy | None:
    with _lock:
        strategies = _load_all()
        for i, existing in enumerate(strategies):
            if existing.id == strategy_id:
                strategy.id = strategy_id
                strategies[i] = strategy
                _save_all(strategies)
                return strategy
    return None


def delete_strategy(strategy_id: str) -> bool:
    with _lock:
        strategies = _load_all()
        remaining = [s for s in strategies if s.id != strategy_id]
        if len(remaining) == len(strategies):
            return False
        _save_all(remaining)
    return True
