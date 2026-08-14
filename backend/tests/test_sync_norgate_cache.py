"""Coverage for sync_norgate_cache.py's batched-write consolidation logic (sync_symbol_price /
sync_prices no longer write one file per symbol -- see docs/ENGINE_ISSUES.md §12). Not a
package (backend/scripts has no __init__.py, matching how it's run: `python
scripts/sync_norgate_cache.py`), so imported via an explicit sys.path insert, same as the
script itself is invoked outside the `app` package."""

import random
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import sync_norgate_cache as sync_mod  # noqa: E402

from app.data import cache_feed  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(cache_feed, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(cache_feed, "PRICES_CONSOLIDATED_PATH", tmp_path / "prices_all.parquet")
    monkeypatch.setattr(cache_feed, "PRICES_DIR", tmp_path / "prices")
    monkeypatch.setattr(sync_mod, "PRICES_DIR", tmp_path / "prices")
    monkeypatch.setattr(sync_mod, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(sync_mod, "MANIFEST_PATH", tmp_path / "manifest.json")
    monkeypatch.setattr(sync_mod, "PROGRESS_PATH", tmp_path / ".sync_progress.json")


def _bars(n: int, start: str, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(start, periods=n, name="Date")
    return pd.DataFrame(
        {
            "open": rng.random(n), "high": rng.random(n), "low": rng.random(n),
            "close": rng.random(n), "volume": rng.random(n),
            "dividend": np.zeros(n), "split_ratio": np.ones(n),
        },
        index=idx,
    )


class FakeNorgateFeed:
    """Stands in for NorgateFeed -- returns a fixed frame per symbol regardless of the
    requested [start, end], mimicking a real feed that always has full history available."""

    def __init__(self, frames: dict[str, pd.DataFrame]):
        self.frames = frames
        self.calls: list[tuple[str, date, date]] = []

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        self.calls.append((symbol, start, end))
        df = self.frames.get(symbol, pd.DataFrame())
        return df.loc[str(start) : str(end)] if not df.empty else df


def test_sync_prices_writes_one_consolidated_file_not_per_symbol(monkeypatch):
    feed = FakeNorgateFeed({"AAA": _bars(10, "2024-01-01", 1), "BBB": _bars(10, "2024-01-01", 2)})
    monkeypatch.setattr(sync_mod, "NorgateFeed", lambda: feed)
    manifest = {"prices": {}}
    sync_mod.sync_prices(["AAA", "BBB"], date(2024, 12, 31), lookback_days=5,
                          force_full=False, manifest=manifest, progress_every=0, parallel=1)

    assert cache_feed.PRICES_CONSOLIDATED_PATH.exists()
    assert not cache_feed.PRICES_DIR.exists()  # no per-symbol files ever written
    result = cache_feed.read_prices_consolidated()
    assert set(result["symbol"].unique()) == {"AAA", "BBB"}
    assert manifest["prices"]["AAA"]["rows"] == 10


def test_sync_prices_incremental_only_refetches_the_lookback_window(monkeypatch):
    """A symbol already cached should only be re-fetched from (cached_last - lookback_days)
    forward, not from scratch -- verified via the fake feed's recorded call range."""
    existing = _bars(10, "2024-01-01", 1)
    cache_feed.write_prices_consolidated({"AAA": existing})
    cached_last = existing.index.max().date()

    feed = FakeNorgateFeed({"AAA": _bars(20, "2023-12-01", 1)})
    monkeypatch.setattr(sync_mod, "NorgateFeed", lambda: feed)
    manifest = {"prices": {}}
    sync_mod.sync_prices(["AAA"], date(2024, 6, 1), lookback_days=5,
                          force_full=False, manifest=manifest, progress_every=0, parallel=1)

    assert len(feed.calls) == 1
    called_symbol, called_start, called_end = feed.calls[0]
    assert called_symbol == "AAA"
    assert called_start == cached_last - pd.Timedelta(days=5)
    assert called_end == date(2024, 6, 1)


def test_sync_prices_preserves_untouched_symbols_in_final_write(monkeypatch):
    """Symbols already cached but not in *this* sync run's list must survive the batched
    rewrite -- write_prices_consolidated always overwrites the whole file, so sync_prices must
    seed its in-memory picture from the existing cache first."""
    cache_feed.write_prices_consolidated({
        "OLD": _bars(5, "2024-01-01", 9),
        "AAA": _bars(5, "2024-01-01", 1),
    })
    feed = FakeNorgateFeed({"AAA": _bars(15, "2024-01-01", 1)})
    monkeypatch.setattr(sync_mod, "NorgateFeed", lambda: feed)
    manifest = {"prices": {}}
    sync_mod.sync_prices(["AAA"], date(2024, 6, 1), lookback_days=5,
                          force_full=False, manifest=manifest, progress_every=0, parallel=1)

    result = cache_feed.read_prices_consolidated()
    assert set(result["symbol"].unique()) == {"OLD", "AAA"}


def test_sync_prices_migrates_legacy_per_symbol_file_into_consolidated_output(monkeypatch):
    """A symbol only present in the old one-file-per-symbol layout gets folded into the new
    consolidated file the first time sync_prices touches it."""
    cache_feed.write_price_cache("LEGACY", _bars(5, "2024-01-01", 3))
    assert not cache_feed.PRICES_CONSOLIDATED_PATH.exists()

    feed = FakeNorgateFeed({"LEGACY": _bars(10, "2024-01-01", 3)})
    monkeypatch.setattr(sync_mod, "NorgateFeed", lambda: feed)
    manifest = {"prices": {}}
    sync_mod.sync_prices(["LEGACY"], date(2024, 6, 1), lookback_days=5,
                          force_full=False, manifest=manifest, progress_every=0, parallel=1)

    result = cache_feed.read_prices_consolidated()
    assert "LEGACY" in set(result["symbol"].unique())


def test_all_cached_price_symbols_unions_both_layouts():
    cache_feed.write_price_cache("LEGACY_ONLY", _bars(3, "2024-01-01", 1))
    cache_feed.write_prices_consolidated({"NEW_ONLY": _bars(3, "2024-01-01", 2)})
    assert sync_mod.all_cached_price_symbols() == ["LEGACY_ONLY", "NEW_ONLY"]


def test_sync_symbol_price_error_does_not_lose_existing_data():
    class ErrorFeed:
        def get_eod_bars(self, symbol, start, end):
            raise RuntimeError("simulated Norgate error")

    existing = {"AAA": _bars(5, "2024-01-01", 1)}
    status, combined, manifest_entry = sync_mod.sync_symbol_price(
        ErrorFeed(), "AAA", date(2024, 6, 1), 5, False, existing
    )
    assert status == "error"
    assert combined is None  # caller keeps the previous value; nothing is lost
    assert manifest_entry == {"last_error": "simulated Norgate error"}


class SlowFakeNorgateFeed:
    """Like FakeNorgateFeed but sleeps a random tiny amount per call -- widens the window for
    worker threads to interleave, so a regression here (manifest mutated off the main thread
    again) reliably reproduces the "dictionary changed size during iteration" crash instead of
    only failing intermittently."""

    def __init__(self, frames: dict[str, pd.DataFrame]):
        self.frames = frames

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        time.sleep(random.uniform(0, 0.005))
        df = self.frames.get(symbol, pd.DataFrame())
        return df.loc[str(start) : str(end)] if not df.empty else df


def test_sync_prices_parallel_does_not_race_on_manifest(monkeypatch):
    """Regression test for the bug fixed alongside this test: sync_symbol_price used to write
    manifest["prices"][symbol] directly from worker threads while the main thread concurrently
    ran json.dumps(manifest) inside save_manifest's periodic progress checkpoint (record() ->
    save_manifest()), which raises "RuntimeError: dictionary changed size during iteration" under
    real load (crashed a real sync at ~4,400/16,015 symbols in production). sync_symbol_price now
    returns its manifest entry instead of mutating manifest itself, so only the main thread
    (record(), in sync_prices's as_completed loop) ever touches it -- this drives many symbols
    through a real thread pool with frequent save_manifest checkpoints to prove that holds."""
    symbols = [f"SYM{i}" for i in range(200)]
    feed = SlowFakeNorgateFeed({s: _bars(5, "2024-01-01", i) for i, s in enumerate(symbols)})
    monkeypatch.setattr(sync_mod, "NorgateFeed", lambda: feed)
    manifest = {"prices": {}}

    sync_mod.sync_prices(
        symbols, date(2024, 12, 31), lookback_days=5, force_full=False,
        manifest=manifest, progress_every=5, parallel=16,
    )

    assert set(manifest["prices"]) == set(symbols)
    assert all(entry["rows"] == 5 for entry in manifest["prices"].values())
