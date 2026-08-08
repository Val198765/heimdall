"""Local Parquet cache, implementing the same DataFeed protocol as NorgateFeed.

Why this exists: the Norgate Data Updater (and therefore `norgatedata`) only runs on
Windows, and repeated calls to it are IPC round-trips. Neither is acceptable for a fast
backtest loop or for a deployment that isn't Windows-only. The split:

  - Acquisition (Windows-only): scripts/sync_norgate_cache.py pulls via NorgateFeed and
    writes Parquet files here.
  - Consumption (portable, fast): CachedFeed reads those Parquet files. This is what the
    backtest/live engine should actually be pointed at day to day.

Sync this cache on a schedule that matches your rebalance timing (once after the close is
enough, since Norgate is EOD-only anyway).
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

import pandas as pd

from app.core.file_cache import memoized_file
from app.data.symbol_validation import validate_index, validate_symbol

CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "cache"
PRICES_DIR = CACHE_DIR / "prices"
MEMBERSHIP_DIR = CACHE_DIR / "membership"
# One consolidated file for every symbol's price history, instead of `PRICES_DIR`'s one-file-
# per-symbol layout (16,000+ files in practice) -- see docs/ENGINE_ISSUES.md §12. Through a
# Docker bind mount (the deployed configuration -- see docker-compose.yml), each per-symbol file
# open measured ~6.5ms (a native filesystem does this in low microseconds), so a 500-symbol bulk
# read paid seconds of pure file-open overhead regardless of how fast the actual query was. One
# file pays that tax once. `sync_norgate_cache.py` writes this; `PRICES_DIR` is kept as a
# fallback read path for a cache that hasn't been re-synced since this shipped (see
# `read_prices_consolidated`/`DuckDBFeed.get_eod_bars_bulk`) and by `write_price_cache`/
# `CachedFeed` below, neither on the live read path anymore but kept for
# `tests/test_symbol_validation.py`'s path-traversal coverage and as a manual debug entry point.
PRICES_CONSOLIDATED_PATH = CACHE_DIR / "prices_all.parquet"
CLASSIFICATIONS_DIR = CACHE_DIR / "classifications"
# One JSON dict (symbol -> GICS sector name) rather than one file per symbol as originally
# scoped -- sector classifications change rarely (see sync_norgate_cache.py) and a single file
# is one read instead of thousands of tiny file opens for the attribution endpoint.
SECTORS_PATH = CLASSIFICATIONS_DIR / "sectors.json"


class CacheMissError(Exception):
    pass


class CachedFeed:
    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        symbol = validate_symbol(symbol)
        path = PRICES_DIR / f"{symbol}.parquet"
        if not path.exists():
            raise CacheMissError(
                f"No cached data for {symbol}. Run scripts/sync_norgate_cache.py first."
            )
        df = pd.read_parquet(path)
        return df.loc[pd.Timestamp(start) : pd.Timestamp(end)]

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        index_symbol = validate_index(index_symbol)
        path = MEMBERSHIP_DIR / f"{index_symbol}.parquet"
        if not path.exists():
            raise CacheMissError(
                f"No cached membership for {index_symbol}. Run scripts/sync_norgate_cache.py first."
            )
        membership = pd.read_parquet(path)
        as_of_ts = pd.Timestamp(as_of)
        if as_of_ts not in membership.index:
            return []
        row = membership.loc[as_of_ts]
        return [symbol for symbol, is_member in row.items() if is_member == 1]

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        index_symbol = validate_index(index_symbol)
        path = MEMBERSHIP_DIR / f"{index_symbol}.parquet"
        if not path.exists():
            raise CacheMissError(
                f"No cached membership for {index_symbol}. Run scripts/sync_norgate_cache.py first."
            )
        membership = pd.read_parquet(path)
        return list(membership.columns)


def write_price_cache(symbol: str, bars: pd.DataFrame) -> None:
    symbol = validate_symbol(symbol)
    PRICES_DIR.mkdir(parents=True, exist_ok=True)
    bars.to_parquet(PRICES_DIR / f"{symbol}.parquet")


def read_prices_consolidated() -> pd.DataFrame | None:
    """The whole consolidated price cache (every symbol, one `symbol` column, `Date` as a plain
    column not the index -- see `PRICES_CONSOLIDATED_PATH`). `None` if it doesn't exist yet
    (a cache that predates this and hasn't been re-synced or migrated -- callers fall back to
    the per-symbol-file path in that case, same data, just the slower read)."""
    if not PRICES_CONSOLIDATED_PATH.exists():
        return None
    return pd.read_parquet(PRICES_CONSOLIDATED_PATH)


def write_prices_consolidated(frames: dict[str, pd.DataFrame]) -> None:
    """Writes every symbol's price history into the one consolidated file, replacing whatever
    was there before -- `frames` must be the *complete* set (old + newly-fetched, already
    merged), not just what changed this sync, since this always overwrites the whole file rather
    than appending (Parquet has no efficient in-place row update). `sync_norgate_cache.py` is
    the only caller and always passes the complete in-memory picture -- see its module docstring
    for why keeping this a single-writer batch operation (one write per sync run, not one per
    symbol) also removes ~16,000 individual small-file writes, not just reads.

    Atomic (temp file + `os.replace`, same pattern as `core/atomic_store.py`): a reader (a live
    backend serving requests concurrently with a sync) always sees either the complete old file
    or the complete new one, never a torn write -- unlike the per-symbol-file layout, where a
    reader mid-write only ever affected the one file being written, here every symbol lives in
    the same file, so a torn write would have corrupted the whole cache instead of one symbol."""
    parts = [df.assign(symbol=symbol) for symbol, df in frames.items() if not df.empty]
    combined = (
        pd.concat(parts).rename_axis("Date").reset_index().sort_values(["symbol", "Date"])
        if parts
        else pd.DataFrame(columns=["symbol", "Date"])
    )
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = PRICES_CONSOLIDATED_PATH.with_name(f"{PRICES_CONSOLIDATED_PATH.name}.tmp")
    combined.to_parquet(tmp_path, index=False)
    os.replace(tmp_path, PRICES_CONSOLIDATED_PATH)


def write_membership_cache(index_symbol: str, membership: pd.DataFrame) -> None:
    index_symbol = validate_index(index_symbol)
    MEMBERSHIP_DIR.mkdir(parents=True, exist_ok=True)
    membership.to_parquet(MEMBERSHIP_DIR / f"{index_symbol}.parquet")


def _read_sector_map_impl() -> dict[str, str]:
    """Read + parse the sector JSON -- memoized by `read_sector_map` (re-reads only when the
    file changes, i.e. after a re-sync of classifications)."""
    if not SECTORS_PATH.exists():
        return {}
    return json.loads(SECTORS_PATH.read_text())


def read_sector_map() -> dict[str, str]:
    """symbol -> GICS sector name, or `{}` if `--sync-classifications` hasn't been run yet --
    callers (attribution) should treat that the same way `risk_free_rates.py` treats an unsynced
    rate series: a graceful fallback, not an error."""
    return memoized_file(SECTORS_PATH, _read_sector_map_impl)


def write_sector_map(sector_map: dict[str, str]) -> None:
    CLASSIFICATIONS_DIR.mkdir(parents=True, exist_ok=True)
    SECTORS_PATH.write_text(json.dumps(sector_map, indent=2, sort_keys=True))
