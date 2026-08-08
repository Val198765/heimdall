"""Norgate Data adapter, implementing the DataFeed protocol.

Requires the Norgate Data Updater running locally and the `norgatedata` package.
This is the canonical EOD source: prices, index constituents, and corporate-action-adjusted
history all come from here.

Adjustment convention: bars are fetched with `StockPriceAdjustmentType.CAPITAL` (splits/capital
changes folded into `close` so it's comparable across a split boundary; ordinary dividends are
*not* reinvested into `close`) rather than `TOTALRETURN` (which reinvests dividends directly
into the price series, the norgatedata default). CAPITAL is what makes real per-share dividend
cash amounts and split events visible as discrete facts (`dividend`, `split_ratio` below)
instead of smearing them permanently into every downstream close price — required for the
whole-share/cash-ledger accounting in `engine/share_accounting.py`, and also why the ordinary
fractional-weight `BacktestEngine` adds dividend income back into its own return calculation
explicitly (see `engine/backtest.py`) rather than getting it "for free" from the adjusted price.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date

import pandas as pd

from app.core.config import settings


class NorgateUnavailableError(RuntimeError):
    """Raised in place of the `norgatedata` package's own failure mode -- see
    `_translate_hard_exit`'s docstring for why this exists."""


@contextmanager
def _translate_hard_exit(what: str):
    """`norgatedata.norgatehelper.get_api_data` (the function underlying every `norgatedata.*`
    call below) calls `sys.exit()` -- not raises an exception -- when the Norgate Data Updater
    is unreachable after its retries (default: 10 attempts, up to ~200s worst case). `sys.exit()`
    raises `SystemExit`, a `BaseException` that bypasses ordinary `except Exception` handling
    and, uncaught, would propagate as an unhandled fatal error rather than a normal HTTP error
    response. Confirmed the hard way: a live-preview request whose lookback window fell outside
    the synced cache fell back to this live path, NDU wasn't reachable from inside the
    container, and the request died with a bare `SystemExit` traceback instead of a clean error.
    Converts it to a normal, catchable `NorgateUnavailableError` instead."""
    try:
        yield
    except SystemExit as exc:
        raise NorgateUnavailableError(
            f"Norgate Data Updater unreachable while {what} (checked HEIMDALL_NORGATE_API_URL; "
            "is NDU running and reachable from this process?)"
        ) from exc


def _apply_norgate_api_url_override() -> None:
    """Point the `norgatedata` client at `HEIMDALL_NORGATE_API_URL` (default = the package's
    own localhost base). The NDU is a plain HTTP API (not a named pipe), and the `norgatedata`
    package reads its base URL from a module global at call time -- so a Linux container can
    reach the Windows-only NDU running on the host by setting this to
    `http://host.docker.internal:38889/api/v1/` (docker-compose does). Applied once at import;
    no-op if the package isn't installed (the lazy imports below surface that anyway)."""
    try:
        import norgatedata.norgatehelper as norgatehelper
    except ImportError:
        return
    norgatehelper.norgate_web_api_base_url = settings.norgate_api_url


_apply_norgate_api_url_override()


def _infer_split_ratios(bars: pd.DataFrame, tolerance: float = 0.01) -> pd.Series:
    """CAPITAL-adjusted `close` folds splits in (continuous across a split boundary), while
    `unadjusted_close` is the literal traded price -- so their ratio (the cumulative
    back-adjustment factor) is constant between splits and jumps by exactly the split multiple
    on a split's effective date. This recovers that multiple without a separate corporate
    actions feed. Small (`tolerance`) float noise is treated as "no split," not a fractional one.
    """
    if bars.empty or "unadjusted_close" not in bars.columns:
        return pd.Series(1.0, index=bars.index)
    adjustment_factor = bars["unadjusted_close"] / bars["close"].replace(0, pd.NA)
    ratio = (adjustment_factor.shift(1) / adjustment_factor).fillna(1.0)
    return ratio.where((ratio - 1).abs() > tolerance, 1.0)


def check_ndu_connection() -> bool:
    """Cheap live reachability probe for the Norgate Data Updater (NDU) app -- distinct from
    whether the `norgatedata` package is merely importable. Uses `norgatedata.status()`, which
    hits NDU's status endpoint with a 1s connect/1s read timeout and a single retry
    (`norgatedata.norgatehelper.checkstatus`), so it never hangs the way a real data pull would
    (those default to up to 10 retries with backoff). The endpoint probed follows
    `HEIMDALL_NORGATE_API_URL` (see `_apply_norgate_api_url_override`), so in a container this
    reaches the host's NDU. Returns `False` (never raises) if NDU
    isn't running, the package isn't installed, or anything else goes wrong -- this is a status
    indicator, not a call whose failure should break the endpoint reporting it."""
    try:
        import norgatedata

        return bool(norgatedata.status())
    except Exception:
        return False


class NorgateFeed:
    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        import norgatedata

        with _translate_hard_exit(f"fetching prices for {symbol}"):
            prices = norgatedata.price_timeseries(
                symbol,
                stock_price_adjustment_setting=norgatedata.StockPriceAdjustmentType.CAPITAL,
                start_date=start.isoformat(),
                end_date=end.isoformat(),
                format="pandas-dataframe",
            )
        bars = prices.rename(
            columns={
                "Open": "open",
                "High": "high",
                "Low": "low",
                "Close": "close",
                "Volume": "volume",
                "Turnover": "turnover",
                "Unadjusted Close": "unadjusted_close",
                "Dividend": "dividend",
            }
        )
        bars["split_ratio"] = _infer_split_ratios(bars)
        return bars

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        """Point-in-time, survivorship-bias-free membership: checks each symbol that was ever
        in the index against its membership flag on `as_of`, rather than returning today's list."""
        import norgatedata

        universe = self.get_universe_symbols(index_symbol)
        members = []
        for symbol in universe:
            with _translate_hard_exit(f"fetching {index_symbol} membership for {symbol}"):
                membership = norgatedata.index_constituent_timeseries(
                    symbol, index_symbol, format="pandas-dataframe"
                )
            as_of_ts = pd.Timestamp(as_of)
            if as_of_ts in membership.index and membership.loc[as_of_ts, "Index Constituent"] == 1:
                members.append(symbol)
        return members

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        """The full historical roster: every symbol that was ever a constituent of the index.
        Slow-ish on live Norgate (this is a single watchlist lookup, cheap) — it's
        `get_index_constituents` that's the expensive one on a large index without the
        Parquet cache synced first (`scripts/sync_norgate_cache.py`). Large universes should
        always go through the cache."""
        import norgatedata

        with _translate_hard_exit(f"fetching the {index_symbol} watchlist"):
            return norgatedata.watchlist_symbols(f"{index_symbol} Current & Past")
