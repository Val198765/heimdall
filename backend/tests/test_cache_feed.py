"""Coverage for cache_feed.py's consolidated price-cache read/write -- see
docs/ENGINE_ISSUES.md §12 for why this replaced the one-file-per-symbol layout."""

import numpy as np
import pandas as pd
import pytest

from app.data import cache_feed


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(cache_feed, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(cache_feed, "PRICES_CONSOLIDATED_PATH", tmp_path / "prices_all.parquet")
    monkeypatch.setattr(cache_feed, "PRICES_DIR", tmp_path / "prices")


def _bars(n: int = 5, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2024-01-01", periods=n, name="Date")
    return pd.DataFrame(
        {
            "open": rng.random(n), "high": rng.random(n), "low": rng.random(n),
            "close": rng.random(n), "volume": rng.random(n),
            "dividend": np.zeros(n), "split_ratio": np.ones(n),
        },
        index=idx,
    )


def test_read_prices_consolidated_returns_none_when_absent():
    assert cache_feed.read_prices_consolidated() is None


def test_write_then_read_round_trips_every_symbol():
    frames = {"AAA": _bars(seed=1), "BBB": _bars(seed=2)}
    cache_feed.write_prices_consolidated(frames)

    result = cache_feed.read_prices_consolidated()
    assert result is not None
    assert set(result["symbol"].unique()) == {"AAA", "BBB"}
    assert len(result) == 10  # 5 rows each

    aaa = result[result["symbol"] == "AAA"].set_index("Date").drop(columns=["symbol"])
    pd.testing.assert_frame_equal(
        aaa.sort_index(), frames["AAA"].sort_index(), check_dtype=False, check_names=False, check_freq=False
    )


def test_write_skips_empty_frames():
    frames = {"AAA": _bars(), "EMPTY": pd.DataFrame()}
    cache_feed.write_prices_consolidated(frames)
    result = cache_feed.read_prices_consolidated()
    assert set(result["symbol"].unique()) == {"AAA"}


def test_write_overwrites_previous_content_not_appends():
    cache_feed.write_prices_consolidated({"AAA": _bars(n=3, seed=1)})
    cache_feed.write_prices_consolidated({"AAA": _bars(n=7, seed=2)})
    result = cache_feed.read_prices_consolidated()
    assert len(result) == 7


def test_write_leaves_no_temp_file_behind():
    cache_feed.write_prices_consolidated({"AAA": _bars()})
    tmp_marker = cache_feed.PRICES_CONSOLIDATED_PATH.with_name(
        f"{cache_feed.PRICES_CONSOLIDATED_PATH.name}.tmp"
    )
    assert not tmp_marker.exists()
    assert cache_feed.PRICES_CONSOLIDATED_PATH.exists()


def test_write_prices_consolidated_with_no_symbols_produces_empty_frame():
    cache_feed.write_prices_consolidated({})
    result = cache_feed.read_prices_consolidated()
    assert result is not None
    assert result.empty


def test_legacy_write_price_cache_and_cached_feed_still_work():
    """The per-symbol writer/reader stay functional (used by test_symbol_validation.py's
    path-traversal coverage and as a manual debug path) even though the live read path no
    longer uses them."""
    bars = _bars()
    cache_feed.write_price_cache("AAA", bars)
    result = cache_feed.CachedFeed().get_eod_bars("AAA", bars.index.min().date(), bars.index.max().date())
    pd.testing.assert_frame_equal(
        result.sort_index(), bars.sort_index(), check_dtype=False, check_names=False, check_freq=False
    )
