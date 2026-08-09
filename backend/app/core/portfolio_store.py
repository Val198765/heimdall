"""Persisted library of named, reusable portfolio blends -- a saved set of sleeves (each a
strategy + capital weight) plus the benchmark/comparison symbols they were built with, so a
blend assembled once in Portfolio Builder can be reloaded instead of re-picking every sleeve
and re-typing every weight from scratch. Mirrors app/core/strategy_store.py's pattern."""

from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, model_validator

from app.core.atomic_store import write_text_atomic

PORTFOLIOS_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "portfolios.json"

# Serializes read-modify-write cycles so two concurrent saves can't lose each other's update.
_lock = threading.Lock()


class SavedPortfolioSleeve(BaseModel):
    name: str
    code: str
    symbols: list[str] | None = None
    universe_index: str | None = None
    weight: float
    # Only meaningful with `universe_index` -- see BacktestEngine.run's docstring. Off by
    # default (today's behavior: a departed name simply disappears from view the day it leaves).
    enforce_membership_eligibility: bool = False
    # Purely an organizational tag -- "this is the market/passive core" vs. "this is an active
    # bet" -- for display grouping in Portfolio Builder and Risk & Optimization. Doesn't change
    # how the sleeve is backtested, blended, or optimized (every sleeve, beta or alpha, is still
    # its own flat line item to the optimizer -- see `SavedPortfolio`'s one-beta-max validator
    # for the only rule this tag enforces). Defaults to "alpha" so existing saved portfolios
    # remain valid with no beta layer at all.
    layer_type: Literal["beta", "alpha"] = "alpha"

    @model_validator(mode="after")
    def _exactly_one_universe_source(self) -> "SavedPortfolioSleeve":
        has_symbols = bool(self.symbols)
        has_index = bool(self.universe_index)
        if has_symbols == has_index:
            raise ValueError("Provide exactly one of `symbols` or `universe_index`.")
        return self


class SavedPortfolio(BaseModel):
    id: str = ""
    name: str
    benchmark_symbol: str
    compare_benchmark_symbols: list[str] = []
    sleeves: list[SavedPortfolioSleeve]

    @model_validator(mode="after")
    def _at_most_one_beta_layer(self) -> "SavedPortfolio":
        beta_count = sum(1 for s in self.sleeves if s.layer_type == "beta")
        if beta_count > 1:
            raise ValueError(
                f"A portfolio can have at most one beta layer (the market/passive core); "
                f"got {beta_count}. Mark the others as alpha layers instead."
            )
        return self


def _load_all() -> list[SavedPortfolio]:
    if not PORTFOLIOS_PATH.exists():
        return []
    raw = json.loads(PORTFOLIOS_PATH.read_text())
    return [SavedPortfolio.model_validate(item) for item in raw]


def _save_all(portfolios: list[SavedPortfolio]) -> None:
    write_text_atomic(PORTFOLIOS_PATH, json.dumps([p.model_dump() for p in portfolios], indent=2))


def list_portfolios() -> list[SavedPortfolio]:
    return _load_all()


def create_portfolio(portfolio: SavedPortfolio) -> SavedPortfolio:
    with _lock:
        portfolios = _load_all()
        portfolio.id = uuid.uuid4().hex
        portfolios.append(portfolio)
        _save_all(portfolios)
    return portfolio


def update_portfolio(portfolio_id: str, portfolio: SavedPortfolio) -> SavedPortfolio | None:
    with _lock:
        portfolios = _load_all()
        for i, existing in enumerate(portfolios):
            if existing.id == portfolio_id:
                portfolio.id = portfolio_id
                portfolios[i] = portfolio
                _save_all(portfolios)
                return portfolio
    return None


def delete_portfolio(portfolio_id: str) -> bool:
    with _lock:
        portfolios = _load_all()
        remaining = [p for p in portfolios if p.id != portfolio_id]
        if len(remaining) == len(portfolios):
            return False
        _save_all(remaining)
    return True
