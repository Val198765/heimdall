"""ETL job: pull EOD bars + index membership from Norgate (via norgatedata, Windows-only)
and write them to the portable Parquet cache that the engine actually reads from (via
DuckDBFeed — see app/data/timeseries_db.py).

Run this on the Windows machine with the Norgate Data Updater running, once per close.
Everything downstream (backtests, live decisions, the Linux deployment) reads
app/data/cache/ and never touches norgatedata directly.

Incremental by default: a symbol already in the cache is only re-fetched from
(cached last date - --lookback-days) forward, not from scratch — the lookback re-pulls a
short trailing window to catch late corrections/dividend adjustments Norgate sometimes backfills
after the fact. A brand-new symbol gets its full available history (capped by whatever window
your Norgate plan actually serves — see the manifest's date range per symbol, not assumed to be
a fixed number of years). Pass --full to force a full re-fetch anyway.

Deficiency-only, never destructive: syncing never deletes a cached symbol or a membership
column just because the live Norgate call no longer returns it (delisted names, watchlist
changes) — old data is kept and new data is merged on top. "We used to know about it and
Norgate doesn't serve it anymore" is fine; the cache only ever grows.

Run with: .venv/Scripts/python scripts/sync_norgate_cache.py --help
"""

from __future__ import annotations

import argparse
import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone

import norgatedata
import pandas as pd

from app.core.atomic_store import write_text_atomic
from app.data.cache_feed import (
    CACHE_DIR,
    MEMBERSHIP_DIR,
    PRICES_DIR,
    read_prices_consolidated,
    read_sector_map,
    write_membership_cache,
    write_prices_consolidated,
    write_sector_map,
)
from app.data.norgate_feed import NorgateFeed

DEFAULT_START = "1970-01-01"
MANIFEST_PATH = CACHE_DIR / "manifest.json"
# Live progress snapshot for the Settings page -- the auto-sync status endpoint reads this
# while a sync is running ({status, phase, done, total, current, updated_at}). Best-effort:
# a progress write must never abort the sync, so every failure is swallowed.
PROGRESS_PATH = CACHE_DIR / ".sync_progress.json"

# Serializes progress snapshots so parallel workers don't interleave "done" counts.
_progress_lock = threading.Lock()


def write_progress(
    status: str,
    phase: str | None = None,
    done: int | None = None,
    total: int | None = None,
    current: str | None = None,
) -> None:
    try:
        with _progress_lock:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            write_text_atomic(
                PROGRESS_PATH,
                json.dumps(
                    {
                        "status": status,
                        "phase": phase,
                        "done": done,
                        "total": total,
                        "current": current,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    },
                    default=str,
                ),
            )
    except Exception:  # noqa: BLE001 - best-effort progress, never abort the sync
        pass

# The two Norgate databases that between them cover every US equity symbol Norgate has ever
# served — live and delisted. `norgatedata.database_symbols(name)` lists a database's full
# roster; see docs/DATA.md for what's in each Norgate database.
EQUITY_DATABASES = ["US Equities", "US Equities Delisted"]

# A curated set of the standard, well-known US equity index watchlists — deliberately not
# *every* Norgate watchlist (there are ~30 variants/supersets/sector-cuts of these) but broad
# enough to cover large/mid/small cap across NYSE and Nasdaq. See docs/DATA.md.
MAJOR_INDICES = [
    "Dow Jones Industrial Average",
    "S&P 100",
    "S&P 500",
    "S&P MidCap 400",
    "S&P SmallCap 600",
    "S&P Composite 1500",
    "Nasdaq 100",
    "Nasdaq Composite",
    "NYSE Composite",
    "Russell 1000",
    "Russell 2000",
    "Russell 3000",
]


def load_manifest() -> dict:
    if MANIFEST_PATH.exists():
        return json.loads(MANIFEST_PATH.read_text())
    return {"prices": {}, "membership": {}}


def save_manifest(manifest: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2, default=str))


def all_cached_price_symbols() -> list[str]:
    """Every symbol with cached price data, from whichever storage layout has it -- the
    consolidated file (current) union the older per-symbol-file layout (a symbol synced only
    before the consolidated file shipped and not touched since). Used when a caller wants "every
    symbol I already have," e.g. `--sync-classifications` with no explicit `--symbols`."""
    symbols: set[str] = {p.stem for p in PRICES_DIR.glob("*.parquet")}
    consolidated = read_prices_consolidated()
    if consolidated is not None and not consolidated.empty:
        symbols |= set(consolidated["symbol"].unique())
    return sorted(symbols)


def _load_existing_price(symbol: str, existing_by_symbol: dict[str, pd.DataFrame]) -> pd.DataFrame | None:
    """A symbol's currently-cached data, from the in-memory consolidated snapshot
    `sync_prices` loaded once up front -- falls back to the older one-file-per-symbol layout
    (`PRICES_DIR`) for a symbol that hasn't been touched since the consolidated file shipped,
    transparently migrating it into the consolidated write at the end of this run. Not disk I/O
    on the common path -- see `sync_prices`'s docstring for why that matters."""
    if symbol in existing_by_symbol:
        return existing_by_symbol[symbol]
    legacy_path = PRICES_DIR / f"{symbol}.parquet"
    if legacy_path.exists():
        try:
            return pd.read_parquet(legacy_path)
        except Exception:
            return None
    return None


def sync_symbol_price(
    feed: NorgateFeed,
    symbol: str,
    end: date,
    lookback_days: int,
    force_full: bool,
    existing_by_symbol: dict[str, pd.DataFrame],
) -> tuple[str, pd.DataFrame | None, dict | None]:
    """Returns (status, combined_dataframe_or_None, manifest_entry_or_None) -- status is one of
    'new', 'updated', 'up-to-date', 'no-data', 'error'. Does NOT write to disk itself (unlike the
    old per-symbol version) -- `sync_prices` collects every symbol's result and writes the whole
    consolidated cache once at the end, see its docstring for why. Does NOT mutate `manifest`
    either, for the same reason `sync_classifications` doesn't: this runs on a worker thread
    (see `sync_prices`'s ThreadPoolExecutor), and mutating a shared dict from multiple threads
    while the main thread concurrently `json.dumps`s it for a progress checkpoint (`record` ->
    `save_manifest`) raises "dictionary changed size during iteration". The caller applies the
    returned entry to `manifest` from the main thread instead."""
    existing = None if force_full else _load_existing_price(symbol, existing_by_symbol)

    if existing is not None and not existing.empty:
        cached_last = existing.index.max().date()
        start = (pd.Timestamp(cached_last) - pd.Timedelta(days=lookback_days)).date()
        if start > end:
            return "up-to-date", existing, None
    else:
        start = date.fromisoformat(DEFAULT_START)

    try:
        fresh = feed.get_eod_bars(symbol, start, end)
    except Exception as exc:  # noqa: BLE001 - record and move on, one bad symbol shouldn't abort the run
        return "error", None, {"last_error": str(exc)}

    if fresh.empty and existing is None:
        return "no-data", None, None

    if existing is not None and not fresh.empty:
        combined = pd.concat([existing, fresh])
        combined = combined[~combined.index.duplicated(keep="last")].sort_index()
    else:
        combined = fresh if existing is None else existing

    manifest_entry = {
        "first_date": str(combined.index.min().date()),
        "last_date": str(combined.index.max().date()),
        "rows": int(len(combined)),
        "synced_at": datetime.now(timezone.utc).isoformat(),
    }
    return ("new" if existing is None else "updated"), combined, manifest_entry


def sync_membership_incremental(
    index_symbol: str, watchlist: str, manifest: dict, parallel: int = 1
) -> pd.DataFrame:
    """Refreshes the full point-in-time membership matrix for one index. Membership data is
    small (one column per historical constituent), so this always re-derives it fully from the
    live `Current & Past` watchlist rather than doing a date-range diff — but it never *drops*
    a symbol/date the cache already had, even if the fresh watchlist call no longer includes it
    (delisted names still belong in point-in-time history). The per-symbol constituent pulls
    are independent HTTP calls, so `parallel > 1` fetches them concurrently (the `norgatedata`
    client is a thread-safe requests.Session)."""
    symbols = norgatedata.watchlist_symbols(watchlist)

    def fetch(symbol: str) -> tuple[str, pd.Series]:
        series = norgatedata.index_constituent_timeseries(
            symbol, index_symbol, format="pandas-dataframe"
        )["Index Constituent"]
        return symbol, series

    columns: dict[str, pd.Series] = {}
    if parallel > 1:
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            futures = [pool.submit(fetch, s) for s in symbols]
            for future in as_completed(futures):
                symbol, series = future.result()
                columns[symbol] = series
    else:
        for symbol in symbols:
            _, series = fetch(symbol)
            columns[symbol] = series
    fresh = pd.DataFrame(columns)

    path = MEMBERSHIP_DIR / f"{index_symbol}.parquet"
    if path.exists():
        existing = pd.read_parquet(path)
        combined_index = existing.index.union(fresh.index)
        combined_columns = existing.columns.union(fresh.columns)
        fresh_aligned = fresh.reindex(index=combined_index, columns=combined_columns)
        existing_aligned = existing.reindex(index=combined_index, columns=combined_columns)
        merged = fresh_aligned.combine_first(existing_aligned)
    else:
        merged = fresh

    write_membership_cache(index_symbol, merged)
    manifest["membership"][index_symbol] = {
        "symbol_count": int(len(merged.columns)),
        "first_date": str(merged.index.min().date()) if len(merged.index) else None,
        "last_date": str(merged.index.max().date()) if len(merged.index) else None,
        "synced_at": datetime.now(timezone.utc).isoformat(),
    }
    return merged


def sync_classifications(
    symbols: list[str], manifest: dict, progress_every: int, parallel: int = 1
) -> None:
    """GICS sector name per symbol (`norgatedata.classification_at_level`, scheme "GICS",
    level 1 = Sector -- see docs/DATA.md) -- confirmed available per Norgate's API but not
    synced anywhere until now. Refreshed rarely: sector membership changes are infrequent
    (an occasional GICS reclassification), so this always does a full re-fetch for the given
    symbols rather than an incremental/lookback window like prices. One bad symbol (delisted,
    no classification on file, transient API error) is recorded and skipped, same as
    `sync_symbol_price` -- never aborts the whole run. The HTTP pulls are independent, so
    `parallel > 1` fetches them concurrently; results are applied to `sector_map` in the
    main thread only (dict mutation is not thread-safe to interleave with json dumps)."""
    sector_map = read_sector_map()
    errors = 0
    total = len(symbols)
    write_progress("running", phase="classifications", done=0, total=total)

    def fetch(symbol: str) -> tuple[str, str | None, str | None]:
        try:
            sector = norgatedata.classification_at_level(symbol, "GICS", "Name", 1)
        except Exception as exc:  # noqa: BLE001 - one bad symbol shouldn't abort the run
            return symbol, None, str(exc)
        return symbol, sector, None

    done = 0
    if parallel > 1:
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            futures = [pool.submit(fetch, s) for s in symbols]
            for future in as_completed(futures):
                symbol, sector, error = future.result()
                if error is not None:
                    manifest.setdefault("classifications", {}).setdefault("errors", {})[symbol] = error
                    errors += 1
                elif sector:
                    sector_map[symbol] = sector
                done += 1
                if progress_every and done % progress_every == 0:
                    print(f"  ...{done}/{total} ({len(sector_map)} classified, {errors} errors)")
                    write_sector_map(sector_map)
                    write_progress("running", phase="classifications", done=done, total=total, current=symbol)
    else:
        for symbol in symbols:
            _, sector, error = fetch(symbol)
            if error is not None:
                manifest.setdefault("classifications", {}).setdefault("errors", {})[symbol] = error
                errors += 1
            elif sector:
                sector_map[symbol] = sector
            done += 1
            if progress_every and done % progress_every == 0:
                print(f"  ...{done}/{total} ({len(sector_map)} classified, {errors} errors)")
                write_sector_map(sector_map)
                write_progress("running", phase="classifications", done=done, total=total, current=symbol)

    write_sector_map(sector_map)
    manifest["classifications"] = manifest.get("classifications", {})
    manifest["classifications"].update(
        {
            "symbol_count": len(sector_map),
            "synced_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    print(f"  done: {len(sector_map)} symbols classified, {errors} errors")


def sync_prices(
    symbols: list[str],
    end: date,
    lookback_days: int,
    force_full: bool,
    manifest: dict,
    progress_every: int,
    parallel: int = 1,
) -> None:
    """The big one: every symbol is an independent HTTP pull, so `parallel > 1` (default 8, see
    main's --parallel) fetches them concurrently through a thread pool -- a ~Nx speedup on the
    first full sync (the `norgatedata` client is a thread-safe requests.Session).

    Unlike the fetch, the *write* is a single batched operation at the end, not one per symbol:
    every symbol's current data (from `PRICES_CONSOLIDATED_PATH`, or the older per-symbol-file
    layout for a symbol not yet migrated -- see `_load_existing_price`) is loaded into memory
    once up front, each worker thread only updates its own symbol's in-memory entry (each key is
    touched by exactly one thread, so no lock is needed there), and `write_prices_consolidated`
    writes the whole thing once after every worker finishes. This replaces what used to be
    ~16,000 individual small-file writes (as slow as the ~16,000 individual reads the read path
    fixed -- see docs/ENGINE_ISSUES.md §12) with one write, and removes per-symbol file reads
    from the incremental-start-date check entirely."""
    feed = NorgateFeed()
    counts: dict[str, int] = {}
    total = len(symbols)
    write_progress("running", phase="prices", done=0, total=total)

    existing_by_symbol: dict[str, pd.DataFrame] = {}
    if not force_full:
        consolidated = read_prices_consolidated()
        if consolidated is not None and not consolidated.empty:
            consolidated = consolidated.set_index("Date")
            for symbol, group in consolidated.groupby("symbol"):
                existing_by_symbol[symbol] = group.drop(columns=["symbol"]).sort_index()
    # Every symbol's latest known data, kept up to date as workers finish -- starts as a copy of
    # whatever was already cached (including symbols not in this run's `symbols` list) so the
    # final write never drops a symbol this run didn't touch.
    updated_by_symbol: dict[str, pd.DataFrame] = dict(existing_by_symbol)

    def work(symbol: str) -> tuple[str, str, pd.DataFrame | None, dict | None]:
        status, combined, manifest_entry = sync_symbol_price(
            feed, symbol, end, lookback_days, force_full, existing_by_symbol
        )
        return symbol, status, combined, manifest_entry

    def record(
        i: int, symbol: str, status: str, combined: pd.DataFrame | None, manifest_entry: dict | None
    ) -> None:
        if combined is not None:
            updated_by_symbol[symbol] = combined
        if manifest_entry is not None:
            if status == "error":
                manifest["prices"].setdefault(symbol, {})["last_error"] = manifest_entry["last_error"]
            else:
                manifest["prices"][symbol] = manifest_entry
        counts[status] = counts.get(status, 0) + 1
        if progress_every and i % progress_every == 0:
            print(f"  ...{i}/{len(symbols)} ({counts})")
            save_manifest(manifest)
            write_progress("running", phase="prices", done=i, total=total, current=symbol)

    if parallel > 1:
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            futures = {pool.submit(work, s): s for s in symbols}
            for i, future in enumerate(as_completed(futures), start=1):
                symbol, status, combined, manifest_entry = future.result()
                record(i, symbol, status, combined, manifest_entry)
    else:
        for i, symbol in enumerate(symbols, start=1):
            _, status, combined, manifest_entry = work(symbol)
            record(i, symbol, status, combined, manifest_entry)

    print(f"  writing consolidated cache ({len(updated_by_symbol)} symbols)...")
    write_prices_consolidated(updated_by_symbol)
    print(f"  done: {counts}")
    save_manifest(manifest)
    write_progress("running", phase="prices", done=total, total=total)


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync Norgate data into the local Parquet cache")
    parser.add_argument("--symbols", nargs="+", help="Explicit symbols to sync prices for")
    parser.add_argument(
        "--all-equities",
        action="store_true",
        help=f"Sync prices for every symbol in {EQUITY_DATABASES} (all live + delisted US equities)",
    )
    parser.add_argument("--watchlist", default=None, help="e.g. 'Dow Jones Industrial Average Current & Past'")
    parser.add_argument("--index", default=None, help="e.g. 'Dow Jones Industrial Average'")
    parser.add_argument(
        "--all-major-indices",
        action="store_true",
        help=f"Sync membership for the curated major-index list: {', '.join(MAJOR_INDICES)}",
    )
    parser.add_argument("--end", default=date.today().isoformat())
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=5,
        help="Re-fetch this many days before a symbol's cached last date, to catch late corrections",
    )
    parser.add_argument("--full", action="store_true", help="Force full re-fetch, ignoring what's already cached")
    parser.add_argument(
        "--sync-classifications",
        action="store_true",
        help=(
            "Sync GICS sector names (via norgatedata.classification_at_level) for --symbols, "
            "or for every symbol currently in the price cache if --symbols isn't given"
        ),
    )
    parser.add_argument("--progress-every", type=int, default=200)
    parser.add_argument(
        "--parallel",
        type=int,
        default=8,
        help=(
            "Concurrent symbol fetches (thread pool). 1 = fully sequential (old behavior). "
            "Default 8: NDU is a localhost HTTP API and the norgatedata client is a "
            "thread-safe requests.Session, so parallel pulls are ~Nx faster on the first "
            "full sync. Try 16 on a beefier machine."
        ),
    )
    args = parser.parse_args()

    end = date.fromisoformat(args.end)
    manifest = load_manifest()

    write_progress("running")  # clear any stale snapshot from a previous (possibly killed) run

    symbols_to_sync: list[str] = list(args.symbols or [])
    if args.all_equities:
        for db in EQUITY_DATABASES:
            db_symbols = norgatedata.database_symbols(db)
            print(f"{db}: {len(db_symbols)} symbols")
            symbols_to_sync.extend(db_symbols)
    symbols_to_sync = list(dict.fromkeys(symbols_to_sync))  # de-dupe, keep order

    if symbols_to_sync:
        print(f"Syncing prices for {len(symbols_to_sync)} symbols (lookback={args.lookback_days}d, full={args.full}, parallel={args.parallel})...")
        sync_prices(symbols_to_sync, end, args.lookback_days, args.full, manifest, args.progress_every, args.parallel)

    if args.watchlist and args.index:
        print(f"Syncing membership for {args.index}...")
        sync_membership_incremental(args.index, args.watchlist, manifest, args.parallel)
        save_manifest(manifest)

    if args.all_major_indices:
        total_indices = len(MAJOR_INDICES)
        for n, index_symbol in enumerate(MAJOR_INDICES, start=1):
            print(f"Syncing membership for {index_symbol}...")
            write_progress("running", phase="membership", done=n - 1, total=total_indices, current=index_symbol)
            frame = sync_membership_incremental(index_symbol, f"{index_symbol} Current & Past", manifest, args.parallel)
            print(f"  {index_symbol}: {len(frame.columns)} historical constituents cached")
            save_manifest(manifest)
            write_progress("running", phase="membership", done=n, total=total_indices, current=index_symbol)

    if args.sync_classifications:
        classification_symbols = list(args.symbols) if args.symbols else all_cached_price_symbols()
        print(f"Syncing GICS sector classifications for {len(classification_symbols)} symbols...")
        sync_classifications(classification_symbols, manifest, args.progress_every, args.parallel)
        save_manifest(manifest)

    save_manifest(manifest)
    write_progress("done")  # final snapshot; the status endpoint only surfaces progress while running


if __name__ == "__main__":
    main()
