"""DuckDB-backed query layer over the Parquet cache — the "mini time-series database" for
Norgate data.

This is a query engine on top of the *same* on-disk format `cache_feed.py` already writes
(`backend/data/cache/{prices,membership}/*.parquet`), not a new storage format or a migration.
DuckDB queries Parquet files directly (`read_parquet`), so a request for many symbols becomes
one SQL scan instead of N Python-level file opens — see ARCHITECTURE.md's dynamic-universe
performance caveat and ROADMAP.md section C/D for why that matters: `BacktestEngine.run`
opening one file per symbol per backtest, and `CachedFeed.get_index_constituents` re-reading
the whole membership file from disk on every single trading day, are the two biggest
mechanical sources of backtest slowness on real-size universes.

`DuckDBFeed` implements the same `DataFeed` protocol as `CachedFeed` (drop-in replacement as
the cache-first leg of `CompositeFeed`) plus the optional bulk extensions
(`get_eod_bars_bulk`, `get_constituents_frame`) that `feed.py` looks for.
"""

from __future__ import annotations

from datetime import date

import duckdb
import pandas as pd

from app.core.file_cache import memoized_file
from app.data.cache_feed import CacheMissError, MEMBERSHIP_DIR, PRICES_CONSOLIDATED_PATH, PRICES_DIR
from app.data.symbol_validation import validate_index, validate_symbol


class DuckDBFeed:
    def __init__(self) -> None:
        # `default_feed.py` constructs exactly one of these for the whole app's lifetime, so a
        # single long-lived connection (instead of `duckdb.connect()`/`.close()` on every bulk
        # fetch) avoids paying DuckDB's database-open overhead on every single call. `.cursor()`
        # hands out a lightweight, independent handle onto the same connection per query — the
        # documented way to let concurrent requests share one DuckDB connection safely.
        self._con = duckdb.connect()

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        bulk = self.get_eod_bars_bulk([symbol], start, end)
        df = bulk.get(symbol)
        if df is None:
            raise CacheMissError(
                f"No cached data for {symbol}. Run scripts/sync_norgate_cache.py first."
            )
        return df

    def get_eod_bars_bulk(self, symbols: list[str], start: date, end: date) -> dict[str, pd.DataFrame]:
        """One DuckDB scan across every requested symbol's cached data, instead of one
        pandas.read_parquet call per symbol. Symbols with no cached data are silently omitted
        (caller/CompositeFeed treats a missing key as a cache miss to fall back on).

        Prefers `PRICES_CONSOLIDATED_PATH` (one file, every symbol -- see its docstring in
        cache_feed.py for why: through the Docker bind mount this app is actually deployed
        behind, opening hundreds of small per-symbol files cost milliseconds *each*, dominating
        real backtest wall time regardless of query speed). Falls back to the older one-
        file-per-symbol layout when the consolidated file doesn't exist yet -- a cache that
        hasn't been re-synced since this shipped still works, just at the old speed, rather than
        breaking outright."""
        unique_symbols = list(dict.fromkeys(symbols))
        unique_symbols = [validate_symbol(s) for s in unique_symbols]
        if not unique_symbols:
            return {}

        if PRICES_CONSOLIDATED_PATH.exists():
            cur = self._con.cursor()
            # Which of the requested symbols are cached *at all* -- separate from the date-range
            # filter below, so a symbol with cached data entirely outside [start, end] still
            # gets an empty-DataFrame entry (present key) rather than being indistinguishable
            # from a symbol that was never cached (missing key -> `get_eod_bars`'s
            # CacheMissError). Cheap: DuckDB only has to scan the `symbol` column for this.
            present = set(
                cur.execute(
                    'select distinct symbol from read_parquet(?) where symbol in (select unnest(?::varchar[]))',
                    [str(PRICES_CONSOLIDATED_PATH), unique_symbols],
                ).df()["symbol"]
            )
            if not present:
                return {}

            frame = cur.execute(
                """
                select *
                from read_parquet(?)
                where "Date" >= ? and "Date" <= ? and symbol in (select unnest(?::varchar[]))
                order by "symbol", "Date"
                """,
                [str(PRICES_CONSOLIDATED_PATH), pd.Timestamp(start), pd.Timestamp(end), unique_symbols],
            ).df()

            result: dict[str, pd.DataFrame] = {}
            if not frame.empty:
                frame = frame.set_index("Date")
                for symbol, group in frame.groupby("symbol"):
                    result[symbol] = group.drop(columns=["symbol"]).sort_index()
            for s in present:
                result.setdefault(s, pd.DataFrame())
            return result

        paths = {s: PRICES_DIR / f"{s}.parquet" for s in unique_symbols}
        existing = {s: p for s, p in paths.items() if p.exists()}
        if not existing:
            return {}

        frame = self._con.cursor().execute(
            """
            select *
            from read_parquet(?, filename = true, union_by_name = true)
            where "Date" >= ? and "Date" <= ?
            order by "Date"
            """,
            [[str(p) for p in existing.values()], pd.Timestamp(start), pd.Timestamp(end)],
        ).df()

        if frame.empty:
            return {s: pd.DataFrame() for s in existing}

        path_to_symbol = {str(p): s for s, p in existing.items()}
        frame["symbol"] = frame["filename"].map(path_to_symbol)
        frame = frame.drop(columns=["filename"]).set_index("Date")

        result: dict[str, pd.DataFrame] = {}
        for symbol, group in frame.groupby("symbol"):
            result[symbol] = group.drop(columns=["symbol"]).sort_index()
        for s in existing:
            result.setdefault(s, pd.DataFrame())
        return result

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        frame = self.get_constituents_frame(index_symbol)
        if frame is None:
            raise CacheMissError(
                f"No cached membership for {index_symbol}. Run scripts/sync_norgate_cache.py first."
            )
        as_of_ts = pd.Timestamp(as_of)
        if as_of_ts not in frame.index:
            return []
        row = frame.loc[as_of_ts]
        return [symbol for symbol, is_member in row.items() if is_member == 1]

    def get_constituents_frame(self, index_symbol: str) -> pd.DataFrame | None:
        """The full date x symbol membership matrix, read once. `BacktestEngine.run` uses this
        to slice locally per day instead of re-hitting the feed (and re-reading the Parquet
        file from disk) on every single trading day of a dynamic-universe backtest."""
        index_symbol = validate_index(index_symbol)
        path = MEMBERSHIP_DIR / f"{index_symbol}.parquet"
        return memoized_file(path, lambda: self._read_membership(path))

    @staticmethod
    def _read_membership(path) -> pd.DataFrame | None:
        """Read + parse one membership parquet -- memoized by `get_constituents_frame` keyed on
        the file's mtime/size, so re-reading it per request (or per backtest day) becomes one
        cached lookup instead of a disk read+parse."""
        if not path.exists():
            return None
        return pd.read_parquet(path)

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        frame = self.get_constituents_frame(index_symbol)
        if frame is None:
            raise CacheMissError(
                f"No cached membership for {index_symbol}. Run scripts/sync_norgate_cache.py first."
            )
        return list(frame.columns)
