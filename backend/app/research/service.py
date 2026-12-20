"""Research data service backed by Norgate live NDU calls.

No vendor market data is written to disk.  A small in-process, time-bounded in-memory index of
symbol names/watchlists/membership frames is kept only to make interactive search fast; it is
dropped on restart and can be refreshed at any time.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

from app.core.config import settings
from app.data.norgate_feed import _translate_hard_exit
from app.data.norgate_live_source import NorgateLiveSource

_PREFERRED_DB_ORDER = [
    "CA Equities",
    "CA Equities Delisted",
    "US Equities",
    "US Equities Delisted",
    "Futures",
    "Continuous Futures",
    "Forex Spot",
    "CA Indices",
    "US Indices",
    "World Indices",
    "Economic",
]


def _clean(value: Any) -> Any:
    """Convert numpy/NaN/Timestamp values to JSON-friendly Python primitives."""
    if value is None:
        return None
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        if pd.isna(value) or not np.isfinite(value):
            return None
        return float(value)
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    return value


def _asset_class_from_db(db: str) -> str:
    low = db.lower()
    if "future" in low:
        return "future"
    if "forex" in low:
        return "fx"
    if "economic" in low:
        return "economic"
    if "indices" in low:
        return "index"
    return "equity"


class ResearchService:
    def __init__(self, source: NorgateLiveSource | None = None, *, ttl_seconds: float = 1800.0):
        self.source = source or NorgateLiveSource(
            max_workers=max(1, int(settings.norgate_max_workers))
        )
        self.ttl_seconds = ttl_seconds
        self._lock = threading.RLock()
        self._catalog: list[dict[str, Any]] | None = None
        self._catalog_at = 0.0
        self._watchlists: list[str] | None = None
        self._watchlists_at = 0.0
        self._membership_frames: dict[tuple[str, str, str], tuple[float, pd.DataFrame]] = {}

    # -- catalog / search ------------------------------------------------------------------
    def _catalog_entries(self) -> list[dict[str, Any]]:
        with self._lock:
            now = time.monotonic()
            if self._catalog is not None and now - self._catalog_at < self.ttl_seconds:
                return self._catalog
            import norgatedata as nd

            try:
                available = list(nd.databases() or [])
            except Exception:
                available = []
            ordered = [d for d in _PREFERRED_DB_ORDER if d in available] + [
                d for d in available if d not in _PREFERRED_DB_ORDER
            ]
            entries: list[dict[str, Any]] = []
            for db in ordered:
                try:
                    rows = nd.database(db)
                except Exception:
                    rows = []
                if not rows:
                    continue
                asset_class = _asset_class_from_db(db)
                delisted = "delisted" in db.lower()
                for row in rows:
                    symbol = str(row.get("symbol") or "").strip()
                    if not symbol:
                        continue
                    entries.append(
                        {
                            "symbol": symbol,
                            "name": str(row.get("securityname") or ""),
                            "database": db,
                            "asset_class": asset_class,
                            "delisted": delisted,
                        }
                    )
            self._catalog = entries
            self._catalog_at = now
            return entries

    def _all_watchlists(self) -> list[str]:
        with self._lock:
            now = time.monotonic()
            if self._watchlists is not None and now - self._watchlists_at < self.ttl_seconds:
                return self._watchlists
            import norgatedata as nd

            try:
                wl = list(nd.watchlists() or [])
            except Exception:
                wl = []
            self._watchlists = wl
            self._watchlists_at = now
            return wl

    def list_indices(self) -> list[str]:
        names: set[str] = set()
        suffix = " Current & Past"
        for w in self._all_watchlists():
            names.add(w[: -len(suffix)] if w.endswith(suffix) else w)
        return sorted(names)

    def search(self, query: str, limit: int = 30) -> dict[str, Any]:
        q = (query or "").strip().lower()
        limit = max(1, min(int(limit), 100))
        indices = self.list_indices()
        matched_indices = [
            {"name": name, "kind": "index"}
            for name in indices
            if not q or q in name.lower()
        ][:limit]
        if not q:
            return {"securities": [], "indices": matched_indices}
        scored: list[tuple[int, tuple[int, str, str], dict[str, Any]]] = []
        for entry in self._catalog_entries():
            sym = entry["symbol"].lower()
            name = (entry["name"] or "").lower()
            if q in sym:
                if sym == q:
                    score = 0
                elif sym.startswith(q):
                    score = 1
                else:
                    score = 2
            elif q in name:
                score = 3 if name.startswith(q) else 4
            else:
                continue
            # Prefer live over delisted when otherwise equal, and shorter symbols first.
            tie = (1 if entry["delisted"] else 0, sym, entry["database"])
            scored.append((score, tie, entry))
        scored.sort(key=lambda item: (item[0], item[1]))
        securities = [item[2] for item in scored[:limit]]
        return {"securities": securities, "indices": matched_indices[:limit]}

    def catalog_name_map(self, symbols: list[str] | None = None) -> dict[str, str]:
        """Lookup names from the cached catalog if it has already been built; empty otherwise."""
        with self._lock:
            if self._catalog is None:
                return {}
            wanted = set(symbols) if symbols is not None else None
            return {
                e["symbol"]: e["name"]
                for e in self._catalog
                if wanted is None or e["symbol"] in wanted
            }

    # -- symbol snapshot -------------------------------------------------------------------
    def symbol_snapshot(
        self,
        symbol: str,
        *,
        start: date | None = None,
        end: date | None = None,
        bars_limit: int = 320,
    ) -> dict[str, Any]:
        symbol = symbol.strip()
        if not symbol:
            raise ValueError("symbol is required")
        end = end or date.today()
        start = start or (end - timedelta(days=760))
        bars = self.source.fetch_bars(symbol, start, end)
        if bars is None or bars.empty:
            raise KeyError(f"No Norgate price history for {symbol!r} in {start}..{end}")
        inst = self.source.fetch_instrument(symbol)
        df = bars.sort_index()
        raw_close = pd.to_numeric(df["close"], errors="coerce").astype(float)
        if "adj_close" in df.columns and df["adj_close"].notna().any():
            adj_close = pd.to_numeric(df["adj_close"], errors="coerce").astype(float).fillna(raw_close)
        else:
            adj_close = raw_close
        vol = pd.to_numeric(df.get("volume", pd.Series(0.0, index=df.index)), errors="coerce").fillna(0.0).astype(float)
        ret = adj_close.pct_change()

        def perf(n: int) -> float | None:
            if len(adj_close) <= n:
                return None
            base = float(adj_close.iloc[-n - 1])
            if base == 0:
                return None
            return float(adj_close.iloc[-1] / base - 1.0)

        dividends = []
        if "dividend" in df.columns:
            div_rows = df[pd.to_numeric(df["dividend"], errors="coerce").fillna(0.0) > 0]
            for ts, row in div_rows.tail(20).iterrows():
                dividends.append({"date": ts.date().isoformat(), "amount": float(row["dividend"])})

        chart_df = df.tail(max(2, int(bars_limit)))
        recent_cols = ["open", "high", "low", "close", "adj_close", "volume", "dividend", "split_factor"]
        recent = []
        for ts, row in df.tail(60).iterrows():
            item: dict[str, Any] = {"date": ts.date().isoformat()}
            for col in recent_cols:
                if col in df.columns:
                    item[col] = _clean(row[col])
            recent.append(item)
        split_events = []
        if "split_factor" in df.columns:
            sp = df[pd.to_numeric(df["split_factor"], errors="coerce").fillna(1.0) != 1.0]
            for ts, row in sp.iterrows():
                split_events.append({"date": ts.date().isoformat(), "factor": float(row["split_factor"])})

        summary = {
            "last_price": float(raw_close.iloc[-1]),
            "last_adj_close": float(adj_close.iloc[-1]),
            "last_date": df.index[-1].date().isoformat(),
            "currency": inst.currency,
            "change_1d": perf(1),
            "return_30d": perf(21),
            "return_252d": perf(252),
            "annualized_vol_60d": _clean(ret.tail(60).std() * np.sqrt(252)),
            "avg_volume_30d": _clean(vol.tail(30).mean()),
            "high_52w": _clean(adj_close.tail(252).max()),
            "low_52w": _clean(adj_close.tail(252).min()),
            "dividend_count": len(dividends),
            "last_dividend": dividends[-1]["amount"] if dividends else None,
            "rows": int(len(df)),
            "first_date": df.index[0].date().isoformat(),
            "last_bar_date": df.index[-1].date().isoformat(),
        }
        return {
            "symbol": symbol,
            "name": inst.name,
            "asset_class": inst.asset_class.value,
            "currency": inst.currency,
            "exchange": inst.exchange,
            "domicile": inst.domicile,
            "is_continuous": bool(inst.is_continuous),
            "point_value": float(inst.point_value),
            "tick_size": float(inst.tick_size),
            "initial_margin": float(inst.initial_margin),
            "summary": summary,
            "chart": {
                "dates": [ts.date().isoformat() for ts in chart_df.index],
                "close": [_clean(v) for v in raw_close.reindex(chart_df.index).tolist()],
                "adj_close": [_clean(v) for v in adj_close.reindex(chart_df.index).tolist()],
                "volume": [_clean(v) for v in vol.reindex(chart_df.index).tolist()],
            },
            "recent_bars": recent,
            "dividends": dividends,
            "splits": split_events,
        }

    # -- index membership ------------------------------------------------------------------
    def _membership_frame(
        self, index_name: str, roster: list[str], start: date, end: date
    ) -> pd.DataFrame:
        key = (index_name, start.isoformat(), end.isoformat())
        now = time.monotonic()
        with self._lock:
            cached = self._membership_frames.get(key)
            if cached is not None and now - cached[0] < min(self.ttl_seconds, 300.0):
                return cached[1]
        import norgatedata as nd

        def one(sym: str) -> pd.DataFrame | None:
            try:
                with _translate_hard_exit(f"fetching {index_name} membership for {sym}"):
                    m = nd.index_constituent_timeseries(
                        sym,
                        index_name,
                        start_date=start.isoformat(),
                        end_date=end.isoformat(),
                        timeseriesformat="pandas-dataframe",
                    )
            except Exception:
                return None
            if m is None or len(m) == 0:
                return None
            m = m.copy()
            m.index = pd.to_datetime(m.index).normalize()
            col = "Index Constituent" if "Index Constituent" in m.columns else m.columns[0]
            return (pd.to_numeric(m[col], errors="coerce").fillna(0) == 1).rename(sym)

        frames: list[pd.DataFrame] = []
        if roster:
            with ThreadPoolExecutor(max_workers=self.source.max_workers) as pool:
                futures = {pool.submit(one, sym): sym for sym in roster}
                for fut in as_completed(futures):
                    try:
                        res = fut.result()
                    except Exception:
                        res = None
                    if res is not None:
                        frames.append(res.to_frame())
        matrix = (
            pd.concat(frames, axis=1).fillna(False).astype(bool)
            if frames
            else pd.DataFrame(columns=roster, dtype=bool)
        )
        with self._lock:
            self._membership_frames[key] = (now, matrix)
            # Keep the in-memory membership cache bounded.
            if len(self._membership_frames) > 32:
                oldest = sorted(self._membership_frames.items(), key=lambda kv: kv[1][0])[:8]
                for k, _ in oldest:
                    self._membership_frames.pop(k, None)
        return matrix

    def index_details(
        self,
        index_name: str,
        *,
        as_of: date | None = None,
        start: date | None = None,
        end: date | None = None,
        include_changes: bool = True,
        as_of_limit: date | None = None,
    ) -> dict[str, Any]:
        # Project data cap (building / frozen before OOS): clamp/default every point-in-time
        # lookup so the explorer/notebook can never observe future/current constituents or
        # membership changes beyond the project's Validation-end data limit.
        if as_of_limit is not None:
            if as_of is None:
                as_of = end if (end is not None and end <= as_of_limit) else as_of_limit
            elif as_of > as_of_limit:
                as_of = as_of_limit
            if start is not None and start > as_of_limit:
                start = as_of_limit
            if end is not None and end > as_of_limit:
                end = as_of_limit
        index_name = index_name.strip()
        valid = self.list_indices()
        if index_name not in valid:
            # tolerate case differences
            match = next((v for v in valid if v.lower() == index_name.lower()), None)
            if match is None:
                raise KeyError(f"Unknown index/watchlist {index_name!r}")
            index_name = match
        import norgatedata as nd

        name_map: dict[str, str] = {}
        current_rows: list[dict[str, str]] = []
        try:
            wl_rows = nd.watchlist(index_name) or []
            for row in wl_rows:
                sym = str(row.get("symbol") or "").strip()
                if not sym or sym[0] in "$#%&":
                    continue
                current_rows.append({"symbol": sym, "name": str(row.get("securityname") or "")})
                name_map[sym] = str(row.get("securityname") or "")
        except Exception:
            try:
                for sym in nd.watchlist_symbols(index_name) or []:
                    if sym and sym[0] not in "$#%&":
                        current_rows.append({"symbol": sym, "name": ""})
            except Exception:
                current_rows = []
        current_rows.sort(key=lambda r: r["symbol"])

        roster = self.source.index_roster(index_name)
        if not roster:
            roster = [r["symbol"] for r in current_rows]

        members = current_rows
        actual_as_of: str | None = None
        if as_of is not None:
            frame = self._membership_frame(
                index_name, roster, as_of - timedelta(days=10), as_of
            )
            if frame is None or frame.empty:
                members = []
                actual_as_of = as_of.isoformat()
            else:
                idx = pd.to_datetime(frame.index).normalize()
                upto = frame.loc[idx <= pd.Timestamp(as_of)]
                if upto.empty:
                    members = []
                    actual_as_of = as_of.isoformat()
                else:
                    row = upto.iloc[-1]
                    prefix_names = self.catalog_name_map()
                    members = [
                        {"symbol": sym, "name": name_map.get(sym) or prefix_names.get(sym, "")}
                        for sym, flag in row.items()
                        if bool(flag)
                    ]
                    members.sort(key=lambda r: r["symbol"])
                    actual_as_of = pd.Timestamp(upto.index[-1]).date().isoformat()

        changes = None
        if include_changes and start is not None and end is not None and start < end:
            frame = self._membership_frame(index_name, roster, start, end)
            if frame is not None and not frame.empty:
                first_date = pd.Timestamp(frame.index[0]).date().isoformat()
                last_date = pd.Timestamp(frame.index[-1]).date().isoformat()
                # Each addition/removal carries the actual effective session date: the first
                # day in the window where the membership flag flipped relative to the window
                # start.  (For names that entered and left again inside the window, the
                # relevant transition nearest the change is the first flip.)
                date_by_col = {
                    pd.Timestamp(ts).date().isoformat(): ts for ts in frame.index
                }
                iso_dates = list(date_by_col)
                added_items = []
                removed_items = []
                added_set = []
                removed_set = []
                for sym in frame.columns:
                    flags = frame[sym].astype(bool).to_numpy()
                    if not flags[0] and flags[-1]:
                        added_set.append(sym)
                        flip_idx = next(i for i, v in enumerate(flags) if bool(v))
                        added_items.append({
                            "symbol": sym, "name": name_map.get(sym, ""),
                            "date": iso_dates[flip_idx],
                        })
                    elif flags[0] and not flags[-1]:
                        removed_set.append(sym)
                        flip_idx = next(i for i, v in enumerate(flags) if not bool(v))
                        removed_items.append({
                            "symbol": sym, "name": name_map.get(sym, ""),
                            "date": iso_dates[flip_idx],
                        })
                added_items.sort(key=lambda x: (x["date"], x["symbol"]))
                removed_items.sort(key=lambda x: (x["date"], x["symbol"]))
                changes = {
                    "start": first_date,
                    "end": last_date,
                    "added": added_items[:200],
                    "removed": removed_items[:200],
                    "added_count": len(added_set),
                    "removed_count": len(removed_set),
                }
        # Under a project data cap, never expose today's live watchlist/current constituents
        # (that would leak index additions/removals after the cap date).
        exposed_current = current_rows if as_of_limit is None else members
        return {
            "name": index_name,
            "as_of": actual_as_of or (as_of.isoformat() if as_of is not None else date.today().isoformat()),
            "members": members,
            "member_count": len(members),
            "current_members": exposed_current,
            "current_member_count": len(exposed_current),
            "changes": changes,
            "roster_count": len(roster),
        }


_service_lock = threading.Lock()
_default_service: ResearchService | None = None


def get_research_service() -> ResearchService:
    global _default_service
    with _service_lock:
        if _default_service is None:
            _default_service = ResearchService()
        return _default_service
