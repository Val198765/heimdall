"""Engine configuration: the knobs a client/operator sets once and every backtest/live run
reads from. Persisted to a local JSON file for now — swap for a real DB once multi-user."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

SETTINGS_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "settings.json"


class EngineSettings(BaseModel):
    data_source: str = "norgate"
    benchmark_symbol: str = "SPY"
    universe_watchlist: str = "S&P 500 Current & Past"
    rebalance_frequency: str = "daily"  # daily | weekly | monthly
    execution_timing: str = "next_close"  # signal on close N -> execute on close N+1
    max_gross_leverage: float = 1.0
    risk_free_rate: float = 0.0
    mode: str = "backtest"  # backtest | paper | live


def load_settings() -> EngineSettings:
    if not SETTINGS_PATH.exists():
        return EngineSettings()
    return EngineSettings.model_validate(json.loads(SETTINGS_PATH.read_text()))


def save_settings(settings: EngineSettings) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(settings.model_dump_json(indent=2))
