"""Coverage for DuckDBFeed.get_eod_bars_bulk's two read paths (consolidated file, and the
older per-symbol-file fallback) -- see docs/ENGINE_ISSUES.md §12."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.data import cache_feed, timeseries_db
from app.data.timeseries_db import DuckDBFeed


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(cache_feed, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(cache_feed, "PRICES_CONSOLIDATED_PATH", tmp_path / "prices_all.parquet")
    monkeypatch.setattr(cache_feed, "PRICES_DIR", tmp_path / "prices")
    monkeypatch.setattr(timeseries_db, "PRICES_CONSOLIDATED_PATH", tmp_path / "prices_all.parquet")
    monkeypatch.setattr(timeseries_db, "PRICES_DIR", tmp_path / "prices")


def _bars(n: int = 10, seed: int = 0, start: str = "2024-01-01") -> pd.DataFrame:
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


def test_bulk_read_from_consolidated_file():
    frames = {"AAA": _bars(seed=1), "BBB": _bars(seed=2)}
    cache_feed.write_prices_consolidated(frames)

    feed = DuckDBFeed()
    result = feed.get_eod_bars_bulk(["AAA", "BBB"], date(2024, 1, 1), date(2024, 12, 31))
    assert set(result.keys()) == {"AAA", "BBB"}
    assert len(result["AAA"]) == 10
    assert list(result["AAA"].columns) == ["open", "high", "low", "close", "volume", "dividend", "split_ratio"]


def test_bulk_read_omits_symbols_not_cached_at_all():
    cache_feed.write_prices_consolidated({"AAA": _bars()})
    feed = DuckDBFeed()
    result = feed.get_eod_bars_bulk(["AAA", "ZZZ"], date(2024, 1, 1), date(2024, 12, 31))
    assert set(result.keys()) == {"AAA"}


def test_bulk_read_returns_empty_frame_not_missing_key_when_cached_outside_date_range():
    """A symbol that IS cached but has no rows in [start, end] must still get an empty
    DataFrame entry (present key), not be dropped entirely -- `get_eod_bars` treats a missing
    key as a cache miss (raises CacheMissError), which would be wrong here: the symbol genuinely
    has cached data, just not in this window."""
    cache_feed.write_prices_consolidated({"AAA": _bars(start="2024-01-01", n=5)})
    feed = DuckDBFeed()
    result = feed.get_eod_bars_bulk(["AAA"], date(2030, 1, 1), date(2030, 12, 31))
    assert "AAA" in result
    assert result["AAA"].empty


def test_get_eod_bars_single_symbol_via_consolidated_path():
    cache_feed.write_prices_consolidated({"AAA": _bars(seed=5)})
    feed = DuckDBFeed()
    df = feed.get_eod_bars("AAA", date(2024, 1, 1), date(2024, 12, 31))
    assert len(df) == 10


def test_get_eod_bars_raises_cache_miss_for_unknown_symbol():
    cache_feed.write_prices_consolidated({"AAA": _bars()})
    feed = DuckDBFeed()
    with pytest.raises(cache_feed.CacheMissError):
        feed.get_eod_bars("ZZZ", date(2024, 1, 1), date(2024, 12, 31))


def test_bulk_read_falls_back_to_legacy_per_symbol_files_when_no_consolidated_file():
    """A cache that hasn't been re-synced since the consolidated file shipped (no
    prices_all.parquet at all) must still work via the old one-file-per-symbol layout."""
    bars = _bars(seed=7)
    cache_feed.write_price_cache("AAA", bars)
    assert not cache_feed.PRICES_CONSOLIDATED_PATH.exists()

    feed = DuckDBFeed()
    result = feed.get_eod_bars_bulk(["AAA"], date(2024, 1, 1), date(2024, 12, 31))
    assert "AAA" in result
    assert len(result["AAA"]) == 10


def test_bulk_read_prefers_consolidated_over_legacy_when_both_exist():
    """If a symbol somehow exists in both layouts (stale legacy file left over after
    migration), the consolidated file wins -- it's the one sync_norgate_cache.py keeps current."""
    cache_feed.write_price_cache("AAA", _bars(seed=1, n=3))  # stale legacy: 3 rows
    cache_feed.write_prices_consolidated({"AAA": _bars(seed=2, n=8)})  # current: 8 rows

    feed = DuckDBFeed()
    result = feed.get_eod_bars_bulk(["AAA"], date(2024, 1, 1), date(2024, 12, 31))
    assert len(result["AAA"]) == 8
