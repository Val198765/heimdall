"""Norgate live per-run data source -- in-memory only, no persistent market-data cache.

The platform's own transactional ledger is fine to store, but Norgate market data must not be
persisted outside the current process: this module fetches only what a run/request needs,
in parallel, into Python objects that are dropped when the run finishes.

Raw (unadjusted) prices are used for accounting/execution so share counts, cost basis and
splits are real.  Splits are inferred from the ratio of Norgate's CAPITAL-adjusted close to
the raw close (Norgate exposes a binary capital-event indicator, not explicit split ratios);
ordinary/special dividends come from the raw series' Dividend column, dated on the day before
the ex-date (the entitlement date, per Norgate's documentation).

Everything here is lazy-imported and tolerates NDU being offline at import time; tests mock
the `norgatedata` functions.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from typing import Any, Iterable, Mapping

import pandas as pd

from app.accounting.instruments import Instrument
from app.core.config import settings
from app.data.norgate_feed import _apply_norgate_api_url_override, _translate_hard_exit

_COLUMN_MAP = {
    "Open": "open",
    "High": "high",
    "Low": "low",
    "Close": "close",
    "Volume": "volume",
    "Turnover": "turnover",
    "Unadjusted Close": "unadjusted_close",
    "Dividend": "dividend",
    "Open Interest": "open_interest",
    "Delivery Month": "delivery_month",
}


def _emit(progress_cb, done: int, total: int, phase: str) -> None:
    if progress_cb is None:
        return
    try:
        progress_cb(int(done), int(total), phase)
    except Exception:
        pass


def _norm_date(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return pd.Timestamp(value).date().isoformat()


def _normalise_frame(df: pd.DataFrame | None, *, is_futures: bool = False) -> pd.DataFrame:
    if df is None or len(df) == 0:
        return pd.DataFrame()
    out = df.copy()
    out = out.rename(columns=_COLUMN_MAP)
    # Column names Norgate returns are title case; be defensive about lowercase input too.
    out.columns = [str(c).strip() for c in out.columns]
    if "Date" in out.columns:
        out["date"] = pd.to_datetime(out["Date"]).dt.normalize()
        out = out.set_index("date")
    elif not isinstance(out.index, pd.DatetimeIndex):
        out.index = pd.to_datetime(out.index).normalize()
    else:
        out.index = out.index.normalize()
    out.index.name = "date"
    drop = [c for c in ("Date",) if c in out.columns]
    if drop:
        out = out.drop(columns=drop)
    for col in ("open", "high", "low", "close", "volume", "turnover", "dividend",
                "open_interest"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    if "volume" in out.columns:
        out["volume"] = out["volume"].fillna(0.0)
    if "dividend" in out.columns:
        out["dividend"] = out["dividend"].fillna(0.0)
    elif not is_futures:
        out["dividend"] = 0.0
    return out.sort_index()


def infer_split_factors(raw_close: pd.Series, adjusted_close: pd.Series) -> pd.Series:
    """Per-date share-count split factor from raw vs CAPITAL-adjusted close.

    A 2-for-1 split shows adjusted_close/raw_close moving from 0.5 to 1.0 on the split date,
    so scale_t / scale_{t-1} = 2.0 -- the factor by which share count must be multiplied.
    Tiny numerical noise is treated as no event.
    """
    if raw_close is None or adjusted_close is None or raw_close.empty or adjusted_close.empty:
        return pd.Series(dtype=float)
    raw, adj = raw_close.align(adjusted_close, join="inner")
    raw = raw.replace(0, pd.NA).astype(float)
    adj = adj.astype(float)
    scale = (adj / raw).ffill().fillna(1.0)
    ratio = (scale / scale.shift(1)).fillna(1.0)
    return ratio.where((ratio - 1.0).abs() > 0.01, 1.0)


class NorgateLiveSource:
    """Parallel, in-memory-only Norgate reader."""

    def __init__(self, max_workers: int = 8, api_url: str | None = None):
        self.max_workers = max(1, int(max_workers))
        if api_url is not None:
            settings.norgate_api_url = api_url
        _apply_norgate_api_url_override()
        self._instrument_cache: dict[tuple[str, bool], Instrument] = {}
        self._futures_contracts_cache: dict[str, list[str]] = {}

    # -- low-level helpers -----------------------------------------------------------------
    @staticmethod
    def _log(log: list[dict[str, Any]] | None, level: str, message: str) -> None:
        if log is not None:
            log.append({"level": level, "message": message})

    def is_connected(self) -> bool:
        try:
            import norgatedata

            return bool(norgatedata.status())
        except Exception:
            return False

    def probe_capabilities(self) -> dict[str, Any]:
        """Enumerate what the current Norgate subscription/trial exposes (no data persisted)."""
        out: dict[str, Any] = {"connected": False, "databases": [], "watchlists": [],
                               "futures_market_sessions": [], "errors": []}
        if not self.is_connected():
            out["errors"].append("NDU not reachable")
            return out
        out["connected"] = True
        import norgatedata

        def attempt(name: str, fn) -> None:
            try:
                out[name] = fn()
            except Exception as exc:  # capability probe must never crash the app
                out[name] = []
                out["errors"].append(f"{name}: {type(exc).__name__}: {exc}")

        attempt("databases", norgatedata.databases)
        attempt("watchlists", norgatedata.watchlists)
        attempt("futures_market_symbols", norgatedata.futures_market_symbols)
        attempt("futures_market_session_symbols", norgatedata.futures_market_session_symbols)
        return out

    def database_symbols(self, database_name: str) -> list[str]:
        import norgatedata

        with _translate_hard_exit(f"listing database {database_name}"):
            return list(norgatedata.database_symbols(database_name) or [])

    def watchlist_symbols(self, watchlist_name: str) -> list[str]:
        import norgatedata

        with _translate_hard_exit(f"listing watchlist {watchlist_name}"):
            return list(norgatedata.watchlist_symbols(watchlist_name) or [])

    def index_roster(self, index_name: str) -> list[str]:
        """Every tradable symbol that was ever a constituent (point-in-time membership still
        required).  Norgate watchlists also include index/breadth/economic series prefixed
        with `$`, `#`, `%` or `&`; those are not equities and are filtered out here."""
        roster = self.watchlist_symbols(f"{index_name} Current & Past")
        return [s for s in roster if s and s[0] not in "$#%&"]

    def index_benchmark(self, index_name: str) -> dict[str, str] | None:
        """Find the tradeable Norgate index-level series for an index watchlist.

        Watchlists include index symbols prefixed with `$` alongside constituents. Prefer the
        total-return version (e.g. `$SPTSX60TR.ca`) so dividends align with a portfolio's total
        return; fall back to the price index symbol (`$SPTSX60.ca`). Returns
        `{"symbol", "name", "kind"}` or None when no index-level series is available.
        """
        symbols: list[str] = []
        for wl in (index_name, f"{index_name} Current & Past"):
            try:
                symbols = self.watchlist_symbols(wl)
            except Exception:
                symbols = []
            if any(s.startswith("$") for s in symbols):
                break
        dollars = [s for s in symbols if s and s.startswith("$")]
        if not dollars:
            return None
        tr = [
            s for s in dollars
            if s.upper().endswith("TR.CA") or s.upper().endswith("TR")
        ]
        plain_tr = [s for s in tr if "EW" not in s.upper()]
        if plain_tr or tr:
            choice = min(plain_tr or tr, key=len)
            return {
                "symbol": choice,
                "name": f"{index_name} (total return index)",
                "kind": "total_return_index",
            }
        plain = [s for s in dollars if "EW" not in s.upper()] or dollars
        choice = min(plain, key=len)
        return {
            "symbol": choice,
            "name": f"{index_name} (price index)",
            "kind": "price_index",
        }

    # -- bars ------------------------------------------------------------------------------
    def fetch_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        """Raw OHLCV + dividends + inferred split factor for one symbol, in memory."""
        import norgatedata

        kwargs = dict(
            start_date=_norm_date(start),
            end_date=_norm_date(end),
            timeseriesformat="pandas-dataframe",
        )
        try:
            with _translate_hard_exit(f"fetching raw prices for {symbol}"):
                raw = norgatedata.price_timeseries(
                    symbol,
                    stock_price_adjustment_setting=norgatedata.StockPriceAdjustmentType.NONE,
                    **kwargs,
                )
        except Exception as exc:
            if type(exc).__name__ == "NorgateUnavailableError":
                raise
            # Delisted/unknown symbols can legitimately have no data; return empty rather than
            # aborting an entire universe load.
            return pd.DataFrame()
        bars = _normalise_frame(raw)
        if bars.empty:
            return bars
        # CAPITAL-adjusted series is only needed for split inference / signal prices; some
        # asset classes (FX, some futures) may not support it, so treat failure as absent.
        cap_norm = pd.DataFrame()
        try:
            with _translate_hard_exit(f"fetching adjusted prices for {symbol}"):
                cap = norgatedata.price_timeseries(
                    symbol,
                    stock_price_adjustment_setting=norgatedata.StockPriceAdjustmentType.CAPITAL,
                    **kwargs,
                )
            cap_norm = _normalise_frame(cap)
        except Exception:
            cap_norm = pd.DataFrame()
        if not cap_norm.empty and "close" in cap_norm.columns and "close" in bars.columns:
            bars["split_factor"] = infer_split_factors(bars["close"], cap_norm["close"]).reindex(
                bars.index
            ).fillna(1.0)
            # Keep CAPITAL-adjusted OHLC as separate columns for strategy signals while the
            # raw columns stay authoritative for accounting/execution.
            for col in ("open", "high", "low", "close"):
                if col in cap_norm.columns:
                    bars[f"adj_{col}"] = cap_norm[col].reindex(bars.index)
        else:
            bars["split_factor"] = 1.0
        if "dividend" not in bars.columns and "dividend" in cap_norm.columns:
            bars["dividend"] = cap_norm["dividend"].reindex(bars.index).fillna(0.0)
        if "dividend" in bars.columns:
            bars["dividend"] = bars["dividend"].fillna(0.0)
        else:
            bars["dividend"] = 0.0
        return bars

    def load_bars_bulk(
        self,
        symbols: Iterable[str],
        start: date,
        end: date,
        log: list[dict[str, Any]] | None = None,
        progress_cb=None,
    ) -> dict[str, pd.DataFrame]:
        """Fetch many symbols concurrently into an in-memory dict.  Nothing is written to disk."""
        symbols = list(dict.fromkeys(symbols))
        results: dict[str, pd.DataFrame] = {}
        errors: list[tuple[str, str]] = []

        def one(sym: str) -> tuple[str, pd.DataFrame]:
            return sym, self.fetch_bars(sym, start, end)

        total = len(symbols)
        _emit(progress_cb, 0, total, "Fetching price history")
        if self.max_workers == 1 or len(symbols) <= 1:
            for i, sym in enumerate(symbols, 1):
                try:
                    s, df = one(sym)
                    results[s] = df
                except Exception as exc:
                    errors.append((sym, f"{type(exc).__name__}: {exc}"))
                _emit(progress_cb, i, total, "Fetching price history")
        else:
            done = 0
            with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
                futures = {pool.submit(one, sym): sym for sym in symbols}
                for fut in as_completed(futures):
                    sym = futures[fut]
                    try:
                        s, df = fut.result()
                        results[s] = df
                    except Exception as exc:
                        errors.append((sym, f"{type(exc).__name__}: {exc}"))
                    done += 1
                    _emit(progress_cb, done, total, "Fetching price history")
        for sym, err in errors:
            self._log(log, "warning", f"bars fetch failed for {sym}: {err}")
        self._log(log, "info", f"loaded {len(results)} symbol series in memory")
        return results

    # -- metadata --------------------------------------------------------------------------
    def fetch_instrument(self, symbol: str, *, minimal: bool = False) -> Instrument:
        """Read Norgate's security/futures metadata and map it to an Instrument.

        Raises ValueError for unknown symbols or unsupported instrument types.  `minimal=True`
        skips display-only fields (name/domicile) to cut per-symbol NDU HTTP calls during large
        universe backtests; results are memoised in this process's memory only.
        """
        import norgatedata

        cache_key = (symbol, bool(minimal))
        cached = self._instrument_cache.get(cache_key)
        if cached is not None:
            return cached

        def safe(fn, default=None):
            try:
                return fn(symbol)
            except Exception:
                return default

        try:
            with _translate_hard_exit(f"fetching metadata for {symbol}"):
                base_type = norgatedata.base_type(symbol)
        except Exception as exc:
            raise ValueError(f"unknown Norgate symbol or unavailable metadata: {symbol!r}") from exc
        if not base_type:
            raise ValueError(f"unknown Norgate symbol: {symbol!r}")
        bt = str(base_type).lower()
        if "future" in bt:
            asset_class = "future"
        elif "foreign exchange" in bt or "forex" in bt:
            asset_class = "fx"
        elif "stock" in bt or "equity" in bt:
            asset_class = "equity"
        else:
            raise ValueError(
                f"unsupported Norgate instrument type {base_type!r} for {symbol!r} "
                "(not a tradable equity/future/FX instrument)"
            )
        currency = safe(norgatedata.currency)
        if not currency:
            raise ValueError(f"Norgate metadata has no currency for {symbol!r}")
        is_future = asset_class == "future"
        meta: dict[str, Any] = {
            "asset_class": asset_class,
            "currency": currency,
            "exchange": safe(norgatedata.exchange_name, "") or "",
            "name": "" if minimal else (safe(norgatedata.security_name, "") or ""),
            "domicile": "" if minimal else (safe(norgatedata.domicile, "") or ""),
        }
        if is_future:
            margin = safe(norgatedata.margin, 0) or 0
            meta.update(
                point_value=safe(norgatedata.point_value, 1) or 1,
                tick_size=safe(norgatedata.tick_size, 0.01) or 0.01,
                initial_margin=margin,
                maintenance_margin=margin,
                futures_market=safe(norgatedata.futures_market_symbol, "") or "",
                futures_session=safe(norgatedata.futures_market_session_symbol, "") or "",
                last_trade_date=safe(norgatedata.first_notice_date),
                is_continuous=symbol.startswith("&"),
            )
        inst = Instrument.from_norgate(symbol, meta)
        self._instrument_cache[cache_key] = inst
        return inst

    def load_instruments_bulk(
        self,
        symbols: Iterable[str],
        log: list[dict[str, Any]] | None = None,
        *,
        minimal: bool = False,
        progress_cb=None,
    ) -> dict[str, Instrument]:
        symbols = list(dict.fromkeys(symbols))
        total = len(symbols)
        out: dict[str, Instrument] = {}
        _emit(progress_cb, 0, total, "Fetching instrument metadata")

        def one(sym: str) -> Instrument:
            return self.fetch_instrument(sym, minimal=minimal)

        if self.max_workers == 1 or len(symbols) <= 1:
            for i, sym in enumerate(symbols, 1):
                try:
                    out[sym] = one(sym)
                except Exception as exc:
                    self._log(log, "warning", f"metadata fetch failed for {sym}: {exc}")
                _emit(progress_cb, i, total, "Fetching instrument metadata")
        else:
            done = 0
            with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
                futures = {pool.submit(one, s): s for s in symbols}
                for fut in as_completed(futures):
                    sym = futures[fut]
                    try:
                        out[sym] = fut.result()
                    except Exception as exc:
                        self._log(log, "warning", f"metadata fetch failed for {sym}: {exc}")
                    done += 1
                    _emit(progress_cb, done, total, "Fetching instrument metadata")
        return out

    # -- futures contract lists ------------------------------------------------------------
    def list_futures_contracts(self, market: str) -> list[str]:
        """List dated contract symbols for a Norgate futures market/session (in-memory cache)."""
        key = market.strip().upper()
        cached = self._futures_contracts_cache.get(key)
        if cached is not None:
            return list(cached)
        import norgatedata

        try:
            with _translate_hard_exit(f"listing futures contracts for {key}"):
                contracts = list(norgatedata.futures_market_session_contracts(key) or [])
        except Exception:
            contracts = []
        self._futures_contracts_cache[key] = contracts
        return list(contracts)

    # -- point-in-time index membership ----------------------------------------------------
    def load_index_membership(
        self,
        index_name: str,
        symbols: Iterable[str],
        start: date,
        end: date,
        log: list[dict[str, Any]] | None = None,
        progress_cb=None,
    ) -> dict[date, set[str]]:
        """In-memory date -> member-set map for an index over [start, end].

        Uses the `Current & Past` roster and each symbol's day-by-day constituent flag; no
        membership frame is written to disk.
        """
        import norgatedata

        roster = self.index_roster(index_name)
        roster_set = set(roster)
        wanted = [
            s for s in dict.fromkeys(symbols)
            if s in roster_set and s and s[0] not in "$#%&"
        ]
        frames: dict[str, pd.Series] = {}

        def one(sym: str) -> pd.DataFrame | None:
            with _translate_hard_exit(f"fetching {index_name} membership for {sym}"):
                m = norgatedata.index_constituent_timeseries(
                    sym,
                    index_name,
                    start_date=_norm_date(start),
                    end_date=_norm_date(end),
                    timeseriesformat="pandas-dataframe",
                )
            if m is None or len(m) == 0:
                return None
            m = m.copy()
            m.index = pd.to_datetime(m.index).normalize()
            col = "Index Constituent" if "Index Constituent" in m.columns else m.columns[0]
            return (pd.to_numeric(m[col], errors="coerce").fillna(0) == 1).rename(sym)

        if wanted:
            total = len(wanted)
            done = 0
            _emit(progress_cb, 0, total, "Fetching index membership")
            with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
                futures = {pool.submit(one, s): s for s in wanted}
                for fut in as_completed(futures):
                    sym = futures[fut]
                    try:
                        frame = fut.result()
                        if frame is not None:
                            frames[sym] = frame
                    except Exception as exc:
                        self._log(log, "warning", f"membership fetch failed for {sym}: {exc}")
                    done += 1
                    _emit(progress_cb, done, total, "Fetching index membership")
        if not frames:
            return {}
        matrix = pd.DataFrame(frames).fillna(False).astype(bool)
        columns = matrix.columns
        values = matrix.to_numpy(dtype=bool)
        out: dict[date, set[str]] = {}
        for i, ts in enumerate(matrix.index):
            out[ts.date()] = {str(sym) for sym in columns[values[i]]}
        return out

    def load_fx_series(
        self, currency_pair_symbols: Mapping[str, str], start: date, end: date,
        progress_cb=None,
    ) -> dict[str, pd.Series]:
        """Load per-run FX series by Norgate symbol (e.g. {"USDCAD": "@USDCAD"}).

        `currency_pair_symbols` maps a currency code -> Norgate FX symbol.  Values returned are
        the raw close series indexed by date; callers decide quoting convention.
        """
        out: dict[str, pd.Series] = {}
        items = list(currency_pair_symbols.items())
        for i, (ccy, sym) in enumerate(items, 1):
            df = self.fetch_bars(sym, start, end)
            if not df.empty and "close" in df.columns:
                out[ccy] = df["close"].astype(float)
            _emit(progress_cb, i, len(items), "Fetching FX rates")
        return out


def strategy_signal_bars(bars: pd.DataFrame) -> pd.DataFrame:
    """Return a copy whose OHLC are CAPITAL-adjusted (for signal code), leaving raw prices
    untouched in the source frame used for execution/accounting."""
    if bars is None or bars.empty:
        return pd.DataFrame() if bars is None else bars
    out = bars.copy()
    for col in ("open", "high", "low", "close"):
        adj = f"adj_{col}"
        if adj in out.columns:
            out[col] = out[adj]
    if "split_factor" in out.columns:
        out["split_ratio"] = out["split_factor"]
    return out


def norgate_rate_series_to_decimal(series: pd.Series) -> pd.Series:
    """Norgate economic/rate series are quoted in percent (e.g. 4.25 = 4.25%/yr)."""
    return pd.to_numeric(series, errors="coerce").astype(float) / 100.0
