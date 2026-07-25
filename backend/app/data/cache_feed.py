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

from datetime import date
from pathlib import Path

import pandas as pd

CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "cache"
PRICES_DIR = CACHE_DIR / "prices"
MEMBERSHIP_DIR = CACHE_DIR / "membership"


class CacheMissError(Exception):
    pass


class CachedFeed:
    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        path = PRICES_DIR / f"{symbol}.parquet"
        if not path.exists():
            raise CacheMissError(
                f"No cached data for {symbol}. Run scripts/sync_norgate_cache.py first."
            )
        df = pd.read_parquet(path)
        return df.loc[pd.Timestamp(start) : pd.Timestamp(end)]

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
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
        path = MEMBERSHIP_DIR / f"{index_symbol}.parquet"
        if not path.exists():
            raise CacheMissError(
                f"No cached membership for {index_symbol}. Run scripts/sync_norgate_cache.py first."
            )
        membership = pd.read_parquet(path)
        return list(membership.columns)


def write_price_cache(symbol: str, bars: pd.DataFrame) -> None:
    PRICES_DIR.mkdir(parents=True, exist_ok=True)
    bars.to_parquet(PRICES_DIR / f"{symbol}.parquet")


def write_membership_cache(index_symbol: str, membership: pd.DataFrame) -> None:
    MEMBERSHIP_DIR.mkdir(parents=True, exist_ok=True)
    membership.to_parquet(MEMBERSHIP_DIR / f"{index_symbol}.parquet")
