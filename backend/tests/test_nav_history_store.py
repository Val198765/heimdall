from datetime import date

import pytest

from app.core import nav_history_store


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(nav_history_store, "NAV_HISTORY_PATH", tmp_path / "nav_history.json")


def test_record_snapshot_creates_one_entry_per_day():
    nav_history_store.record_snapshot(100_000.0, 20_000.0, as_of=date(2026, 1, 5))
    nav_history_store.record_snapshot(101_000.0, 19_500.0, as_of=date(2026, 1, 6))

    history = nav_history_store.load_nav_history()
    assert [h.date for h in history] == ["2026-01-05", "2026-01-06"]
    assert history[1].net_liquidation == 101_000.0


def test_record_snapshot_is_append_only_not_an_upsert():
    nav_history_store.record_snapshot(100_000.0, 20_000.0, as_of=date(2026, 1, 5))
    nav_history_store.record_snapshot(100_500.0, 19_800.0, as_of=date(2026, 1, 5))

    history = nav_history_store.load_nav_history()
    # Both intraday polls survive -- the pre-audit version overwrote the earlier one.
    assert len(history) == 2
    assert [h.net_liquidation for h in history] == [100_000.0, 100_500.0]
    assert all(h.timestamp for h in history)  # UTC timestamps recorded


def test_record_snapshot_final_flag_and_timestamp():
    nav_history_store.record_snapshot(100_000.0, 20_000.0, as_of=date(2026, 1, 5), final=True)

    history = nav_history_store.load_nav_history()
    assert len(history) == 1
    assert history[0].final is True
    assert history[0].timestamp != ""


def test_load_nav_history_empty_when_never_written():
    assert nav_history_store.load_nav_history() == []
