"""In-memory-only live Norgate DataFeed (no Parquet/DuckDB/local market-data store).

This is the replacement for the old DuckDB/Parquet cache path.  It implements the legacy
`DataFeed` protocol used by the vectorised research engine and live-target/risk helpers, but
all data is fetched from the NDU HTTP API per call/run into bounded in-process memory with a
short TTL and is discarded on restart.  Nothing in this module writes vendor data to disk.

Bars returned to the legacy engine use CAPITAL-adjusted OHLC as `close`/`open`/`high`/`low`
(so indicators are split-continuous), with raw `unadjusted_close`, `dividend` and
`split_ratio` alongside -- the convention the old engine expects.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from typing import Iterable

import pandas as pd

from app.core.config import settings
from app.data.norgate_feed import _translate_hard_exit
from app.data.norgate_live_source import NorgateLiveSource


def _to_legacy_bars(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = pd.DataFrame(index=pd.to_datetime(df.index).normalize())
    out.index.name = "Date"
    for col in ("open", "high", "low", "close"):
        adj = f"adj_{col}"
        out[col] = df[adj].astype(float) if adj in df.columns else df[col].astype(float)
    out["volume"] = df["volume"].astype(float) if "volume" in df.columns else 0.0
    if "turnover" in df.columns:
        out["turnover"] = pd.to_numeric(df["turnover"], errors="coerce").fillna(0.0)
    else:
        out["turnover"] = out["volume"] * df["close"].astype(float)
    out["unadjusted_close"] = df["close"].astype(float)
    out["dividend"] = (
        pd.to_numeric(df["dividend"], errors="coerce").fillna(0.0)
        if "dividend" in df.columns
        else 0.0
    )
    out["split_ratio"] = (
        pd.to_numeric(df["split_factor"], errors="coerce").fillna(1.0)
        if "split_factor" in df.columns
        else 1.0
    )
    if "open_interest" in df.columns:
        out["open_interest"] = df["open_interest"]
    return out


class NorgateLiveFeed:
    def __init__(
        self,
        source: NorgateLiveSource | None = None,
        *,
        max_workers: int | None = None,
        ttl_seconds: float = 600.0,
        max_cache_entries: int = 64,
    ):
        self.source = source or NorgateLiveSource(
            max_workers=max_workers or max(1, int(settings.norgate_max_workers))
        )
        self.ttl_seconds = ttl_seconds
        self.max_cache_entries = max_cache_entries
        self._lock = threading.RLock()
        self._bars_cache: dict[tuple[str, str, str], tuple[float, pd.DataFrame]] = {}
        self._membership_cache: dict[str, tuple[float, dict[date, set[str]]]] = {}
        self._sector_cache: dict[str, str] = {}

    # -- internal bounded caches (memory only) ---------------------------------------------
    def clear_memory(self) -> None:
        with self._lock:
            self._bars_cache.clear()
            self._membership_cache.clear()
            self._sector_cache.clear()

    def _cache_get_bars(self, key: tuple[str, str, str]) -> pd.DataFrame | None:
        with self._lock:
            entry = self._bars_cache.get(key)
            if entry is None:
                return None
            ts, df = entry
            if time.monotonic() - ts > self.ttl_seconds:
                self._bars_cache.pop(key, None)
                return None
            return df.copy()

    def _cache_put_bars(self, key: tuple[str, str, str], df: pd.DataFrame) -> None:
        with self._lock:
            if len(self._bars_cache) >= self.max_cache_entries:
                oldest = sorted(self._bars_cache.items(), key=lambda kv: kv[1][0])
                for k, _ in oldest[: max(1, self.max_cache_entries // 4)]:
                    self._bars_cache.pop(k, None)
            self._bars_cache[key] = (time.monotonic(), df.copy())

    # -- DataFeed protocol -----------------------------------------------------------------
    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        key = (symbol, start.isoformat(), end.isoformat())
        cached = self._cache_get_bars(key)
        if cached is not None:
            return cached
        try:
            raw = self.source.fetch_bars(symbol, start, end)
        except Exception:
            return pd.DataFrame()
        bars = _to_legacy_bars(raw)
        self._cache_put_bars(key, bars)
        return bars.copy()

    def get_eod_bars_bulk(
        self, symbols: list[str], start: date, end: date
    ) -> dict[str, pd.DataFrame]:
        symbols = list(dict.fromkeys(symbols))
        results: dict[str, pd.DataFrame] = {}
        missing: list[str] = []
        for sym in symbols:
            key = (sym, start.isoformat(), end.isoformat())
            cached = self._cache_get_bars(key)
            if cached is not None:
                results[sym] = cached
            else:
                missing.append(sym)
        if missing:
            raw_bulk = self.source.load_bars_bulk(missing, start, end)
            for sym in missing:
                bars = _to_legacy_bars(raw_bulk.get(sym, pd.DataFrame()))
                self._cache_put_bars((sym, start.isoformat(), end.isoformat()), bars)
                results[sym] = bars
        return results

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        return self.source.index_roster(index_symbol)

    def _membership_map(self, index_symbol: str) -> dict[date, set[str]]:
        with self._lock:
            entry = self._membership_cache.get(index_symbol)
            if entry is not None and time.monotonic() - entry[0] <= self.ttl_seconds:
                return entry[1]
        roster = self.source.index_roster(index_symbol)
        mapping = (
            self.source.load_index_membership(
                index_symbol, roster, date(1970, 1, 1), date.today()
            )
            if roster
            else {}
        )
        with self._lock:
            self._membership_cache[index_symbol] = (time.monotonic(), mapping)
        return mapping

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        mapping = self._membership_map(index_symbol)
        if not mapping:
            return []
        eligible = [d for d in mapping if d <= as_of]
        if not eligible:
            return []
        latest = max(eligible)
        return sorted(mapping[latest])

    def get_constituents_frame(self, index_symbol: str) -> pd.DataFrame | None:
        mapping = self._membership_map(index_symbol)
        if not mapping:
            return None
        dates = sorted(mapping)
        symbols = sorted({s for members in mapping.values() for s in members})
        data = {s: [s in mapping[d] for d in dates] for s in symbols}
        return pd.DataFrame(data, index=pd.DatetimeIndex(dates))

    # -- on-demand classifications (memory only) -------------------------------------------
    def get_sector_map(self, symbols: Iterable[str]) -> dict[str, str]:
        import norgatedata as nd

        wanted = list(dict.fromkeys(symbols))
        out: dict[str, str] = {}
        missing: list[str] = []
        with self._lock:
            for sym in wanted:
                if sym in self._sector_cache:
                    out[sym] = self._sector_cache[sym]
                else:
                    missing.append(sym)
        if not missing:
            return out

        def one(sym: str) -> tuple[str, str | None]:
            try:
                with _translate_hard_exit(f"classification for {sym}"):
                    return sym, nd.classification_at_level(sym, "GICS", "Name", 1)
            except Exception:
                return sym, None

        with ThreadPoolExecutor(max_workers=self.source.max_workers) as pool:
            futures = [pool.submit(one, s) for s in missing]
            for fut in as_completed(futures):
                sym, sector = fut.result()
                if sector:
                    out[sym] = sector
                    with self._lock:
                        self._sector_cache[sym] = sector
        return out


default_feed = NorgateLiveFeed()
