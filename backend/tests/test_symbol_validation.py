"""Path-traversal guards on symbol/index strings (audit §4.1 / Phase F #3).

User input reaches filenames via `PRICES_DIR / f"{symbol}.parquet"` and
`MEMBERSHIP_DIR / f"{index_symbol}.parquet"` -- a traversal-shaped symbol must be rejected
before any path is built, and legitimate Norgate tickers/index names must keep working.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from app.data import cache_feed, feed, timeseries_db
from app.data.symbol_validation import validate_index, validate_symbol


# ---------------------------------------------------------------------------
# Unit tests on the validators
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "",  # empty
        "..",  # parent dir
        "../evil",
        "..\\evil",
        "a/b",  # path separator
        "a\\b",
        "a b",  # spaces never valid in a ticker
        "A..B",  # double dot inside
        "a\x00b",  # control char
        "X" * 33,  # over length cap
    ],
)
def test_validate_symbol_rejects(bad: str):
    with pytest.raises(ValueError):
        validate_symbol(bad)


@pytest.mark.parametrize(
    "good",
    ["SPY", "AAPL", "BRK.B", "MFC.TO", "abc", "A1-B_2", "X", "MSFT123"],
)
def test_validate_symbol_accepts(good: str):
    assert validate_symbol(good) == good


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "..",
        "../x",
        "..\\x",
        "a/b",
        "a\\b",
        'a"b',  # Windows-reserved filename chars
        "a:b",
        "a?b",
        "a*b",
        "a<b",
        "a>b",
        "a|b",
        "x\x00y",
        "Y" * 121,  # over length cap
    ],
)
def test_validate_index_rejects(bad: str):
    with pytest.raises(ValueError):
        validate_index(bad)


@pytest.mark.parametrize(
    "good",
    [
        "S&P 500",
        "Dow Jones Industrial Average",
        "NYSE Composite",
        "Nasdaq 100",
        "Nasdaq Composite",
        "Russell 2000",
        "S&P Composite 1500",
        "TEST_INDEX",
        "SPX",
    ],
)
def test_validate_index_accepts(good: str):
    assert validate_index(good) == good


# ---------------------------------------------------------------------------
# Feed entry points reject traversal before touching the filesystem
# ---------------------------------------------------------------------------


def test_cached_feed_rejects_traversal_symbol(tmp_path, monkeypatch):
    monkeypatch.setattr(cache_feed, "PRICES_DIR", tmp_path / "prices")
    with pytest.raises(ValueError, match="Invalid symbol"):
        cache_feed.CachedFeed().get_eod_bars("../evil", date(2024, 1, 1), date(2024, 2, 1))


def test_cached_feed_rejects_traversal_index(tmp_path, monkeypatch):
    monkeypatch.setattr(cache_feed, "MEMBERSHIP_DIR", tmp_path / "membership")
    feed_ = cache_feed.CachedFeed()
    with pytest.raises(ValueError, match="Invalid index name"):
        feed_.get_universe_symbols("..\\..\\evil")
    with pytest.raises(ValueError, match="Invalid index name"):
        feed_.get_index_constituents("../evil", date(2024, 1, 1))


def test_cached_feed_valid_symbol_still_reads_cache(tmp_path, monkeypatch):
    prices_dir = tmp_path / "prices"
    prices_dir.mkdir()
    df = pd.DataFrame(
        {"open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0], "volume": [100]},
        index=pd.to_datetime(["2024-01-02"]),
    )
    df.to_parquet(prices_dir / "BRK.B.parquet")
    monkeypatch.setattr(cache_feed, "PRICES_DIR", prices_dir)
    out = cache_feed.CachedFeed().get_eod_bars("BRK.B", date(2024, 1, 1), date(2024, 2, 1))
    assert not out.empty


def test_cached_feed_write_paths_reject_traversal(tmp_path, monkeypatch):
    monkeypatch.setattr(cache_feed, "PRICES_DIR", tmp_path / "prices")
    monkeypatch.setattr(cache_feed, "MEMBERSHIP_DIR", tmp_path / "membership")
    df = pd.DataFrame({"close": [1.0]})
    with pytest.raises(ValueError):
        cache_feed.write_price_cache("../evil", df)
    with pytest.raises(ValueError):
        cache_feed.write_membership_cache("..\\evil", df)


def test_duckdb_feed_bulk_rejects_traversal(tmp_path, monkeypatch):
    monkeypatch.setattr(timeseries_db, "PRICES_DIR", tmp_path / "prices")
    with pytest.raises(ValueError, match="Invalid symbol"):
        timeseries_db.DuckDBFeed().get_eod_bars_bulk(
            ["SPY", "../evil"], date(2024, 1, 1), date(2024, 2, 1)
        )


def test_duckdb_feed_membership_rejects_traversal(tmp_path, monkeypatch):
    monkeypatch.setattr(timeseries_db, "MEMBERSHIP_DIR", tmp_path / "membership")
    with pytest.raises(ValueError, match="Invalid index name"):
        timeseries_db.DuckDBFeed().get_constituents_frame("../evil")


def test_composite_feed_rejects_before_fallback():
    """CompositeFeed validates at its entry points so the live Norgate fallback leg never
    receives an unvalidated symbol either."""

    class Boom:
        def get_eod_bars(self, symbol, start, end):
            raise AssertionError(f"fallback reached with {symbol!r}")

        def get_index_constituents(self, index_symbol, as_of):
            raise AssertionError(f"fallback reached with {index_symbol!r}")

        def get_universe_symbols(self, index_symbol):
            raise AssertionError(f"fallback reached with {index_symbol!r}")

    comp = feed.CompositeFeed(primary=object(), fallback=Boom())
    with pytest.raises(ValueError, match="Invalid symbol"):
        comp.get_eod_bars("../evil", date(2024, 1, 1), date(2024, 2, 1))
    with pytest.raises(ValueError, match="Invalid symbol"):
        comp.get_eod_bars_bulk(["../evil"], date(2024, 1, 1), date(2024, 2, 1))
    with pytest.raises(ValueError, match="Invalid index name"):
        comp.get_universe_symbols("..\\evil")
    with pytest.raises(ValueError, match="Invalid index name"):
        comp.get_index_constituents("../evil", date(2024, 1, 1))
