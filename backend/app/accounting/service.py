"""Run a strategy code string through the ledger-backed accounting engine using live Norgate
data fetched per-run into memory (no persistent market-data cache).

Signals see CAPITAL-adjusted OHLC; execution and the ledger use raw/unadjusted OHLC plus
inferred split factors and cash dividends.  Point-in-time index membership is passed both to
strategy snapshots (via an in-memory DataFeed) and to the execution eligibility filter.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Mapping

import pandas as pd

from app.accounting.execution import ExecutionConfig
from app.accounting.instruments import InstrumentMaster
from app.accounting.simulator import (
    AccountingBacktestEngine,
    SimulationConfig,
    SimulationResult,
)
from app.core.settings_store import load_settings
from app.data.norgate_live_source import (
    NorgateLiveSource,
    norgate_rate_series_to_decimal,
    strategy_signal_bars,
)
from app.engine.backtest import _rebalance_signal_days
from app.engine.runner import compile_on_rebalance, run_strategy_code


class InMemorySignalFeed:
    """DataFeed over pre-fetched in-memory frames; nothing touches disk/vendor cache."""

    def __init__(
        self,
        bars_by_symbol: Mapping[str, pd.DataFrame],
        *,
        roster: list[str],
        index_name: str | None = None,
        membership_frame: pd.DataFrame | None = None,
    ):
        self._bars = dict(bars_by_symbol)
        self._roster = list(roster)
        self._index_name = index_name
        self._membership = membership_frame

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        bars = self._bars.get(symbol)
        if bars is None or bars.empty:
            return pd.DataFrame()
        idx = pd.to_datetime(bars.index)
        mask = (idx >= pd.Timestamp(start)) & (idx <= pd.Timestamp(end))
        return bars.loc[mask]

    def get_eod_bars_bulk(
        self, symbols: list[str], start: date, end: date
    ) -> dict[str, pd.DataFrame]:
        return {s: self.get_eod_bars(s, start, end) for s in symbols}

    def get_universe_symbols(self, index_symbol: str) -> list[str]:
        return list(self._roster)

    def get_constituents_frame(self, index_symbol: str) -> pd.DataFrame | None:
        return self._membership

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        if self._membership is None or self._membership.empty:
            return []
        idx = pd.to_datetime(self._membership.index).normalize()
        upto = self._membership.loc[idx <= pd.Timestamp(as_of)]
        if upto.empty:
            return []
        row = upto.iloc[-1]
        return [s for s, flag in row.items() if bool(flag)]


def membership_lookup_from_map(membership: Mapping[date, set[str]] | None):
    """Point-in-time membership callable using the latest known membership date <= day."""
    if not membership:
        return None
    ordered = sorted(membership)
    ts_ordered = [pd.Timestamp(d) for d in ordered]

    def lookup(symbol: str, day: date) -> bool:
        key = pd.Timestamp(day).normalize()
        pos = bisect_right(ts_ordered, key) - 1
        if pos < 0:
            return False
        return symbol in membership[ordered[pos]]

    return lookup


def membership_map_to_frame(
    membership: Mapping[date, set[str]], symbols: list[str]
) -> pd.DataFrame:
    if not membership:
        return pd.DataFrame(columns=symbols, dtype=bool)
    dates = sorted(membership)
    data = {s: [s in membership[d] for d in dates] for s in symbols}
    return pd.DataFrame(data, index=pd.DatetimeIndex(dates))


def default_fx_symbol(currency: str, base_currency: str) -> str:
    """Norgate Forex naming: <local><base> for base-per-local quotes (inverse cross exists)."""
    return f"{currency}{base_currency}"


@dataclass
class AccountingBacktestRequestData:
    code: str
    start: date
    end: date
    symbols: list[str] | None = None
    universe_index: str | None = None
    base_currency: str = "USD"
    initial_capital: float = 1_000_000.0
    lookback_days: int = 0
    rebalance_frequency: str | None = None
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    cash_parking_spread: float = 0.0
    margin_spread: float = 0.01
    fx_spread_bps: float = 5.0
    allow_margin: bool = True
    mer_annual: float = 0.0
    default_policy_rate: float = 0.0
    policy_rate_symbols: dict[str, str] = field(default_factory=dict)
    fx_symbols: dict[str, str] = field(default_factory=dict)
    max_workers: int = 8


def run_accounting_backtest(
    request: AccountingBacktestRequestData,
    *,
    source: NorgateLiveSource | None = None,
) -> SimulationResult:
    if bool(request.symbols) == bool(request.universe_index):
        raise ValueError("Provide exactly one of `symbols` or `universe_index`")
    source = source or NorgateLiveSource(max_workers=request.max_workers)
    base = request.base_currency.upper()
    settings = load_settings()

    on_rebalance, code_warmup_days, code_rebalance_frequency, _grid, _margin = (
        compile_on_rebalance(request.code)
    )
    del on_rebalance  # compiled again by run_strategy_code; we only needed metadata here
    lookback_days = max(request.lookback_days, code_warmup_days)
    rebalance_freq = (
        request.rebalance_frequency or code_rebalance_frequency or settings.rebalance_frequency
    )
    fetch_start = request.start - timedelta(days=lookback_days)

    if request.universe_index:
        roster = source.index_roster(request.universe_index)
    else:
        roster = list(request.symbols or [])
    if not roster:
        raise ValueError("Universe resolved to zero symbols")

    raw_bars = source.load_bars_bulk(roster, fetch_start, request.end)
    raw_bars = {s: df for s, df in raw_bars.items() if df is not None and not df.empty}
    if not raw_bars:
        raise ValueError("Norgate returned no price data for the requested universe/window")
    signal_bars = {s: strategy_signal_bars(df) for s, df in raw_bars.items()}
    instruments = source.load_instruments_bulk(roster)
    # Keep only symbols that have both price data and a supported instrument type.  A
    # watchlist's index/breadth tickers or an unsupported instrument are skipped rather than
    # failing the whole run; any target weight on a skipped symbol is reported as
    # `unknown_instrument` by the order planner.
    instruments = {
        s: inst for s, inst in instruments.items() if s in raw_bars and inst is not None
    }
    if not instruments:
        raise ValueError("No supported tradable instruments found for the requested universe")
    raw_bars = {s: df for s, df in raw_bars.items() if s in instruments}
    signal_bars = {s: df for s, df in signal_bars.items() if s in raw_bars}

    membership: dict[date, set[str]] | None = None
    membership_frame = None
    if request.universe_index:
        membership = source.load_index_membership(
            request.universe_index, roster, fetch_start, request.end
        )
        membership_frame = membership_map_to_frame(membership, roster)

    feed = InMemorySignalFeed(
        signal_bars,
        roster=roster,
        index_name=request.universe_index,
        membership_frame=membership_frame,
    )
    records, run_diag = run_strategy_code(
        request.code,
        feed,  # type: ignore[arg-type] - structural DataFeed protocol
        symbols=None if request.universe_index else list(request.symbols or []),
        start=request.start,
        end=request.end,
        universe_index=request.universe_index,
        lookback_days=lookback_days,
        enforce_membership_eligibility=True,
    )
    if not records:
        raise ValueError("Strategy produced no rebalance records")

    trading_days = sorted(pd.Timestamp(r["date"]) for r in records)
    # Applying the configured rebalance frequency: only decision days create new targets.
    if rebalance_freq in ("weekly", "monthly") and trading_days:
        decision_days = _rebalance_signal_days(trading_days, rebalance_freq)
    else:
        decision_days = set(trading_days)
    weights_by_signal = {
        pd.Timestamp(r["date"]): dict(r["weights"])
        for r in records
        if pd.Timestamp(r["date"]) in decision_days
    }

    # FX: only needed for non-base instrument currencies.
    currencies = {inst.currency for inst in instruments.values()} - {base}
    fx_rates: dict[str, pd.Series] = {}
    if currencies:
        pairs = {
            ccy: request.fx_symbols.get(ccy) or default_fx_symbol(ccy, base)
            for ccy in sorted(currencies)
        }
        fx_rates = source.load_fx_series(pairs, request.start, request.end)
        missing_fx = sorted(ccy for ccy in currencies if ccy not in fx_rates or fx_rates[ccy].empty)
        if missing_fx:
            raise ValueError(
                f"FX series unavailable for {missing_fx} (base {base}, pairs tried {pairs}). "
                "This requires a Norgate Forex entitlement or explicit fx_symbols."
            )

    # Policy rates (cash parking / margin): Norgate economic series per currency.  If the
    # request doesn't map any, try sensible Norgate defaults for the currencies in play
    # (overnight Fed Funds effective for USD, Bank of Canada target rate for CAD) and fall
    # back to the flat default_policy_rate when unavailable.  Callers can override with any
    # Norgate rate symbol (e.g. a SOFR series if their entitlement carries one).
    requested_rate_symbols = {
        ccy.upper(): sym for ccy, sym in request.policy_rate_symbols.items()
    }
    used_rate_symbols: dict[str, str] = dict(requested_rate_symbols)
    if not used_rate_symbols:
        defaults = {"USD": "%FFYE", "CAD": "%CACRT"}
        needed_ccy = {base} | {inst.currency for inst in instruments.values()}
        used_rate_symbols = {c: defaults[c] for c in sorted(needed_ccy) if c in defaults}
    policy_rates: dict[str, pd.Series] = {}
    for ccy, sym in used_rate_symbols.items():
        try:
            bars = source.fetch_bars(sym, request.start, request.end)
        except Exception:
            bars = None
        if bars is not None and not bars.empty and "close" in bars.columns:
            policy_rates[ccy] = norgate_rate_series_to_decimal(bars["close"])

    sim_cfg = SimulationConfig(
        base_currency=base,
        initial_capital=request.initial_capital,
        execution=request.execution,
        cash_parking_spread=request.cash_parking_spread,
        margin_spread=request.margin_spread,
        fx_spread_bps=request.fx_spread_bps,
        allow_margin=request.allow_margin,
        mer_annual=request.mer_annual,
        default_policy_rate=request.default_policy_rate,
    )
    engine = AccountingBacktestEngine(sim_cfg)
    result = engine.run(
        weights_by_signal=weights_by_signal,
        trading_days=trading_days,
        bars_by_symbol=raw_bars,
        instruments=InstrumentMaster(instruments),
        fx_rates=fx_rates,
        policy_rates=policy_rates,
        index_membership=membership_lookup_from_map(membership),
    )
    # Attach strategy-diagnostics provenance without altering the result dataclass contract.
    if run_diag is not None:
        result.diagnostics["strategy_runner"] = {
            "elapsed_seconds": run_diag.elapsed_seconds,
            "total_rebalance_days": run_diag.total_rebalance_days,
            "empty_weight_days": run_diag.empty_weight_days,
            "effective_lookback_days": run_diag.effective_lookback_days,
        }
    result.diagnostics["policy_rate_symbols_used"] = {
        ccy: sym for ccy, sym in used_rate_symbols.items() if ccy in policy_rates
    }
    result.diagnostics["policy_rate_symbols_missing"] = [
        ccy for ccy in used_rate_symbols if ccy not in policy_rates
    ]
    result.diagnostics["fx_symbols_used"] = {
        ccy: (request.fx_symbols.get(ccy) or default_fx_symbol(ccy, base))
        for ccy in sorted(currencies)
    } if currencies else {}
    return result
