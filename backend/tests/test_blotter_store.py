import pytest

from app.core import blotter_store
from app.core.blotter_store import BlotterTrade


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(blotter_store, "BLOTTER_PATH", tmp_path / "blotter.json")


def test_record_entry_appends_rather_than_upserts():
    blotter_store.record_entry(
        portfolio_id="p1", portfolio_name="Test Portfolio", target_weights={"AAA": 1.0},
        trades=[BlotterTrade(symbol="AAA", side="BUY", quantity=10, price=100.0, market_value=1000.0)],
        net_liquidation=10_000.0,
    )
    blotter_store.record_entry(
        portfolio_id="p1", portfolio_name="Test Portfolio", target_weights={"AAA": 0.5, "BBB": 0.5},
        trades=[BlotterTrade(symbol="BBB", side="BUY", quantity=5, price=50.0, market_value=250.0)],
        net_liquidation=10_100.0,
    )

    entries = blotter_store.load_blotter()
    assert len(entries) == 2
    assert entries[0].net_liquidation == 10_000.0
    assert entries[1].net_liquidation == 10_100.0
    assert entries[0].id != entries[1].id


def test_load_blotter_empty_when_never_written():
    assert blotter_store.load_blotter() == []


def test_record_entry_preserves_trade_detail():
    entry = blotter_store.record_entry(
        portfolio_id="p1", portfolio_name="Test Portfolio", target_weights={"AAA": 1.0},
        trades=[BlotterTrade(symbol="AAA", side="BUY", quantity=10, price=100.0, market_value=1000.0)],
        net_liquidation=10_000.0,
    )
    assert entry.trades[0].symbol == "AAA"
    assert entry.trades[0].side == "BUY"
    reloaded = blotter_store.load_blotter()
    assert reloaded[0].trades[0].market_value == 1000.0
