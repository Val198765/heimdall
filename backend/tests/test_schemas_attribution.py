from datetime import date

import pandas as pd
import pytest

from app.api.schemas import compute_sector_attribution


class FeedWithMembership:
    """A feed exposing the optional bulk `get_constituents_frame`/`get_eod_bars_bulk`
    extensions `compute_sector_attribution` needs -- `FakeFeed` in conftest.py deliberately
    doesn't, so this covers the populated path those hermetic API tests can't reach."""

    def __init__(self, membership: pd.DataFrame, bars: dict[str, pd.DataFrame]) -> None:
        self._membership = membership
        self._bars = bars

    def get_constituents_frame(self, index_symbol: str) -> pd.DataFrame | None:
        return self._membership if index_symbol == "TEST_INDEX" else None

    def get_eod_bars_bulk(self, symbols: list[str], start: date, end: date) -> dict[str, pd.DataFrame]:
        return {s: self._bars[s] for s in symbols if s in self._bars}

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        return self._bars.get(symbol, pd.DataFrame())


def _feed():
    dates = pd.date_range("2024-01-01", periods=4, freq="B")
    membership = pd.DataFrame({"AAPL": [1, 1, 1, 1], "XOM": [1, 1, 1, 1]}, index=dates)
    bars = {
        "AAPL": pd.DataFrame({"close": [100.0, 102.0, 101.0, 103.0]}, index=dates),
        "XOM": pd.DataFrame({"close": [50.0, 49.0, 49.5, 50.0]}, index=dates),
    }
    return FeedWithMembership(membership, bars), dates


def test_compute_sector_attribution_is_empty_without_universe_index():
    feed, dates = _feed()
    weights_history = pd.DataFrame({"AAPL": [1.0] * 4}, index=dates)
    result = compute_sector_attribution(feed, None, weights_history, date(2024, 1, 1), date(2024, 1, 10))
    assert result == {}


def test_compute_sector_attribution_is_empty_without_sector_map(monkeypatch: pytest.MonkeyPatch):
    feed, dates = _feed()
    monkeypatch.setattr(feed, "get_sector_map", lambda symbols: {}, raising=False)
    weights_history = pd.DataFrame({"AAPL": [1.0] * 4}, index=dates)
    result = compute_sector_attribution(feed, "TEST_INDEX", weights_history, date(2024, 1, 1), date(2024, 1, 10))
    assert result == {}


def test_compute_sector_attribution_returns_per_sector_effects(monkeypatch: pytest.MonkeyPatch):
    feed, dates = _feed()
    monkeypatch.setattr(
        feed, "get_sector_map",
        lambda symbols: {"AAPL": "Technology", "XOM": "Energy"},
        raising=False,
    )
    # Portfolio fully in AAPL (Technology) every day -- the equal-weight benchmark (50/50
    # AAPL/XOM) means an overweight-Technology allocation call.
    weights_history = pd.DataFrame({"AAPL": [1.0] * 4}, index=dates)

    result = compute_sector_attribution(feed, "TEST_INDEX", weights_history, date(2024, 1, 1), date(2024, 1, 10))

    assert set(result.keys()) == {"Technology", "Energy"}
    for sector in result.values():
        assert sector.total == pytest.approx(sector.allocation + sector.selection + sector.interaction)
