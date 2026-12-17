"""Turns a `SavedPortfolio` (a named blend of sleeves) into today's live target weights.

The signal path is the **same ledger-backed accounting engine signal path** used by Strategy
Console / Portfolio Builder / Risk & Optimization: live Norgate data is fetched per call into
memory (never cached to disk), strategy code runs against the same CAPITAL-adjusted signal
bars and point-in-time index membership, sleeve `STRATEGY_SETTINGS` / timing overrides and
`Settings` defaults apply, negative weights (shorts) are preserved, and continuous futures
aliases (`&ES`) resolve to the dated contract selected by the configured roll offset.

No simulation is run here: only the latest combined target weights, prices and instrument
metadata (for futures multipliers / reserve requirements) are needed to diff against IBKR's
actual holdings via `live/rebalance.py`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import pandas as pd

from app.accounting import service as accounting_service
from app.accounting.instruments import AssetClass, Instrument
from app.accounting.service import SleeveRequestData
from app.core.portfolio_store import SavedPortfolio
from app.core.settings_store import EngineSettings, load_settings
from app.core.strategy_overrides import parse_strategy_overrides
from app.data.feed import DataFeed
from app.data.norgate_live_source import NorgateLiveSource
from app.engine.runner import StrategyRunError, compile_on_rebalance

# How far back to run the strategy window looking for each sleeve's most recent rebalance
# signal. Only the last row of weights is used, but a sleeve on a monthly cadence may not
# have rebalanced in the last few days -- 45 calendar days safely covers a monthly cadence
# with room to spare.
DEFAULT_LOOKBACK_DAYS = 45


class _DataFeedAccountingSource:
    """Adapter so lightweight `DataFeed` test doubles can drive the accounting signal helpers.

    Production always uses the live `NorgateLiveSource`; this keeps existing API-layer tests
    hermetic (in-memory synthetic bars, no Norgate) without duplicating the target-weight
    logic in a second legacy implementation.
    """

    def __init__(self, feed: DataFeed):
        self.feed = feed

    def index_roster(self, index_name: str) -> list[str]:
        return list(self.feed.get_universe_symbols(index_name))

    def load_bars_bulk(self, symbols, start, end, progress_cb=None):
        out: dict[str, pd.DataFrame] = {}
        for symbol in symbols:
            df = self.feed.get_eod_bars(symbol, start, end)
            if df is None or df.empty:
                continue
            df = df.copy()
            df.index = pd.to_datetime(df.index).normalize()
            for col in ("open", "high", "low", "close"):
                if col in df.columns and f"adj_{col}" not in df.columns:
                    df[f"adj_{col}"] = df[col]
            if "volume" not in df.columns:
                df["volume"] = 0.0
            if "dividend" not in df.columns:
                df["dividend"] = 0.0
            if "split_factor" not in df.columns:
                df["split_factor"] = df["split_ratio"] if "split_ratio" in df.columns else 1.0
            out[symbol] = df
        return out

    def load_instruments_bulk(self, symbols, minimal: bool = True, progress_cb=None):
        return {
            symbol: Instrument(symbol, AssetClass.EQUITY, "USD")
            for symbol in symbols
        }

    def load_index_membership(self, index_name, symbols, start, end, progress_cb=None):
        frame_fn = getattr(self.feed, "get_constituents_frame", None)
        frame = frame_fn(index_name) if callable(frame_fn) else None
        if isinstance(frame, pd.DataFrame) and not frame.empty:
            frame = frame.copy()
            frame.index = pd.to_datetime(frame.index).normalize()
            sub = frame.loc[
                (frame.index >= pd.Timestamp(start)) & (frame.index <= pd.Timestamp(end))
            ]
            return {
                ts.date(): {
                    s for s in symbols if s in sub.columns and bool(sub.loc[ts, s])
                }
                for ts in sub.index
            }
        out: dict[date, set[str]] = {}
        day = start
        while day <= end:
            if day.weekday() < 5:
                out[day] = set(self.feed.get_index_constituents(index_name, day))
            day += timedelta(days=1)
        return out

    def load_fx_series(self, pairs, start, end, progress_cb=None):
        return {}

    def fetch_bars(self, symbol, start, end):
        return self.load_bars_bulk([symbol], start, end).get(symbol, pd.DataFrame())

    def list_futures_contracts(self, *args, **kwargs):
        return []


@dataclass
class LiveTargetPortfolio:
    target_weights: dict[str, float]
    prices: dict[str, float] = field(default_factory=dict)
    instruments: dict[str, Instrument] = field(default_factory=dict)
    signal_date: str = ""
    rebalance_frequency: str = "daily"
    min_cash_pct: float = 0.02
    max_gross_leverage: float = 1.0
    diagnostics: dict[str, Any] = field(default_factory=dict)

    @property
    def contract_multipliers(self) -> dict[str, float]:
        return {
            symbol: (
                float(inst.point_value)
                if inst.asset_class == AssetClass.FUTURE
                else 1.0
            )
            for symbol, inst in self.instruments.items()
        }


def _resolve_source(feed: DataFeed | NorgateLiveSource | None, source=None):
    if source is not None:
        return source
    if feed is None:
        return NorgateLiveSource()
    if hasattr(feed, "load_bars_bulk") and hasattr(feed, "load_instruments_bulk"):
        return feed
    inner = getattr(feed, "source", None)
    if inner is not None and hasattr(inner, "load_bars_bulk"):
        return inner
    return _DataFeedAccountingSource(feed)


def compute_live_target_portfolio(
    portfolio: SavedPortfolio,
    feed: DataFeed | None = None,
    as_of: date | None = None,
    *,
    settings: EngineSettings | None = None,
    rebalance_frequency: str | None = None,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    source=None,
) -> LiveTargetPortfolio:
    """Resolve a saved portfolio's latest target weights, prices and instrument metadata."""
    if not portfolio.sleeves:
        raise ValueError("Portfolio has no sleeves")
    as_of = as_of or date.today()
    settings = settings or load_settings()
    src = _resolve_source(feed, source)
    window_start = as_of - timedelta(days=lookback_days)

    sleeves = [
        SleeveRequestData(
            name=s.name,
            code=s.code,
            symbols=s.symbols,
            universe_index=s.universe_index,
            weight=s.weight,
        )
        for s in portfolio.sleeves
    ]
    book = accounting_service.MultiSleeveRequestData.from_settings(
        settings,
        sleeves=sleeves,
        start=window_start,
        end=as_of,
        rebalance_frequency=rebalance_frequency,
    )

    sleeve_weights: list[dict[pd.Timestamp, dict[str, float]]] = []
    all_raw_bars: dict[str, pd.DataFrame] = {}
    all_instruments: dict[str, Instrument] = {}
    sleeve_diags: list[dict[str, Any]] = []
    for sleeve in sleeves:
        if bool(sleeve.symbols) == bool(sleeve.universe_index):
            raise ValueError(
                f"Sleeve {sleeve.name!r}: provide exactly one of symbols/universe_index"
            )
        _fn, code_warmup, code_freq, _grid, _margin = compile_on_rebalance(sleeve.code)
        ov = parse_strategy_overrides(sleeve.code)
        effective_warmup = max(code_warmup, ov.warmup_days or 0, ov.lookback_days or 0)
        frequency = (
            ov.rebalance_frequency
            or (book.rebalance_frequency if len(sleeves) == 1 else None)
            or code_freq
            or settings.rebalance_frequency
        )
        fetch_start = window_start - timedelta(days=effective_warmup)
        prepared = accounting_service._prepare_universe(
            src,
            symbols=sleeve.symbols,
            universe_index=sleeve.universe_index,
            start=window_start,
            end=as_of,
            fetch_start=fetch_start,
        )
        weights, days, diag = accounting_service._strategy_weights(
            sleeve.code,
            prepared,
            symbols=sleeve.symbols,
            universe_index=sleeve.universe_index,
            start=window_start,
            end=as_of,
            lookback_days=effective_warmup,
            rebalance_freq=frequency,
        )
        sleeve_weights.append(weights)
        all_raw_bars.update(prepared.raw_bars)
        all_instruments.update(prepared.instruments)
        sleeve_diags.append(
            {
                "name": sleeve.name,
                "weight": float(sleeve.weight),
                "rebalance_frequency": frequency,
                "warmup_days": effective_warmup,
                "trading_days": len(days),
                "rebalance_days": len(weights),
                "empty_weight_days": getattr(diag, "empty_weight_days", 0),
            }
        )

    allocations = [float(s.weight) for s in portfolio.sleeves]
    combined, days = accounting_service._combine_sleeves(sleeve_weights, allocations)
    if not days:
        raise StrategyRunError("Portfolio produced no rebalance signals in the lookback window")
    ordered_days = sorted(combined)
    signal_day = next(
        (d for d in reversed(ordered_days) if combined[d]),
        ordered_days[-1],
    )
    if not combined[signal_day]:
        raise StrategyRunError(
            f"Portfolio produced no non-empty target weights by {as_of.isoformat()}"
        )
    combined_weights, raw_bars, instruments, _roll_events, roll_summary = (
        accounting_service._expand_continuous_weights(
            src,
            combined,
            days,
            all_raw_bars,
            all_instruments,
            contract_offset=book.futures_contract_offset,
            roll_days_before_expiry=book.futures_roll_days_before_expiry,
            start=window_start,
            end=as_of,
        )
    )
    target_weights = {
        str(symbol): float(weight)
        for symbol, weight in combined_weights[signal_day].items()
    }
    if not target_weights:
        raise StrategyRunError(
            f"Portfolio produced no non-empty target weights by {as_of.isoformat()}"
        )

    target_instruments = {
        symbol: instruments[symbol]
        for symbol in target_weights
        if symbol in instruments
    }
    prices: dict[str, float] = {}
    for symbol in target_weights:
        bars = raw_bars.get(symbol)
        if bars is None or bars.empty or "close" not in bars.columns:
            continue
        idx = pd.to_datetime(bars.index)
        upto = bars.loc[idx <= pd.Timestamp(as_of)]
        if not upto.empty:
            prices[symbol] = float(upto["close"].iloc[-1])

    diagnostics: dict[str, Any] = {
        "engine": "accounting",
        "signal_date": signal_day.date().isoformat(),
        "window_start": window_start.isoformat(),
        "lookback_days": lookback_days,
        "sleeves": sleeve_diags,
        "applied_sleeve_overrides": book.applied_sleeve_overrides,
    }
    if roll_summary:
        diagnostics["futures_rolls"] = roll_summary

    return LiveTargetPortfolio(
        target_weights=target_weights,
        prices=prices,
        instruments=target_instruments,
        signal_date=signal_day.date().isoformat(),
        rebalance_frequency=book.rebalance_frequency,
        min_cash_pct=float(book.min_cash_pct),
        max_gross_leverage=float(
            book.max_gross_leverage
            if book.max_gross_leverage is not None
            else settings.max_gross_leverage
        ),
        diagnostics=diagnostics,
    )


def compute_live_target_weights(
    portfolio: SavedPortfolio,
    feed: DataFeed | None = None,
    as_of: date | None = None,
    rebalance_frequency: str | None = None,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    *,
    settings: EngineSettings | None = None,
    source=None,
) -> dict[str, float]:
    """Backward-compatible weights-only view of `compute_live_target_portfolio`."""
    return compute_live_target_portfolio(
        portfolio,
        feed,
        as_of,
        settings=settings,
        rebalance_frequency=rebalance_frequency,
        lookback_days=lookback_days,
        source=source,
    ).target_weights


def latest_close_prices(feed: DataFeed, symbols: set[str], as_of: date) -> dict[str, float]:
    """Most recent close on or before `as_of` for each symbol -- the same EOD close the
    strategy's own signal was computed from, so the trade list's dollar sizing is consistent
    with the data that produced `target_weights`, not a separate live-quote source."""
    start = as_of - timedelta(days=DEFAULT_LOOKBACK_DAYS)
    prices: dict[str, float] = {}
    for symbol in symbols:
        bars = feed.get_eod_bars(symbol, start, as_of)
        if bars is not None and not bars.empty:
            prices[symbol] = float(bars["close"].iloc[-1])
    return prices
