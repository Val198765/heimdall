"""Shared fixtures for the API-layer tests (`test_api_*.py`).

The API routes bind `default_feed` at module-import time
(`from app.data.default_feed import default_feed`), not via FastAPI `Depends` — so tests
monkeypatch each route module's own `default_feed` name directly rather than the shared
singleton in `app.data.default_feed`, which would only affect modules imported *after* the
patch. A synthetic `FakeFeed` (deterministic prices, no live Norgate/DuckDB dependency) keeps
these tests hermetic and fast, matching the pattern already used in `test_backtest.py`."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
from fastapi.testclient import TestClient


class FakeFeed:
    """Deterministic synthetic feed: AAA/CCC trend up, BBB/SPY are flat. "TEST_INDEX" is a
    fake watchlist with a fixed membership (no point-in-time churn needed for API-layer tests
    — that's already covered by `test_backtest.py`)."""

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        dates = pd.date_range(start, end, freq="B")
        if symbol in ("AAA", "CCC"):
            close = [100.0 * (1.005**i) for i in range(len(dates))]
        else:
            close = [100.0] * len(dates)
        return pd.DataFrame(
            {"open": close, "high": close, "low": close, "close": close, "volume": 1000},
            index=dates,
        )

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        return ["AAA", "BBB"] if index_symbol == "TEST_INDEX" else []

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        return ["AAA", "BBB"] if index_symbol == "TEST_INDEX" else []


EQUAL_WEIGHT_CODE = """
def on_rebalance(snapshot):
    symbols = list(snapshot.bars.keys())
    weight = 1.0 / len(symbols)
    return {s: weight for s in symbols}
"""


@pytest.fixture
def fake_feed() -> FakeFeed:
    return FakeFeed()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, fake_feed: FakeFeed) -> TestClient:
    """A TestClient wired to `FakeFeed` everywhere the API layer reads market data, and to a
    settings.json in an isolated temp path so tests never touch a real local settings file."""
    import app.api.backtest as backtest_mod
    import app.api.portfolio as portfolio_mod
    import app.api.risk as risk_mod
    import app.api.strategies as strategies_mod
    from app.main import app

    monkeypatch.setattr(backtest_mod, "default_feed", fake_feed)
    monkeypatch.setattr(portfolio_mod, "default_feed", fake_feed)
    monkeypatch.setattr(risk_mod, "default_feed", fake_feed)
    monkeypatch.setattr(strategies_mod, "default_feed", fake_feed)

    return TestClient(app)
