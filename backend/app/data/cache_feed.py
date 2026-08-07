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
from datetime import date
from pathlib import Path

import pandas as pd

from app.core.file_cache import memoized_file
from app.data.symbol_validation import validate_index, validate_symbol

CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "cache"
PRICES_DIR = CACHE_DIR / "prices"
MEMBERSHIP_DIR = CACHE_DIR / "membership"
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
