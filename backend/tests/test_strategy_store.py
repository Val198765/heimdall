import pytest
from pydantic import ValidationError

from app.core import strategy_store
from app.core.strategy_store import SavedStrategy


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(strategy_store, "STRATEGIES_PATH", tmp_path / "strategies.json")


def test_exactly_one_universe_source_required():
    with pytest.raises(ValidationError):
        SavedStrategy(name="Bad", code="x = 1")  # neither symbols nor universe_index
    with pytest.raises(ValidationError):
        SavedStrategy(name="Bad", code="x = 1", symbols=["AAPL"], universe_index="S&P 500")


def test_create_list_update_delete_roundtrip():
    assert strategy_store.list_strategies() == []

    created = strategy_store.create_strategy(
        SavedStrategy(name="Dow EW", code="def on_rebalance(s): return {}", universe_index="Dow Jones")
    )
    assert created.id != ""
    assert strategy_store.list_strategies() == [created]

    updated = strategy_store.update_strategy(
        created.id,
        SavedStrategy(name="Dow EW v2", code="def on_rebalance(s): return {}", universe_index="Dow Jones"),
    )
    assert updated is not None
    assert updated.name == "Dow EW v2"
    assert updated.id == created.id
    assert strategy_store.list_strategies()[0].name == "Dow EW v2"

    assert strategy_store.update_strategy("nonexistent-id", updated) is None

    assert strategy_store.delete_strategy(created.id) is True
    assert strategy_store.list_strategies() == []
    assert strategy_store.delete_strategy(created.id) is False
