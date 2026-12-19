"""Persisted library of named, reusable strategies — so a strategy written once in the
Strategy Console can be picked (possibly several at once) into Portfolio Builder or Risk &
Optimization sleeves, instead of re-pasting its code every time."""

from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Literal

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
    # Fund role in a project: alpha funds are active return sleeves; one beta fund is the
    # passive/market core. Portfolio Builder preserves this role when adding sleeves.
    layer_type: Literal["alpha", "beta"] = "alpha"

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


def add_examples_if_missing(examples: list[dict]) -> list[SavedStrategy]:
    """Append example strategies whose ``id`` (or name) is not already in the library.

    Used by ``strategy_examples.sync_example_library`` on startup so new example models reach
    existing Docker/native libraries without overwriting any user-saved or edited strategy.
    """
    added: list[SavedStrategy] = []
    with _lock:
        strategies = _load_all()
        existing_ids = {s.id for s in strategies}
        existing_names = {s.name for s in strategies}
        for ex in examples:
            ex_id = str(ex.get("id") or "")
            ex_name = str(ex.get("name") or "")
            if not ex_name or ex_id in existing_ids or ex_name in existing_names:
                continue
            strategy = SavedStrategy(
                id=ex_id or "",
                name=ex_name,
                code=str(ex.get("code") or ""),
                symbols=ex.get("symbols"),
                universe_index=ex.get("universe_index"),
                layer_type=ex.get("layer_type") or "alpha",
            )
            strategies.append(strategy)
            existing_ids.add(strategy.id)
            existing_names.add(strategy.name)
            added.append(strategy)
        if added:
            _save_all(strategies)
    return added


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
