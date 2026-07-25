"""ETL job: pull EOD bars + index membership from Norgate (via norgatedata, Windows-only)
and write them to the portable Parquet cache that the engine actually reads from.

Run this on the Windows machine with the Norgate Data Updater running, once per close.
Everything downstream (backtests, live decisions, the Linux deployment) reads app/data/cache/
via CachedFeed and never touches norgatedata directly.

Run with: .venv/Scripts/python scripts/sync_norgate_cache.py
"""

from __future__ import annotations

import argparse
from datetime import date

import norgatedata
import pandas as pd

from app.data.cache_feed import write_membership_cache, write_price_cache
from app.data.norgate_feed import NorgateFeed

DEFAULT_START = "1990-01-01"


def sync_prices(symbols: list[str], start: str, end: str) -> None:
    feed = NorgateFeed()
    for symbol in symbols:
        bars = feed.get_eod_bars(symbol, date.fromisoformat(start), date.fromisoformat(end))
        if bars.empty:
            print(f"  {symbol}: no data in range, skipped")
            continue
        write_price_cache(symbol, bars)
        print(f"  {symbol}: {len(bars)} bars cached")


def sync_membership(index_symbol: str, watchlist: str) -> None:
    symbols = norgatedata.watchlist_symbols(watchlist)
    columns = {}
    for symbol in symbols:
        series = norgatedata.index_constituent_timeseries(
            symbol, index_symbol, format="pandas-dataframe"
        )["Index Constituent"]
        columns[symbol] = series
    membership = pd.DataFrame(columns)
    write_membership_cache(index_symbol, membership)
    print(f"  {index_symbol}: membership cached for {len(symbols)} symbols")


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync Norgate data into the local Parquet cache")
    parser.add_argument("--symbols", nargs="+", default=["SPY"], help="Symbols to cache prices for")
    parser.add_argument("--watchlist", default=None, help="e.g. 'Dow Jones Industrial Average Current & Past'")
    parser.add_argument("--index", default=None, help="e.g. 'Dow Jones Industrial Average'")
    parser.add_argument("--start", default=DEFAULT_START)
    parser.add_argument("--end", default=date.today().isoformat())
    args = parser.parse_args()

    print(f"Syncing prices for {args.symbols}...")
    sync_prices(args.symbols, args.start, args.end)

    if args.watchlist and args.index:
        print(f"Syncing membership for {args.index}...")
        sync_membership(args.index, args.watchlist)


if __name__ == "__main__":
    main()
