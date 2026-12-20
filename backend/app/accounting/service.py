"""Ledger-backed accounting backtest service (single strategy, multi-sleeve portfolio blend,
and sleeve optimisation).

All market data is fetched per run from live Norgate into memory (never written to disk).
Signals see CAPITAL-adjusted OHLC; execution/accounting use raw OHLC + inferred split factors
and cash dividends.  Every run is whole-share / integer-contract by construction,
external leverage and cash floor come from the single Settings panel, and every trade,
dividend, split, interest accrual and FX conversion flows through the double-entry ledger.
"""

from __future__ import annotations

import calendar
import inspect
import math
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Mapping

import pandas as pd

from app.accounting.execution import ExecutionConfig
from app.accounting.instruments import InstrumentMaster
from app.accounting.performance import build_benchmark_payload
from app.accounting.simulator import (
    AccountingBacktestEngine,
    SimulationConfig,
    SimulationResult,
)
from app.analytics.ex_ante import shrinkage_covariance
from app.analytics.fundamental_law import (
    breadth,
    effective_breadth,
    fundamental_law_ir,
    information_coefficient,
)
from app.analytics.optimizer import (
    active_tracking_error_annualized,
    mean_variance_weights,
    risk_budgeted_weights,
)
from app.core.settings_store import (
    EngineSettings,
    default_simulation_config,
    load_settings,
)
from app.core.warmup import coverage_start_from_bars, resolve_effective_start
from app.core.strategy_overrides import (
    StrategyOverrides,
    apply_overrides_to_settings_dict,
    parse_strategy_overrides,
)
from app.data.norgate_live_source import (
    NorgateLiveSource,
    norgate_rate_series_to_decimal,
    strategy_signal_bars,
)
from app.engine.rebalance import _rebalance_signal_days
from app.engine.exposure import scale_target_weights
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
        self._indices = {
            sym: pd.to_datetime(frame.index)
            for sym, frame in self._bars.items()
            if frame is not None and not frame.empty
        }
        self._roster = list(roster)
        self._index_name = index_name
        self._membership = membership_frame

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        bars = self._bars.get(symbol)
        if bars is None or bars.empty:
            return pd.DataFrame()
        idx = self._indices.get(symbol)
        if idx is None:
            return pd.DataFrame()
        start_ts = pd.Timestamp(start)
        end_ts = pd.Timestamp(end)
        lo = int(idx.searchsorted(start_ts, side="left"))
        hi = int(idx.searchsorted(end_ts, side="right"))
        if hi <= lo:
            return bars.iloc[0:0]
        return bars.iloc[lo:hi]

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


def _attach_index_benchmark(
    result: SimulationResult,
    source,
    universe_index: str | None,
    start: date,
    end: date,
) -> None:
    """Attach the point-in-time index's own performance series + ex-post comparison metrics."""
    if not universe_index:
        return
    fn = getattr(source, "index_benchmark", None)
    if fn is None:
        return
    try:
        meta = fn(universe_index)
        if not meta:
            return
        bars = source.fetch_bars(meta["symbol"], start, end)
        payload = build_benchmark_payload(
            portfolio_nav=result.nav,
            portfolio_returns=result.returns,
            benchmark_bars=bars,
            symbol=meta["symbol"],
            name=meta.get("name") or universe_index,
            kind=meta.get("kind") or "index",
        )
        if payload:
            result.benchmark = payload
            result.diagnostics["benchmark"] = {
                "symbol": meta["symbol"],
                "name": meta.get("name") or universe_index,
                "kind": meta.get("kind") or "index",
            }
        else:
            result.diagnostics["benchmark_error"] = (
                f"no usable index price history for {meta.get('symbol')!r}"
            )
    except Exception as exc:  # noqa: BLE001 - benchmark is additive, never fail the run
        result.diagnostics["benchmark_error"] = f"{type(exc).__name__}: {exc}"


def _index_benchmark_returns(
    source,
    universe_index: str | None,
    start: date,
    end: date,
    index: pd.Index,
) -> tuple[pd.Series | None, dict[str, str] | None]:
    """Fetch an index total-return benchmark's daily returns aligned to `index` for ex-ante
    tracking-error estimation. Purely additive: returns (None, None) when unavailable."""
    if not universe_index or not hasattr(source, "index_benchmark"):
        return None, None
    try:
        meta = source.index_benchmark(universe_index)
        if not meta:
            return None, None
        bars = source.fetch_bars(meta["symbol"], start, end)
        if bars is None or bars.empty or "close" not in bars.columns:
            return None, None
        closes = pd.to_numeric(bars["close"], errors="coerce").dropna().astype(float)
        if closes.empty:
            return None, None
        closes.index = pd.to_datetime(closes.index).normalize()
        closes = closes[~closes.index.duplicated(keep="last")].sort_index()
        target_index = pd.DatetimeIndex(pd.to_datetime(index)).normalize()
        aligned = closes.reindex(closes.index.union(target_index)).ffill().reindex(target_index)
        if not aligned.notna().any():
            return None, None
        # Only causal forward-fill; leading gaps stay NaN and map to 0 return (never backfill
        # from a future benchmark price).
        returns = aligned.pct_change().fillna(0.0)
        returns.index = target_index
        returns.name = str(meta.get("symbol") or universe_index)
        return returns, meta
    except Exception:  # noqa: BLE001 - optimization falls back to total-vol budget
        return None, None


def _scale_weights(
    weights: Mapping[str, float], max_gross_leverage: float | None, min_cash_pct: float
) -> dict[str, float]:
    return scale_target_weights(weights, min_cash_pct, max_gross_leverage)


def _filter_rebalance_days(
    records: list[dict[str, Any]], rebalance_freq: str
) -> dict[pd.Timestamp, dict[str, float]]:
    days = sorted(pd.Timestamp(r["date"]) for r in records)
    if not days:
        return {}
    decision_days = (
        _rebalance_signal_days(days, rebalance_freq)
        if rebalance_freq in ("weekly", "monthly")
        else set(days)
    )
    return {
        pd.Timestamp(r["date"]): {str(s): float(w) for s, w in r["weights"].items()}
        for r in records
        if pd.Timestamp(r["date"]) in decision_days
    }


# ---------------------------------------------------------------------------------------------
# Single strategy backtest
# ---------------------------------------------------------------------------------------------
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
    allow_revolver: bool = True
    mer_annual: float = 0.0
    default_policy_rate: float = 0.0
    policy_rate_symbols: dict[str, str] = field(default_factory=dict)
    fx_symbols: dict[str, str] = field(default_factory=dict)
    max_workers: int = 8
    auto_repay_margin: bool = True
    delisting_grace_sessions: int = 5
    delisting_haircut_bps: float = 1000.0
    short_collateral_ratio: float = 1.02
    short_borrow_bps: float = 30.0
    cash_sweep_enabled: bool = True
    futures_contract_offset: int = 0
    futures_roll_days_before_expiry: int = 5
    max_gross_leverage: float | None = None
    min_cash_pct: float = 0.02
    applied_strategy_settings: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_settings(
        cls,
        settings: EngineSettings,
        *,
        code: str,
        start: date,
        end: date,
        symbols: list[str] | None = None,
        universe_index: str | None = None,
        lookback_days: int = 0,
        rebalance_frequency: str | None = None,
    ) -> "AccountingBacktestRequestData":
        overrides = parse_strategy_overrides(code)
        effective = settings
        if overrides.settings:
            effective = EngineSettings.model_validate(
                apply_overrides_to_settings_dict(settings.model_dump(), overrides)
            )
        sim = default_simulation_config(effective)
        effective_lookback = max(
            lookback_days,
            overrides.warmup_days or 0,
            overrides.lookback_days or 0,
        )
        return cls(
            code=code,
            start=start,
            end=end,
            symbols=symbols,
            universe_index=universe_index,
            base_currency=sim.base_currency,
            initial_capital=sim.initial_capital,
            lookback_days=effective_lookback,
            rebalance_frequency=(
                overrides.rebalance_frequency
                or rebalance_frequency
                or effective.rebalance_frequency
            ),
            execution=sim.execution,
            cash_parking_spread=sim.cash_parking_spread,
            margin_spread=sim.margin_spread,
            fx_spread_bps=sim.fx_spread_bps,
            allow_margin=sim.allow_margin,
            allow_revolver=effective.allow_revolver,
            mer_annual=sim.mer_annual,
            default_policy_rate=sim.default_policy_rate,
            policy_rate_symbols=dict(effective.policy_rate_symbols),
            fx_symbols=dict(effective.fx_symbols),
            max_workers=max(1, int(effective.norgate_max_workers)),
            auto_repay_margin=sim.auto_repay_margin,
            delisting_grace_sessions=sim.delisting_grace_sessions,
            delisting_haircut_bps=sim.delisting_haircut_bps,
            short_collateral_ratio=effective.short_collateral_ratio,
            short_borrow_bps=effective.short_borrow_bps,
            cash_sweep_enabled=effective.cash_sweep_enabled,
            futures_contract_offset=effective.futures_contract_offset,
            futures_roll_days_before_expiry=effective.futures_roll_days_before_expiry,
            max_gross_leverage=effective.max_gross_leverage,
            min_cash_pct=effective.min_cash_pct,
            applied_strategy_settings=overrides.as_dict(),
        )


@dataclass
class _PreparedUniverse:
    raw_bars: dict[str, pd.DataFrame]
    signal_bars: dict[str, pd.DataFrame]
    instruments: dict[str, Any]
    roster: list[str]
    membership: dict[date, set[str]] | None
    membership_frame: pd.DataFrame | None


def _invoke_source(fn, *args, progress_cb=None, minimal=None, **kwargs):
    """Call a NorgateLiveSource method, passing progress/minimal kwargs only if supported
    (keeps lightweight test doubles working without boilerplate)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    if progress_cb is not None and "progress_cb" in params:
        kwargs["progress_cb"] = progress_cb
    if minimal is not None and "minimal" in params:
        kwargs["minimal"] = minimal
    return fn(*args, **kwargs)


def _emit(cb, done: int, total: int, phase: str) -> None:
    if cb is not None:
        try:
            cb(int(done), int(total), phase)
        except Exception:
            pass


_CONTRACT_FUT_RE = re.compile(r"^([A-Z0-9]+)-(\d{4})([FGHJKMNQUVXZ])$")
_MONTH_CODES = {
    "F": 1, "G": 2, "H": 3, "J": 4, "K": 5, "M": 6,
    "N": 7, "Q": 8, "U": 9, "V": 10, "X": 11, "Z": 12,
}


def _contract_expiry(symbol: str, instrument) -> date | None:
    """Best available expiry date for a Norgate futures contract: first-notice date if
    available, otherwise the last calendar day of the contract month encoded in the symbol."""
    if instrument is not None and getattr(instrument, "last_trade_date", None):
        try:
            val = instrument.last_trade_date
            if isinstance(val, date):
                return val
            return date.fromisoformat(str(val)[:10])
        except Exception:
            pass
    m = _CONTRACT_FUT_RE.match(symbol.strip().upper())
    if not m:
        return None
    year = int(m.group(2))
    month = _MONTH_CODES[m.group(3)]
    # No first-notice date available (common for equity-index futures like ES): use the
    # standard third-Friday-of-contract-month expiry convention as the proxy.
    first_weekday = date(year, month, 1).weekday()  # Mon=0 .. Fri=4
    first_friday = 1 + ((4 - first_weekday) % 7)
    return date(year, month, first_friday + 14)


def _expand_continuous_weights(
    source,
    weights_by_signal: Mapping[pd.Timestamp, Mapping[str, float]],
    trading_days: list[pd.Timestamp],
    raw_bars: dict[str, pd.DataFrame],
    instruments: dict[str, Any],
    *,
    contract_offset: int,
    roll_days_before_expiry: int,
    start: date,
    end: date,
    progress_cb=None,
) -> tuple[
    dict[pd.Timestamp, dict[str, float]],
    dict[str, pd.DataFrame],
    dict[str, Any],
    dict[pd.Timestamp, list[tuple[str, str]]],
    dict[str, Any],
]:
    """Resolve continuous futures aliases (e.g. `&ES`) in strategy target weights to actual
    dated contracts using roll configuration (`contract_offset`: 0=front, 1=next deferred, ...;
    roll before expiry/first-notice by `roll_days_before_expiry` calendar days).  Returns
    updated weights/bars/instruments, per-day roll events (old->new) and a diagnostic summary."""
    aliases = sorted({
        sym for weights in weights_by_signal.values() for sym in weights if sym.startswith("&")
    })
    if not aliases:
        return (
            {pd.Timestamp(k): dict(v) for k, v in weights_by_signal.items()},
            raw_bars, instruments, {}, {},
        )
    days_sorted = sorted(pd.Timestamp(d) for d in trading_days)
    next_day = {days_sorted[i]: days_sorted[i + 1] for i in range(len(days_sorted) - 1)}
    weights_new: dict[pd.Timestamp, dict[str, float]] = {
        pd.Timestamp(k): dict(v) for k, v in weights_by_signal.items()
    }
    raw_bars = dict(raw_bars)
    instruments = dict(instruments)
    roll_events: dict[pd.Timestamp, list[tuple[str, str]]] = {}
    summary: dict[str, Any] = {}
    offset = max(0, int(contract_offset))
    days_before = max(0, int(roll_days_before_expiry))
    start_floor = start - timedelta(days=120)
    end_ceiling = end + timedelta(days=3 * 365)

    for alias in aliases:
        market = alias[1:].split("_")[0].upper()
        list_fn = getattr(source, "list_futures_contracts", None)
        contracts = list(list_fn(market)) if list_fn is not None else []
        if not contracts:
            raise ValueError(
                f"Continuous futures alias {alias!r} needs a Norgate futures contract list for "
                f"market {market!r}; none returned (check entitlement/symbol)."
            )
        def def_alias(done, total, phase, _a=alias):
            _emit(progress_cb, done, total, f"{_a}: Resolving roll schedule — {phase}")
        candidates = []
        for c in contracts:
            m = _CONTRACT_FUT_RE.match(c.strip().upper())
            if not m:
                continue
            year = int(m.group(2))
            month = _MONTH_CODES[m.group(3)]
            exp = date(year, month, calendar.monthrange(year, month)[1])
            if start_floor <= exp <= end_ceiling:
                candidates.append(c)
        if not candidates:
            raise ValueError(f"No dated contracts found for continuous alias {alias!r} ({market})")
        missing_meta = [c for c in candidates if c not in instruments]
        meta = {}
        if missing_meta:
            try:
                meta = _invoke_source(
                    source.load_instruments_bulk, missing_meta, minimal=True,
                    progress_cb=def_alias,
                )
            except TypeError:
                meta = _invoke_source(source.load_instruments_bulk, missing_meta, progress_cb=def_alias)
        contract_list = []
        for c in candidates:
            inst = instruments.get(c) or meta.get(c)
            if inst is None:
                continue
            exp = _contract_expiry(c, inst)
            if exp is None:
                continue
            contract_list.append((exp, c, inst))
            instruments[c] = inst
        if not contract_list:
            raise ValueError(f"Could not load Norgate metadata for {market} futures contracts")
        contract_list.sort(key=lambda item: (item[0], item[1]))

        def eligible_on(day_ts: pd.Timestamp) -> list[tuple[date, str]]:
            d = day_ts.date() if hasattr(day_ts, "date") else day_ts
            eligible = [
                (exp, sym) for exp, sym, _inst in contract_list
                if (exp - timedelta(days=days_before)) > d and exp >= d
            ]
            eligible.sort(key=lambda item: (item[0], item[1]))
            return eligible

        # Stateful selection: the initial contract is the `contract_offset`-th nearest
        # eligible contract (0 = front, 1 = next deferred, ... -> longer-dated preference).
        # Stay in it until it enters its roll window, then move to the next eligible contract
        # (which is again the nearest one from that point on).
        sel_by_day: dict[pd.Timestamp, str | None] = {}
        current_contract: str | None = None
        for ts in days_sorted:
            eligible = eligible_on(ts)
            eligible_syms = [sym for _, sym in eligible]
            if current_contract is not None and current_contract in eligible_syms:
                sel_by_day[ts] = current_contract
                continue
            if not eligible:
                sel_by_day[ts] = None
                current_contract = None
                continue
            if current_contract is None:
                pick = eligible[min(offset, len(eligible) - 1)][1]
            else:
                # Current contract entered its roll window (or disappeared): roll to the
                # nearest eligible contract, not skip another deferred tenor.
                pick = eligible[0][1]
            sel_by_day[ts] = pick
            current_contract = pick
        selected_syms = sorted({s for s in sel_by_day.values() if s})
        missing_inst = [s for s in selected_syms if s not in instruments]
        if missing_inst:
            more = _invoke_source(source.load_instruments_bulk, missing_inst, minimal=True, progress_cb=def_alias)
            instruments.update(more)
        missing_bars = [s for s in selected_syms if s not in raw_bars or raw_bars[s].empty]
        if missing_bars:
            fetched = _invoke_source(
                source.load_bars_bulk, missing_bars, max(start - timedelta(days=10), start_floor),
                end, progress_cb=def_alias,
            )
            for sym, df in fetched.items():
                if df is not None and not df.empty:
                    raw_bars[sym] = df

        # Map alias target weights to the dated contract selected for the execution day.
        for sig_ts, weights in list(weights_new.items()):
            if alias not in weights:
                continue
            w = weights.pop(alias)
            exec_ts = next_day.get(sig_ts, sig_ts)
            contract = sel_by_day.get(exec_ts)
            if contract is None and exec_ts not in sel_by_day:
                eligible = eligible_on(exec_ts)
                if eligible:
                    contract = eligible[min(offset, len(eligible) - 1)][1]
            if contract is not None:
                weights[contract] = weights.get(contract, 0.0) + w

        rolls = []
        prev = None
        for ts in days_sorted:
            cur = sel_by_day.get(ts)
            if prev is not None and cur is not None and cur != prev:
                roll_events.setdefault(ts, []).append((prev, cur))
                rolls.append({"date": ts.date().isoformat(), "from": prev, "to": cur})
            prev = cur
        summary[alias] = {
            "market": market,
            "contract_offset": offset,
            "roll_days_before_expiry": days_before,
            "contracts_used": selected_syms,
            "rolls": rolls,
        }
        _emit(progress_cb, 1, 1, f"{alias}: Roll schedule resolved ({len(rolls)} roll(s))")
    # Drop continuous aliases from target weights completely if they have no contract mapping.
    for weights in weights_new.values():
        for alias in list(weights):
            if alias.startswith("&"):
                weights.pop(alias, None)
    return weights_new, raw_bars, instruments, roll_events, summary


def _annotate_index_removals(result: SimulationResult, membership, index_name: str | None) -> None:
    """Tag equity sells of names no longer in the point-in-time index as forced index exits."""
    if not membership or not index_name:
        return
    ordered = sorted(membership)
    ts_ordered = [pd.Timestamp(d) for d in ordered]
    def member(symbol: str, day: date) -> bool:
        pos = bisect_right(ts_ordered, pd.Timestamp(day).normalize()) - 1
        if pos < 0:
            return False
        return symbol in membership[ordered[pos]]
    for fill in result.fills:
        if fill.asset_class != "equity" or fill.side.upper() != "SELL":
            continue
        if not member(fill.symbol, fill.date):
            result.events.append({
                "date": fill.date.isoformat() if hasattr(fill.date, "isoformat") else str(fill.date),
                "event": "index_removal_exit",
                "symbol": fill.symbol,
                "quantity": float(fill.quantity),
                "price": float(fill.fill_price),
                "index": index_name,
            })


def _prepare_universe(
    source: NorgateLiveSource,
    *,
    symbols: list[str] | None,
    universe_index: str | None,
    start: date,
    end: date,
    fetch_start: date,
    progress_cb=None,
) -> _PreparedUniverse:
    if universe_index:
        roster = source.index_roster(universe_index)
    else:
        roster = list(symbols or [])
    if not roster:
        raise ValueError("Universe resolved to zero symbols")
    raw_bars = _invoke_source(
        source.load_bars_bulk, roster, fetch_start, end, progress_cb=progress_cb
    )
    raw_bars = {s: df for s, df in raw_bars.items() if df is not None and not df.empty}
    if not raw_bars:
        raise ValueError("Norgate returned no price data for the requested universe/window")
    signal_bars = {s: strategy_signal_bars(df) for s, df in raw_bars.items()}
    instruments = _invoke_source(
        source.load_instruments_bulk, roster, minimal=True, progress_cb=progress_cb
    )
    instruments = {
        s: inst for s, inst in instruments.items() if s in raw_bars and inst is not None
    }
    if not instruments:
        raise ValueError("No supported tradable instruments found for the requested universe")
    raw_bars = {s: df for s, df in raw_bars.items() if s in instruments}
    signal_bars = {s: df for s, df in signal_bars.items() if s in raw_bars}
    membership: dict[date, set[str]] | None = None
    membership_frame = None
    if universe_index:
        membership = _invoke_source(
            source.load_index_membership,
            universe_index, roster, fetch_start, end,
            progress_cb=progress_cb,
        )
        membership_frame = membership_map_to_frame(membership, roster)
    return _PreparedUniverse(
        raw_bars=raw_bars,
        signal_bars=signal_bars,
        instruments=instruments,
        roster=roster,
        membership=membership,
        membership_frame=membership_frame,
    )


def _strategy_weights(
    request_code: str,
    prepared: _PreparedUniverse,
    *,
    symbols: list[str] | None,
    universe_index: str | None,
    start: date,
    end: date,
    lookback_days: int,
    rebalance_freq: str,
    progress_cb=None,
) -> tuple[dict[pd.Timestamp, dict[str, float]], list[pd.Timestamp], Any]:
    feed = InMemorySignalFeed(
        prepared.signal_bars,
        roster=prepared.roster,
        index_name=universe_index,
        membership_frame=prepared.membership_frame,
    )
    records, run_diag = run_strategy_code(
        request_code,
        feed,  # type: ignore[arg-type] - structural DataFeed protocol
        symbols=None if universe_index else list(symbols or []),
        start=start,
        end=end,
        universe_index=universe_index,
        lookback_days=lookback_days,
        # Index-universe runs expose only current point-in-time constituents to the strategy;
        # a name that leaves the index disappears from snapshot.bars, so the strategy stops
        # targeting it and the simulator sells the residual holding at the next T+1 close
        # (execution still permits exits from non-members). Keeping departed names visible here
        # made equal-weight strategies keep allocating to them and generated repeated
        # blocked-buy rejections on every rebalance after a reconstitution.
        enforce_membership_eligibility=False,
        progress_cb=progress_cb,
        rebalance_frequency=rebalance_freq,
    )
    if not records:
        raise ValueError("Strategy produced no rebalance records")
    # The simulator needs the full trading-day calendar (for T+1 execution and daily NAV),
    # even though weekly/monthly strategies only produce signal records on decision days.
    start_ts = pd.Timestamp(start).normalize()
    end_ts = pd.Timestamp(end).normalize()
    all_days: set[pd.Timestamp] = set()
    for df in prepared.signal_bars.values():
        if df is None or df.empty:
            continue
        idx = pd.DatetimeIndex(pd.to_datetime(df.index).normalize())
        all_days.update(idx[(idx >= start_ts) & (idx <= end_ts)])
    trading_days = sorted(all_days) if all_days else sorted(pd.Timestamp(r["date"]) for r in records)
    weights_by_signal = _filter_rebalance_days(records, rebalance_freq)
    return weights_by_signal, trading_days, run_diag


def _load_fx_and_rates(
    source: NorgateLiveSource,
    *,
    base: str,
    instruments: Mapping[str, Any],
    start: date,
    end: date,
    fx_symbols: Mapping[str, str],
    policy_rate_symbols: Mapping[str, str],
    progress_cb=None,
) -> tuple[dict[str, pd.Series], dict[str, pd.Series], dict[str, str], dict[str, str]]:
    currencies = {inst.currency for inst in instruments.values()} - {base}
    fx_rates: dict[str, pd.Series] = {}
    used_fx: dict[str, str] = {}
    if currencies:
        pairs = {ccy: fx_symbols.get(ccy) or default_fx_symbol(ccy, base) for ccy in sorted(currencies)}
        used_fx = pairs
        fx_rates = _invoke_source(
            source.load_fx_series, pairs, start, end, progress_cb=progress_cb
        )
        missing = sorted(ccy for ccy in currencies if ccy not in fx_rates or fx_rates[ccy].empty)
        if missing:
            raise ValueError(
                f"FX series unavailable for {missing} (base {base}, pairs tried {pairs}). "
                "This requires a Norgate Forex entitlement or explicit fx_symbols."
            )
    requested = {ccy.upper(): sym for ccy, sym in policy_rate_symbols.items()}
    used_rate_symbols: dict[str, str] = dict(requested)
    if not used_rate_symbols:
        defaults = {"USD": "%FFYE", "CAD": "%CACRT"}
        needed = {base} | {inst.currency for inst in instruments.values()}
        used_rate_symbols = {c: defaults[c] for c in sorted(needed) if c in defaults}
    policy_rates: dict[str, pd.Series] = {}
    for ccy, sym in used_rate_symbols.items():
        try:
            bars = source.fetch_bars(sym, start, end)
        except Exception:
            bars = None
        if bars is not None and not bars.empty and "close" in bars.columns:
            policy_rates[ccy] = norgate_rate_series_to_decimal(bars["close"])
    used_rates = {c: s for c, s in used_rate_symbols.items() if c in policy_rates}
    return fx_rates, policy_rates, used_fx, used_rates


def _simulation_config(
    base_currency: str,
    initial_capital: float,
    execution: ExecutionConfig,
    *,
    cash_parking_spread: float,
    margin_spread: float,
    fx_spread_bps: float,
    allow_margin: bool,
    allow_revolver: bool = True,
    min_cash_pct: float = 0.02,
    mer_annual: float,
    default_policy_rate: float,
    auto_repay_margin: bool,
    delisting_grace_sessions: int,
    delisting_haircut_bps: float,
    short_collateral_ratio: float = 1.02,
    short_borrow_bps: float = 30.0,
    cash_sweep_enabled: bool = True,
) -> SimulationConfig:
    return SimulationConfig(
        base_currency=base_currency,
        initial_capital=initial_capital,
        execution=execution,
        cash_parking_spread=cash_parking_spread,
        margin_spread=margin_spread,
        fx_spread_bps=fx_spread_bps,
        allow_margin=allow_margin,
        allow_revolver=allow_revolver,
        min_cash_pct=min_cash_pct,
        mer_annual=mer_annual,
        default_policy_rate=default_policy_rate,
        auto_repay_margin=auto_repay_margin,
        delisting_grace_sessions=delisting_grace_sessions,
        delisting_haircut_bps=delisting_haircut_bps,
        short_collateral_ratio=short_collateral_ratio,
        short_borrow_bps=short_borrow_bps,
        cash_sweep_enabled=cash_sweep_enabled,
    )


def _attach_execution_capacity_diagnostics(result: SimulationResult) -> None:
    """Summarize how invested the book actually was and why orders were clipped/expired.

    Capacity-constrained universes (e.g. a $10m mandate in low-volatility small caps under a
    3% ADV cap and short residual expiry) can legitimately end up mostly in cash; surfacing this
    in diagnostics keeps a low-volatility-looking flat NAV explainable instead of mysterious.
    """
    exposure = getattr(result, "exposure", None)
    avg_gross = max_gross = avg_cash = None
    if exposure is not None and not exposure.empty and "nav" in exposure.columns:
        nav = pd.to_numeric(exposure["nav"], errors="coerce").replace(0, float("nan"))
        if "gross_exposure" in exposure.columns:
            gross = pd.to_numeric(exposure["gross_exposure"], errors="coerce") / nav
            gross = gross.dropna()
            if not gross.empty:
                avg_gross = float(gross.mean())
                max_gross = float(gross.max())
        if "cash" in exposure.columns:
            cash = (pd.to_numeric(exposure["cash"], errors="coerce") / nav).dropna()
            if not cash.empty:
                avg_cash = float(cash.mean())
    events = getattr(result, "events", None) or []
    rejected = getattr(result, "rejected", None) or []
    capped = sum(1 for e in events if str(e.get("event")) == "capped")
    expired = sum(1 for r in rejected if str(getattr(r, "reason", "")) == "residual_expired")
    below_adv = sum(
        1 for r in rejected if str(getattr(r, "reason", "")) == "below_min_adv_dollars"
    )
    fills = len(getattr(result, "fills", None) or [])
    capacity_limited = bool(
        fills > 0 and avg_gross is not None and avg_gross < 0.60
    )
    result.diagnostics["execution_capacity"] = {
        "avg_gross_exposure_pct_nav": avg_gross,
        "max_gross_exposure_pct_nav": max_gross,
        "avg_cash_pct_nav": avg_cash,
        "orders_capped": capped,
        "residual_orders_expired": expired,
        "below_min_adv_rejections": below_adv,
        "capacity_limited": capacity_limited,
    }


def run_accounting_backtest(
    request: AccountingBacktestRequestData,
    *,
    source: NorgateLiveSource | None = None,
    progress_cb=None,
) -> SimulationResult:
    if bool(request.symbols) == bool(request.universe_index):
        raise ValueError("Provide exactly one of `symbols` or `universe_index`")
    source = source or NorgateLiveSource(max_workers=request.max_workers)
    base = request.base_currency.upper()
    settings = load_settings()

    _on_rebalance, code_warmup_days, code_rebalance_frequency, _grid, _margin = (
        compile_on_rebalance(request.code)
    )
    lookback_days = max(request.lookback_days, code_warmup_days)
    rebalance_freq = (
        request.rebalance_frequency or code_rebalance_frequency or settings.rebalance_frequency
    )
    requested_start = request.start
    fetch_start = requested_start - timedelta(days=lookback_days)
    prepared = _prepare_universe(
        source,
        symbols=request.symbols,
        universe_index=request.universe_index,
        start=requested_start,
        end=request.end,
        fetch_start=fetch_start,
        progress_cb=progress_cb,
    )
    coverage_start = coverage_start_from_bars(prepared.raw_bars)
    warmup_resolution = resolve_effective_start(
        requested_start, coverage_start, lookback_days
    )
    effective_start = warmup_resolution.effective_start
    if effective_start >= request.end:
        raise ValueError(
            f"Not enough price history for {lookback_days} calendar days of warmup: "
            f"data coverage begins {coverage_start}, so the earliest valid start is "
            f"{effective_start}, on/after the requested end {request.end}. Choose a later "
            f"end date or reduce WARMUP_DAYS/lookback_days."
        )
    weights_by_signal, trading_days, run_diag = _strategy_weights(
        request.code,
        prepared,
        symbols=request.symbols,
        universe_index=request.universe_index,
        start=effective_start,
        end=request.end,
        lookback_days=lookback_days,
        rebalance_freq=rebalance_freq,
        progress_cb=progress_cb,
    )
    if request.max_gross_leverage is not None:
        weights_by_signal = {
            day: _scale_weights(w, request.max_gross_leverage, request.min_cash_pct)
            for day, w in weights_by_signal.items()
        }
    weights_by_signal, raw_bars, instruments, roll_events, roll_summary = _expand_continuous_weights(
        source, weights_by_signal, trading_days, prepared.raw_bars, prepared.instruments,
        contract_offset=request.futures_contract_offset,
        roll_days_before_expiry=request.futures_roll_days_before_expiry,
        start=effective_start, end=request.end, progress_cb=progress_cb,
    )
    fx_rates, policy_rates, used_fx, used_rates = _load_fx_and_rates(
        source,
        base=base,
        instruments=instruments,
        start=effective_start,
        end=request.end,
        fx_symbols=request.fx_symbols,
        policy_rate_symbols=request.policy_rate_symbols,
        progress_cb=progress_cb,
    )
    sim_cfg = _simulation_config(
        base,
        request.initial_capital,
        request.execution,
        cash_parking_spread=request.cash_parking_spread,
        margin_spread=request.margin_spread,
        fx_spread_bps=request.fx_spread_bps,
        allow_margin=request.allow_margin,
        allow_revolver=request.allow_revolver,
        min_cash_pct=request.min_cash_pct,
        mer_annual=request.mer_annual,
        default_policy_rate=request.default_policy_rate,
        auto_repay_margin=request.auto_repay_margin,
        delisting_grace_sessions=request.delisting_grace_sessions,
        delisting_haircut_bps=request.delisting_haircut_bps,
        short_collateral_ratio=request.short_collateral_ratio,
        short_borrow_bps=request.short_borrow_bps,
        cash_sweep_enabled=request.cash_sweep_enabled,
    )
    result = AccountingBacktestEngine(sim_cfg).run(
        weights_by_signal=weights_by_signal,
        trading_days=trading_days,
        bars_by_symbol=raw_bars,
        instruments=InstrumentMaster(instruments),
        fx_rates=fx_rates,
        policy_rates=policy_rates,
        index_membership=membership_lookup_from_map(prepared.membership),
        progress_cb=progress_cb,
        roll_events=roll_events,
    )
    if run_diag is not None:
        result.diagnostics["strategy_runner"] = {
            "elapsed_seconds": run_diag.elapsed_seconds,
            "total_rebalance_days": run_diag.total_rebalance_days,
            "empty_weight_days": run_diag.empty_weight_days,
            "effective_lookback_days": run_diag.effective_lookback_days,
        }
    result.diagnostics["warmup"] = warmup_resolution.as_dict()
    result.diagnostics["policy_rate_symbols_used"] = used_rates
    result.diagnostics["policy_rate_symbols_missing"] = [
        ccy for ccy in request.policy_rate_symbols if ccy.upper() not in used_rates
    ]
    result.diagnostics["fx_symbols_used"] = used_fx
    if request.applied_strategy_settings:
        result.diagnostics["strategy_settings_overrides"] = request.applied_strategy_settings
    if roll_summary:
        result.diagnostics["futures_rolls"] = roll_summary
    _annotate_index_removals(result, prepared.membership, request.universe_index)
    _attach_index_benchmark(
        result, source, request.universe_index, effective_start, request.end
    )
    _attach_execution_capacity_diagnostics(result)
    return result


# ---------------------------------------------------------------------------------------------
# Multi-sleeve portfolio builder + optimizer
# ---------------------------------------------------------------------------------------------
@dataclass
class SleeveRequestData:
    name: str
    code: str
    symbols: list[str] | None = None
    universe_index: str | None = None
    weight: float = 1.0


@dataclass
class MultiSleeveRequestData:
    sleeves: list[SleeveRequestData]
    start: date
    end: date
    lookback_days: int = 0
    rebalance_frequency: str | None = None
    base_currency: str = "USD"
    initial_capital: float = 1_000_000.0
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    cash_parking_spread: float = 0.0
    margin_spread: float = 0.01
    fx_spread_bps: float = 5.0
    allow_margin: bool = True
    allow_revolver: bool = True
    mer_annual: float = 0.0
    default_policy_rate: float = 0.0
    policy_rate_symbols: dict[str, str] = field(default_factory=dict)
    fx_symbols: dict[str, str] = field(default_factory=dict)
    max_workers: int = 8
    auto_repay_margin: bool = True
    delisting_grace_sessions: int = 5
    delisting_haircut_bps: float = 1000.0
    short_collateral_ratio: float = 1.02
    short_borrow_bps: float = 30.0
    cash_sweep_enabled: bool = True
    futures_contract_offset: int = 0
    futures_roll_days_before_expiry: int = 5
    max_gross_leverage: float | None = None
    min_cash_pct: float = 0.02
    optimize_mode: str = "blend"  # blend | risk_aversion | target_te
    risk_aversion: float = 5.0
    target_tracking_error: float = 0.10
    bounds: dict[str, tuple[float, float]] = field(default_factory=dict)
    allocation_rebalance_frequency: str = "monthly"
    applied_sleeve_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def from_settings(
        cls,
        settings: EngineSettings,
        *,
        sleeves: list[SleeveRequestData],
        start: date,
        end: date,
        lookback_days: int = 0,
        rebalance_frequency: str | None = None,
        optimize_mode: str = "blend",
        risk_aversion: float = 5.0,
        target_tracking_error: float = 0.10,
        bounds: dict[str, tuple[float, float]] | None = None,
        allocation_rebalance_frequency: str = "monthly",
    ) -> "MultiSleeveRequestData":
        # Parse per-sleeve overrides.  For a single-sleeve book the strategy's full settings
        # overrides apply to that run (without touching global Settings).  For multi-sleeve
        # books the book-level execution/cash config stays the global Settings; each sleeve
        # still controls its own signal timing (frequency / warmup / lookback) in code.
        parsed: dict[str, StrategyOverrides] = {}
        applied: dict[str, dict[str, Any]] = {}
        for sleeve in sleeves:
            ov = parse_strategy_overrides(sleeve.code)
            parsed[sleeve.name] = ov
            if not ov.is_empty():
                applied[sleeve.name] = ov.as_dict()
        effective = settings
        extra_lookback = max(
            [lookback_days]
            + [ov.warmup_days or 0 for ov in parsed.values()]
            + [ov.lookback_days or 0 for ov in parsed.values()]
        )
        if len(sleeves) == 1:
            only = parsed.get(sleeves[0].name)
            if only is not None and only.settings:
                effective = EngineSettings.model_validate(
                    apply_overrides_to_settings_dict(settings.model_dump(), only)
                )
        sim = default_simulation_config(effective)
        single_freq = None
        if len(sleeves) == 1:
            single_freq = parsed[sleeves[0].name].rebalance_frequency
        return cls(
            sleeves=sleeves,
            start=start,
            end=end,
            lookback_days=extra_lookback,
            rebalance_frequency=(
                single_freq or rebalance_frequency or effective.rebalance_frequency
            ),
            base_currency=sim.base_currency,
            initial_capital=sim.initial_capital,
            execution=sim.execution,
            cash_parking_spread=sim.cash_parking_spread,
            margin_spread=sim.margin_spread,
            fx_spread_bps=sim.fx_spread_bps,
            allow_margin=sim.allow_margin,
            allow_revolver=effective.allow_revolver,
            mer_annual=sim.mer_annual,
            default_policy_rate=sim.default_policy_rate,
            policy_rate_symbols=dict(effective.policy_rate_symbols),
            fx_symbols=dict(effective.fx_symbols),
            max_workers=max(1, int(effective.norgate_max_workers)),
            auto_repay_margin=sim.auto_repay_margin,
            delisting_grace_sessions=sim.delisting_grace_sessions,
            delisting_haircut_bps=sim.delisting_haircut_bps,
            short_collateral_ratio=effective.short_collateral_ratio,
            short_borrow_bps=effective.short_borrow_bps,
            cash_sweep_enabled=effective.cash_sweep_enabled,
            futures_contract_offset=effective.futures_contract_offset,
            futures_roll_days_before_expiry=effective.futures_roll_days_before_expiry,
            max_gross_leverage=effective.max_gross_leverage,
            min_cash_pct=effective.min_cash_pct,
            optimize_mode=optimize_mode,
            risk_aversion=risk_aversion,
            target_tracking_error=target_tracking_error,
            bounds=dict(bounds or {}),
            allocation_rebalance_frequency=allocation_rebalance_frequency,
            applied_sleeve_overrides=applied,
        )


def _carry_weights_series(
    sleeve_weights: list[dict[pd.Timestamp, dict[str, float]]],
    all_days: list[pd.Timestamp],
) -> list[dict[pd.Timestamp, dict[str, float]]]:
    """Forward-fill each sleeve's latest target weights onto the union trading-day axis."""
    out: list[dict[pd.Timestamp, dict[str, float]]] = []
    for weights in sleeve_weights:
        ordered = sorted(weights)
        carried: dict[pd.Timestamp, dict[str, float]] = {}
        current: dict[str, float] = {}
        idx = 0
        for day in all_days:
            while idx < len(ordered) and ordered[idx] <= day:
                current = weights[ordered[idx]]
                idx += 1
            carried[day] = dict(current)
        out.append(carried)
    return out


def _combine_sleeves(
    sleeve_weights: list[dict[pd.Timestamp, dict[str, float]]],
    allocations: list[float],
    trading_days: list[pd.Timestamp] | None = None,
) -> tuple[dict[pd.Timestamp, dict[str, float]], list[pd.Timestamp]]:
    """Combine sleeve signal weights onto the full trading-day axis.

    `trading_days` must be the union of every sleeve's full trading-day calendar (not just its
    periodic rebalance signal dates), so the simulator's T+1 execution mapping is always the
    next trading day -- even for a portfolio whose sleeves all rebalance monthly/weekly. When
    omitted, falls back to the union of signal dates for backwards-compatible callers."""
    if trading_days is not None:
        days = sorted({pd.Timestamp(d).normalize() for d in trading_days})
    else:
        days = sorted({pd.Timestamp(d).normalize() for w in sleeve_weights for d in w})
    if not days:
        raise ValueError("No rebalance days produced by any sleeve")
    filled = _carry_weights_series(sleeve_weights, days)
    combined: dict[pd.Timestamp, dict[str, float]] = {}
    for i, day in enumerate(days):
        weights: dict[str, float] = {}
        for sleeve_i, sleeve_map in enumerate(filled):
            alloc = allocations[sleeve_i]
            if alloc == 0:
                continue
            for sym, w in sleeve_map[day].items():
                weights[sym] = weights.get(sym, 0.0) + alloc * float(w)
        combined[day] = weights
    return combined, days


def _combine_sleeves_schedule(
    sleeve_weights: list[dict[pd.Timestamp, dict[str, float]]],
    allocations_by_day: Mapping[pd.Timestamp, list[float]],
    trading_days: list[pd.Timestamp],
) -> tuple[dict[pd.Timestamp, dict[str, float]], list[pd.Timestamp]]:
    """Combine sleeve signal weights using a time-varying per-day allocation vector.

    Each sleeve's target weights are carried forward onto the full union trading-day calendar,
    then multiplied by that day's ex-ante sleeve allocation schedule. The simulator maps signal
    day T to the next trading day's close (T+1), so allocations solved from returns through T
    execute at T+1 close with no lookahead.
    """
    days = sorted({pd.Timestamp(d).normalize() for d in trading_days})
    if not days:
        raise ValueError("No rebalance days produced by any sleeve")
    filled = _carry_weights_series(sleeve_weights, days)
    combined: dict[pd.Timestamp, dict[str, float]] = {}
    for day in days:
        allocs = allocations_by_day.get(day) or []
        weights: dict[str, float] = {}
        for sleeve_i, sleeve_map in enumerate(filled):
            alloc = float(allocs[sleeve_i]) if sleeve_i < len(allocs) else 0.0
            if alloc == 0:
                continue
            for sym, w in sleeve_map[day].items():
                weights[sym] = weights.get(sym, 0.0) + alloc * float(w)
        combined[day] = weights
    return combined, days


def _initial_optimizer_weights(
    request: "MultiSleeveRequestData",
    bounds: Mapping[str, tuple[float, float]],
    max_gross_leverage: float,
) -> dict[str, float]:
    """Seed/fallback allocation from the saved sleeve weights, clipped to bounds and gross cap."""
    names = [s.name for s in request.sleeves]
    raw: dict[str, float] = {}
    for sleeve in request.sleeves:
        lo, hi = bounds.get(sleeve.name, (0.0, 1.0))
        raw[sleeve.name] = max(float(lo), min(float(hi), float(sleeve.weight)))
    gross = sum(abs(v) for v in raw.values())
    if gross <= 1e-12:
        # No usable input weights: use equal positive midpoints inside bounds, scaled to cap.
        for name in names:
            lo, hi = bounds.get(name, (0.0, 1.0))
            raw[name] = max(float(lo), min(float(hi), (float(lo) + float(hi)) / 2.0))
        gross = sum(abs(v) for v in raw.values())
    if gross > max_gross_leverage > 0:
        scale = max_gross_leverage / gross
        raw = {name: value * scale for name, value in raw.items()}
    return {name: float(raw.get(name, 0.0)) for name in names}


def _sleeve_fundamental_law_stats(
    prepared: "_PreparedUniverse",
    weights_by_signal: Mapping[pd.Timestamp, Mapping[str, float]],
) -> dict[str, float | None]:
    """Approximate IC / breadth / implied IR for one sleeve from its signal weights and
    CAPITAL-adjusted signal close history. Accounting timing: signal day T -> T+1 close
    execution, so the forward close-to-close return is T+1 -> T+2 (pct_change shift -2)."""
    out: dict[str, float | None] = {
        "information_coefficient": None,
        "breadth": None,
        "effective_breadth": None,
        "implied_information_ratio": None,
    }
    if not weights_by_signal:
        return out
    try:
        rows = {
            pd.Timestamp(d).normalize(): pd.Series(
                {str(k): float(v) for k, v in w.items()}, dtype=float
            )
            for d, w in weights_by_signal.items()
        }
        weights_history = pd.DataFrame(rows).T.fillna(0.0).sort_index()
        if weights_history.empty:
            return out
        syms = list(weights_history.columns)
        closes = {}
        for sym in syms:
            df = prepared.signal_bars.get(sym)
            if df is None or df.empty or "close" not in df.columns:
                continue
            c = pd.to_numeric(df["close"], errors="coerce").dropna().astype(float)
            if c.empty:
                continue
            c.index = pd.to_datetime(c.index).normalize()
            closes[sym] = c[~c.index.duplicated(keep="last")].sort_index()
        if closes:
            close_df = pd.DataFrame(closes).sort_index()
            forward = close_df.pct_change(fill_method=None).shift(-2)
            forward = forward.reindex(weights_history.index)
            ic = information_coefficient(weights_history, forward)
        else:
            ic = None
        br = breadth(weights_history)
        eff_br = effective_breadth(weights_history)
        out = {
            "information_coefficient": float(ic) if ic is not None else None,
            "breadth": float(br) if br is not None else None,
            "effective_breadth": float(eff_br) if eff_br is not None else None,
            "implied_information_ratio": fundamental_law_ir(ic, br, tc=1.0),
        }
    except Exception:  # noqa: BLE001 - diagnostics are additive, never fail optimization
        pass
    return out


def _run_sleeves_and_combine(
    request: MultiSleeveRequestData,
    *,
    source: NorgateLiveSource,
    optimize: bool,
    progress_cb=None,
) -> tuple[SimulationResult, dict[str, Any]]:
    if not request.sleeves:
        raise ValueError("At least one sleeve is required")
    settings = load_settings()
    base = request.base_currency.upper()

    warmups: list[int] = []
    compiled: list[tuple[Any, int, str | None, StrategyOverrides]] = []
    for sleeve in request.sleeves:
        if bool(sleeve.symbols) == bool(sleeve.universe_index):
            raise ValueError(f"Sleeve {sleeve.name!r}: provide exactly one of symbols/universe_index")
        _fn, warmup, freq, _grid, _margin = compile_on_rebalance(sleeve.code)
        ov = parse_strategy_overrides(sleeve.code)
        effective_warmup = max(
            warmup, ov.warmup_days or 0, ov.lookback_days or 0
        )
        compiled.append((sleeve, effective_warmup, freq, ov))
        warmups.append(effective_warmup)
    lookback_days = max([request.lookback_days, *warmups] or [0])
    fetch_start = request.start - timedelta(days=lookback_days)

    universe_cache: dict[tuple, _PreparedUniverse] = {}
    sleeve_weights: list[dict[pd.Timestamp, dict[str, float]]] = []
    sleeve_diags: list[dict[str, Any]] = []
    all_raw_bars: dict[str, pd.DataFrame] = {}
    all_instruments: dict[str, Any] = {}
    membership_for_execution = None
    membership_index_used: str | None = None
    all_universes_same_index = True
    prepared_by_sleeve: list[_PreparedUniverse] = []

    # Pass 1: prepare each distinct sleeve universe (shared cache) so we can determine the
    # earliest effective start that gives every sleeve enough warmup history.
    for sleeve, _warmup, code_freq, sleeve_ov in compiled:
        def sleeve_progress(done, total, phase, _name=sleeve.name, _cb=progress_cb):
            _emit(_cb, done, total, f"{_name}: {phase}")

        key = (
            ("index", sleeve.universe_index)
            if sleeve.universe_index
            else ("symbols", tuple(sorted(sleeve.symbols or [])))
        )
        prepared = universe_cache.get(key)
        if prepared is None:
            prepared = _prepare_universe(
                source,
                symbols=sleeve.symbols,
                universe_index=sleeve.universe_index,
                start=request.start,
                end=request.end,
                fetch_start=fetch_start,
                progress_cb=sleeve_progress,
            )
            universe_cache[key] = prepared
        prepared_by_sleeve.append(prepared)
        all_raw_bars.update(prepared.raw_bars)
        all_instruments.update(prepared.instruments)
        if sleeve.universe_index and membership_index_used is None:
            membership_index_used = sleeve.universe_index
            membership_for_execution = prepared.membership
        elif sleeve.universe_index != membership_index_used:
            all_universes_same_index = False

    sleeve_resolutions = [
        resolve_effective_start(
            request.start, coverage_start_from_bars(prepared.raw_bars), lookback_days
        )
        for prepared in prepared_by_sleeve
    ]
    effective_start = max(
        [request.start] + [r.effective_start for r in sleeve_resolutions]
    )
    if effective_start >= request.end:
        coverages = sorted({
            r.data_coverage_start.isoformat()
            for r in sleeve_resolutions if r.data_coverage_start is not None
        })
        raise ValueError(
            f"Not enough price history for {lookback_days} calendar days of warmup: "
            f"data coverage begins {', '.join(coverages) or 'unknown'}, so the earliest valid "
            f"start is {effective_start}, on/after the requested end {request.end}. Choose a "
            f"later end date or reduce WARMUP_DAYS/lookback_days."
        )

    # Pass 2: evaluate each sleeve with the shared effective start.
    sleeve_trading_days: list[list[pd.Timestamp]] = []
    for idx, (sleeve, _warmup, code_freq, sleeve_ov) in enumerate(compiled):
        prepared = prepared_by_sleeve[idx]

        def sleeve_progress(done, total, phase, _name=sleeve.name, _cb=progress_cb):
            _emit(_cb, done, total, f"{_name}: {phase}")

        freq = (
            sleeve_ov.rebalance_frequency
            or (request.rebalance_frequency if len(request.sleeves) == 1 else None)
            or code_freq
            or settings.rebalance_frequency
        )
        w, days, diag = _strategy_weights(
            sleeve.code,
            prepared,
            symbols=sleeve.symbols,
            universe_index=sleeve.universe_index,
            start=effective_start,
            end=request.end,
            lookback_days=lookback_days,
            rebalance_freq=freq,
            progress_cb=sleeve_progress,
        )
        sleeve_weights.append(w)
        sleeve_trading_days.append(list(days))
        sleeve_diags.append(
            {
                "name": sleeve.name,
                "rebalance_days": len(w),
                "trading_days": len(days),
                "empty_weight_days": getattr(diag, "empty_weight_days", 0),
            }
        )

    if not all_universes_same_index:
        membership_for_execution = None

    allocations = [float(s.weight) for s in request.sleeves]
    optimization_meta: dict[str, Any] = {}
    sim_cfg = _simulation_config(
        base,
        request.initial_capital,
        request.execution,
        cash_parking_spread=request.cash_parking_spread,
        margin_spread=request.margin_spread,
        fx_spread_bps=request.fx_spread_bps,
        allow_margin=request.allow_margin,
        allow_revolver=request.allow_revolver,
        min_cash_pct=request.min_cash_pct,
        mer_annual=request.mer_annual,
        default_policy_rate=request.default_policy_rate,
        auto_repay_margin=request.auto_repay_margin,
        delisting_grace_sessions=request.delisting_grace_sessions,
        delisting_haircut_bps=request.delisting_haircut_bps,
        short_collateral_ratio=request.short_collateral_ratio,
        short_borrow_bps=request.short_borrow_bps,
        cash_sweep_enabled=request.cash_sweep_enabled,
    )
    # Resolve continuous futures aliases for the final blended weights (and note per-sleeve
    # expansion happens before each standalone sleeve simulation in optimization).
    all_trading_days = sorted({pd.Timestamp(d) for sleeve_days in sleeve_trading_days for d in sleeve_days})
    combined_preview, days_preview = _combine_sleeves(sleeve_weights, allocations, all_trading_days)
    _, all_raw_bars, all_instruments, final_roll_events, final_roll_summary = _expand_continuous_weights(
        source, combined_preview, days_preview, all_raw_bars, all_instruments,
        contract_offset=request.futures_contract_offset,
        roll_days_before_expiry=request.futures_roll_days_before_expiry,
        start=effective_start, end=request.end, progress_cb=progress_cb,
    )
    fx_rates, policy_rates, used_fx, used_rates = _load_fx_and_rates(
        source,
        base=base,
        instruments=all_instruments,
        start=effective_start,
        end=request.end,
        fx_symbols=request.fx_symbols,
        policy_rate_symbols=request.policy_rate_symbols,
        progress_cb=progress_cb,
    )

    allocation_schedule: dict[pd.Timestamp, list[float]] | None = None
    if optimize and request.optimize_mode in ("risk_aversion", "target_te"):
        # Run each sleeve standalone through the ledger engine to produce its return stream.
        sleeve_returns: dict[str, pd.Series] = {}
        sleeve_results: dict[str, SimulationResult] = {}
        for i, sleeve in enumerate(request.sleeves):
            prep_i = prepared_by_sleeve[i]
            combined_one, days = _combine_sleeves(
                [sleeve_weights[i]], [1.0], sleeve_trading_days[i]
            )
            if request.max_gross_leverage is not None:
                combined_one = {
                    d: _scale_weights(w, request.max_gross_leverage, request.min_cash_pct)
                    for d, w in combined_one.items()
                }
            combined_one, sleeve_bars, sleeve_inst, sleeve_rolls, _ = _expand_continuous_weights(
                source, combined_one, days, prep_i.raw_bars, prep_i.instruments,
                contract_offset=request.futures_contract_offset,
                roll_days_before_expiry=request.futures_roll_days_before_expiry,
                start=effective_start, end=request.end, progress_cb=None,
            )
            res = AccountingBacktestEngine(sim_cfg).run(
                weights_by_signal=combined_one,
                trading_days=days,
                bars_by_symbol=sleeve_bars,
                instruments=InstrumentMaster(sleeve_inst),
                fx_rates=fx_rates,
                policy_rates=policy_rates,
                index_membership=membership_lookup_from_map(prep_i.membership),
                progress_cb=(lambda done, total, phase, _n=sleeve.name: _emit(progress_cb, done, total, f"Simulating sleeve {_n}")) if progress_cb else None,
                roll_events=sleeve_rolls,
            )
            sleeve_results[sleeve.name] = res
            sleeve_returns[sleeve.name] = res.returns.dropna()
        names = [s.name for s in request.sleeves]
        returns_df = pd.DataFrame(sleeve_returns).dropna(how="all").fillna(0.0)
        aligned_returns = returns_df.reindex(all_trading_days).fillna(0.0)
        if names:
            aligned_returns = aligned_returns[names]
        bounds = {
            s.name: request.bounds.get(s.name, (0.0, 1.0)) for s in request.sleeves
        }
        max_gross = request.max_gross_leverage if request.max_gross_leverage is not None else 1.0
        target_te = float(request.target_tracking_error)
        alloc_freq = getattr(request, "allocation_rebalance_frequency", "monthly") or "monthly"
        benchmark_index = (
            membership_index_used
            if membership_for_execution is not None and all_universes_same_index
            else None
        )
        bench_returns = None
        bench_meta = None
        if benchmark_index:
            bench_returns, bench_meta = _index_benchmark_returns(
                source, benchmark_index, effective_start, request.end, aligned_returns.index
            )
        initial = _initial_optimizer_weights(request, bounds, max_gross)
        previous_weights = dict(initial)
        decision_set = _rebalance_signal_days(all_trading_days, alloc_freq)
        decision_days = [d for d in all_trading_days if d in decision_set]
        if not decision_days and all_trading_days:
            decision_days = [all_trading_days[0]]
        total_decisions = max(len(decision_days), 1)
        _emit(progress_cb, 0, total_decisions, "Optimizing sleeve allocations (walk-forward)")
        weight_history: list[dict[str, Any]] = []
        decision_weights_map: dict[pd.Timestamp, list[float]] = {}
        min_history_obs = 5
        last_basis = "portfolio_volatility"
        last_bench_symbol = bench_meta.get("symbol") if bench_meta else None

        for di, decision_day in enumerate(decision_days):
            # Ex-ante decision uses EX-POST sleeve returns strictly before decision_day; the
            # target weights are then applied on signal day T and execute at T+1 close (no
            # lookahead). The first decision has no history and seeds from the saved weights.
            hist = aligned_returns.loc[aligned_returns.index < decision_day]
            if names:
                hist = hist[names]
            hist_obs = int(len(hist))
            hist_start = hist.index[0].date().isoformat() if hist_obs else None
            hist_end = hist.index[-1].date().isoformat() if hist_obs else None
            decision_weights = pd.Series(previous_weights, index=names, dtype=float)
            reason = "initial_weights"
            ex_ante_te_val: float | None = None
            expected_ret_val: float | None = None
            expected_vol_val: float | None = None
            basis = last_basis
            record_bench_symbol = last_bench_symbol
            solved = None
            if hist_obs >= min_history_obs:
                try:
                    mu_hist = hist.mean() * 252.0
                    daily_cov = shrinkage_covariance(hist)
                    cov_ann = daily_cov * 252.0
                    if request.optimize_mode == "target_te":
                        te_basis = "portfolio_volatility"
                        ex_ante_candidate: float | None = None
                        if bench_returns is not None:
                            bench_hist = bench_returns.reindex(hist.index)
                            joint = pd.concat(
                                [hist, bench_hist.rename("__benchmark__")], axis=1
                            ).dropna()
                            if len(joint) >= min_history_obs:
                                try:
                                    joint_cov = shrinkage_covariance(joint)
                                    solved = risk_budgeted_weights(
                                        mu_hist,
                                        joint_cov,
                                        bounds,
                                        max_gross,
                                        target_te,
                                        benchmark_name="__benchmark__",
                                    )
                                    ex_ante_candidate = active_tracking_error_annualized(
                                        solved, joint_cov, benchmark_name="__benchmark__"
                                    )
                                    te_basis = "benchmark_tracking_error"
                                except Exception:  # noqa: BLE001 - fall back to vol budget
                                    solved = None
                        if solved is None:
                            solved = risk_budgeted_weights(
                                mu_hist, daily_cov, bounds, max_gross, target_te
                            )
                            ex_ante_candidate = active_tracking_error_annualized(
                                solved, daily_cov
                            )
                            te_basis = "portfolio_volatility"
                        if solved is not None:
                            decision_weights = pd.Series(
                                {n: float(solved.get(n, 0.0)) for n in names},
                                index=names, dtype=float,
                            )
                            ex_ante_te_val = (
                                float(ex_ante_candidate)
                                if ex_ante_candidate is not None else None
                            )
                            basis = te_basis
                            record_bench_symbol = (
                                bench_meta.get("symbol")
                                if te_basis == "benchmark_tracking_error" and bench_meta
                                else None
                            )
                            reason = "solved"
                    else:
                        solved = mean_variance_weights(
                            mu_hist, cov_ann, bounds, max_gross, float(request.risk_aversion)
                        )
                        decision_weights = pd.Series(
                            {n: float(solved.get(n, 0.0)) for n in names},
                            index=names, dtype=float,
                        )
                        basis = "portfolio_volatility"
                        record_bench_symbol = None
                        reason = "solved"
                    if solved is not None:
                        w_arr = decision_weights.reindex(names).fillna(0.0).to_numpy(dtype=float)
                        cov_arr = daily_cov.reindex(index=names, columns=names).to_numpy(dtype=float)
                        expected_ret_val = float(
                            (mu_hist.reindex(names).fillna(0.0).to_numpy(dtype=float) * w_arr).sum()
                        )
                        expected_vol_val = float(
                            math.sqrt(max(float(w_arr @ cov_arr @ w_arr), 0.0))
                            * math.sqrt(252.0)
                        )
                        if request.optimize_mode == "target_te" and ex_ante_te_val is None:
                            ex_ante_te_val = expected_vol_val
                except Exception:  # noqa: BLE001 - keep prior feasible allocation
                    solved = None
                    reason = "fallback_previous_weights"
            clean_weights = {n: float(decision_weights.get(n, 0.0)) for n in names}
            decision_weights = pd.Series(clean_weights, index=names, dtype=float)
            weight_changes = {
                n: float(clean_weights[n] - float(previous_weights.get(n, 0.0)))
                for n in names
            }
            # The next trading day in the union calendar is where this target executes.
            next_day = None
            try:
                pos = all_trading_days.index(pd.Timestamp(decision_day).normalize())
                if pos + 1 < len(all_trading_days):
                    next_day = all_trading_days[pos + 1]
            except ValueError:
                pass
            weight_history.append(
                {
                    "decision_date": pd.Timestamp(decision_day).date().isoformat(),
                    "execution_date": next_day.date().isoformat() if next_day is not None else None,
                    "weights": clean_weights,
                    "weight_changes": weight_changes,
                    "ex_ante_tracking_error": ex_ante_te_val,
                    "target_tracking_error": target_te if request.optimize_mode == "target_te" else None,
                    "te_basis": basis,
                    "expected_return_annualized": expected_ret_val,
                    "expected_volatility_annualized": expected_vol_val,
                    "estimation_start": hist_start,
                    "estimation_end": hist_end,
                    "estimation_observations": hist_obs,
                    "benchmark_symbol": record_bench_symbol,
                    "reason": reason,
                }
            )
            decision_weights_map[pd.Timestamp(decision_day).normalize()] = [
                clean_weights[n] for n in names
            ]
            previous_weights = dict(clean_weights)
            last_basis = basis
            if record_bench_symbol:
                last_bench_symbol = record_bench_symbol
            _emit(progress_cb, di + 1, total_decisions, "Optimizing sleeve allocations (walk-forward)")

        ordered_decisions = sorted(decision_weights_map)
        alloc_by_day: dict[pd.Timestamp, list[float]] = {}
        current_alloc = [float(initial.get(n, 0.0)) for n in names]
        j = 0
        for day in all_trading_days:
            while j < len(ordered_decisions) and ordered_decisions[j] <= day:
                current_alloc = decision_weights_map[ordered_decisions[j]]
                j += 1
            alloc_by_day[day] = list(current_alloc)
        allocation_schedule = alloc_by_day
        final_weights = {n: float(previous_weights.get(n, 0.0)) for n in names}
        if weight_history:
            average_weights = {
                n: float(
                    sum(float(rec["weights"].get(n, 0.0)) for rec in weight_history)
                    / len(weight_history)
                )
                for n in names
            }
            ex_antes = [
                float(rec["ex_ante_tracking_error"])
                for rec in weight_history
                if rec.get("ex_ante_tracking_error") is not None
            ]
        else:
            average_weights = dict(final_weights)
            ex_antes = []
        ex_ante_latest = ex_antes[-1] if ex_antes else None
        full_rets = returns_df[names] if names else returns_df
        mu = full_rets.mean() * 252.0
        if len(full_rets) >= 2:
            full_daily_cov = shrinkage_covariance(full_rets)
        else:
            full_daily_cov = pd.DataFrame(0.0, index=full_rets.columns, columns=full_rets.columns)
        cov = full_daily_cov * 252.0
        sleeve_metrics: dict[str, dict[str, Any]] = {}
        for i, s in enumerate(request.sleeves):
            res = sleeve_results[s.name]
            ann_ret = float(mu.get(s.name, 0.0))
            ann_vol = (
                float((cov.loc[s.name, s.name]) ** 0.5)
                if s.name in cov.index and s.name in cov.columns else 0.0
            )
            sharpe = float(ann_ret / ann_vol) if ann_vol > 1e-12 else None
            active_ret = None
            active_te = None
            ir = None
            if bench_returns is not None:
                try:
                    sleeve_daily = res.returns.dropna().reindex(bench_returns.index)
                    bench_daily = bench_returns.reindex(sleeve_daily.index)
                    active = (sleeve_daily - bench_daily).dropna()
                    if len(active) >= 2:
                        active_ret = float(active.mean() * 252.0)
                        active_te = float(active.std() * math.sqrt(252.0))
                        ir = float(active_ret / active_te) if active_te > 1e-12 else None
                except Exception:  # noqa: BLE001
                    pass
            fl_stats = _sleeve_fundamental_law_stats(prepared_by_sleeve[i], sleeve_weights[i])
            w_series = [float(rec["weights"].get(s.name, 0.0)) for rec in weight_history]
            sleeve_metrics[s.name] = {
                "final_nav": float(res.nav.iloc[-1]),
                "total_return": float(res.nav.iloc[-1] / res.nav.iloc[0] - 1),
                "annualized_return": ann_ret,
                "annualized_vol": ann_vol,
                "sharpe": sharpe,
                "information_ratio": ir,
                "active_return_annualized": active_ret,
                "active_risk_annualized": active_te,
                "weight_latest": float(final_weights.get(s.name, 0.0)),
                "weight_average": float(average_weights.get(s.name, 0.0)),
                "weight_min": float(min(w_series)) if w_series else float(final_weights.get(s.name, 0.0)),
                "weight_max": float(max(w_series)) if w_series else float(final_weights.get(s.name, 0.0)),
                **fl_stats,
            }
        te_meta: dict[str, Any] = {
            "target_tracking_error": target_te if request.optimize_mode == "target_te" else None,
            "ex_ante_tracking_error": ex_ante_latest,
            "ex_ante_tracking_error_avg": (
                float(sum(ex_antes) / len(ex_antes)) if ex_antes else None
            ),
            "ex_ante_tracking_error_max": float(max(ex_antes)) if ex_antes else None,
            "te_basis": last_basis,
            "benchmark_symbol": last_bench_symbol,
            "estimation_end": request.end.isoformat(),
            "estimation_start": effective_start.isoformat(),
            "allocation_rebalance_frequency": alloc_freq,
            "dynamic_allocation": bool(weight_history),
            "weight_history": weight_history,
            "initial_sleeve_weights": {n: float(initial.get(n, 0.0)) for n in names},
            "final_sleeve_weights": final_weights,
            "average_sleeve_weights": average_weights,
            "rebalance_count": len(weight_history),
        }
        allocations = [float(final_weights.get(s.name, 0.0)) for s in request.sleeves]
        optimization_meta = {
            "optimize_mode": request.optimize_mode,
            "solved_sleeve_weights": {n: float(final_weights.get(n, 0.0)) for n in names},
            "execution_timing": "signal day T close -> T+1 close",
            "sleeve_metrics": sleeve_metrics,
            **te_meta,
        }

    if allocation_schedule is not None:
        combined, days = _combine_sleeves_schedule(
            sleeve_weights, allocation_schedule, all_trading_days
        )
    else:
        combined, days = _combine_sleeves(sleeve_weights, allocations, all_trading_days)
    if request.max_gross_leverage is not None:
        combined = {
            day: _scale_weights(w, request.max_gross_leverage, request.min_cash_pct)
            for day, w in combined.items()
        }
    combined, final_bars, final_instruments, final_roll_events, final_roll_summary = _expand_continuous_weights(
        source, combined, days, all_raw_bars, all_instruments,
        contract_offset=request.futures_contract_offset,
        roll_days_before_expiry=request.futures_roll_days_before_expiry,
        start=effective_start, end=request.end,
        progress_cb=(lambda done, total, phase: _emit(progress_cb, done, total, f"Futures roll schedule: {phase}")) if progress_cb else None,
    )
    result = AccountingBacktestEngine(sim_cfg).run(
        weights_by_signal=combined,
        trading_days=days,
        bars_by_symbol=final_bars,
        instruments=InstrumentMaster(final_instruments),
        fx_rates=fx_rates,
        policy_rates=policy_rates,
        index_membership=membership_lookup_from_map(membership_for_execution),
        progress_cb=(lambda done, total, phase: _emit(progress_cb, done, total, "Simulating blended portfolio")) if progress_cb else None,
        roll_events=final_roll_events,
    )
    meta = {
        "sleeves": [
            {
                "name": s.name,
                "weight": allocations[i],
                **sleeve_diags[i],
            }
            for i, s in enumerate(request.sleeves)
        ],
        **optimization_meta,
    }
    result.diagnostics["portfolio"] = meta
    coverages = [
        r.data_coverage_start for r in sleeve_resolutions if r.data_coverage_start is not None
    ]
    result.diagnostics["warmup"] = {
        "requested_start": request.start.isoformat(),
        "effective_start": effective_start.isoformat(),
        "data_coverage_start": min(coverages).isoformat() if coverages else None,
        "warmup_days": int(lookback_days),
        "start_adjusted": effective_start > request.start,
        "sleeves": {
            request.sleeves[i].name: sleeve_resolutions[i].as_dict()
            for i in range(min(len(request.sleeves), len(sleeve_resolutions)))
        },
    }
    result.diagnostics["policy_rate_symbols_used"] = used_rates
    result.diagnostics["fx_symbols_used"] = used_fx
    if request.applied_sleeve_overrides:
        result.diagnostics["strategy_settings_overrides"] = request.applied_sleeve_overrides
    if final_roll_summary:
        result.diagnostics["futures_rolls"] = final_roll_summary
    if membership_for_execution and all_universes_same_index:
        _annotate_index_removals(result, membership_for_execution, membership_index_used)
        _attach_index_benchmark(
            result, source, membership_index_used, effective_start, request.end
        )
    if optimize and request.optimize_mode == "target_te":
        comparison = (result.benchmark or {}).get("comparison") or {}
        meta["ex_post_tracking_error"] = comparison.get("tracking_error")
        meta["ex_post_benchmark_symbol"] = (result.benchmark or {}).get("symbol")
    _attach_execution_capacity_diagnostics(result)
    return result, meta


def run_accounting_portfolio(
    request: MultiSleeveRequestData,
    *,
    source: NorgateLiveSource | None = None,
    progress_cb=None,
) -> SimulationResult:
    source = source or NorgateLiveSource(max_workers=request.max_workers)
    result, _meta = _run_sleeves_and_combine(
        request, source=source, optimize=False, progress_cb=progress_cb
    )
    return result


def run_accounting_optimize(
    request: MultiSleeveRequestData,
    *,
    source: NorgateLiveSource | None = None,
    progress_cb=None,
) -> SimulationResult:
    source = source or NorgateLiveSource(max_workers=request.max_workers)
    if request.optimize_mode == "blend":
        request.optimize_mode = "target_te"
    result, meta = _run_sleeves_and_combine(
        request, source=source, optimize=True, progress_cb=progress_cb
    )
    result.diagnostics["optimization"] = meta
    return result
