"""Ledger-backed accounting backtest service (single strategy, multi-sleeve portfolio blend,
and sleeve optimisation).

All market data is fetched per run from live Norgate into memory (never written to disk).
Signals see CAPITAL-adjusted OHLC; execution/accounting use raw OHLC + inferred split factors
and cash dividends.  Every run is whole-share / integer-contract by construction,
external leverage and cash floor come from the single Settings panel, and every trade,
dividend, split, interest accrual and FX conversion flows through the double-entry ledger.
"""

from __future__ import annotations

import inspect
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Mapping

import pandas as pd

from app.accounting.execution import ExecutionConfig
from app.accounting.instruments import InstrumentMaster
from app.accounting.simulator import (
    AccountingBacktestEngine,
    SimulationConfig,
    SimulationResult,
)
from app.analytics.ex_ante import shrinkage_covariance
from app.analytics.optimizer import mean_variance_weights, risk_budgeted_weights
from app.core.settings_store import (
    EngineSettings,
    default_simulation_config,
    load_settings,
)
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


def _scale_weights(
    weights: Mapping[str, float], max_gross_leverage: float | None, min_cash_pct: float
) -> dict[str, float]:
    if max_gross_leverage is None:
        return {str(k): float(v) for k, v in weights.items()}
    gross = sum(abs(float(v)) for v in weights.values())
    if gross <= 0:
        return {str(k): float(v) for k, v in weights.items()}
    cap = min(float(max_gross_leverage), max(0.0, 1.0 - float(min_cash_pct)))
    scale = min(1.0, cap / gross) if cap > 0 else 0.0
    return {str(k): float(v) * scale for k, v in weights.items()}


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
    mer_annual: float = 0.0
    default_policy_rate: float = 0.0
    policy_rate_symbols: dict[str, str] = field(default_factory=dict)
    fx_symbols: dict[str, str] = field(default_factory=dict)
    max_workers: int = 8
    auto_repay_margin: bool = True
    delisting_grace_sessions: int = 5
    delisting_haircut_bps: float = 1000.0
    max_gross_leverage: float | None = None
    min_cash_pct: float = 0.0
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
            mer_annual=sim.mer_annual,
            default_policy_rate=sim.default_policy_rate,
            policy_rate_symbols=dict(effective.policy_rate_symbols),
            fx_symbols=dict(effective.fx_symbols),
            max_workers=max(1, int(effective.norgate_max_workers)),
            auto_repay_margin=sim.auto_repay_margin,
            delisting_grace_sessions=sim.delisting_grace_sessions,
            delisting_haircut_bps=sim.delisting_haircut_bps,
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
        enforce_membership_eligibility=True,
        progress_cb=progress_cb,
    )
    if not records:
        raise ValueError("Strategy produced no rebalance records")
    trading_days = sorted(pd.Timestamp(r["date"]) for r in records)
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
    mer_annual: float,
    default_policy_rate: float,
    auto_repay_margin: bool,
    delisting_grace_sessions: int,
    delisting_haircut_bps: float,
) -> SimulationConfig:
    return SimulationConfig(
        base_currency=base_currency,
        initial_capital=initial_capital,
        execution=execution,
        cash_parking_spread=cash_parking_spread,
        margin_spread=margin_spread,
        fx_spread_bps=fx_spread_bps,
        allow_margin=allow_margin,
        mer_annual=mer_annual,
        default_policy_rate=default_policy_rate,
        auto_repay_margin=auto_repay_margin,
        delisting_grace_sessions=delisting_grace_sessions,
        delisting_haircut_bps=delisting_haircut_bps,
    )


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
    fetch_start = request.start - timedelta(days=lookback_days)
    prepared = _prepare_universe(
        source,
        symbols=request.symbols,
        universe_index=request.universe_index,
        start=request.start,
        end=request.end,
        fetch_start=fetch_start,
        progress_cb=progress_cb,
    )
    weights_by_signal, trading_days, run_diag = _strategy_weights(
        request.code,
        prepared,
        symbols=request.symbols,
        universe_index=request.universe_index,
        start=request.start,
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
    fx_rates, policy_rates, used_fx, used_rates = _load_fx_and_rates(
        source,
        base=base,
        instruments=prepared.instruments,
        start=request.start,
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
        mer_annual=request.mer_annual,
        default_policy_rate=request.default_policy_rate,
        auto_repay_margin=request.auto_repay_margin,
        delisting_grace_sessions=request.delisting_grace_sessions,
        delisting_haircut_bps=request.delisting_haircut_bps,
    )
    result = AccountingBacktestEngine(sim_cfg).run(
        weights_by_signal=weights_by_signal,
        trading_days=trading_days,
        bars_by_symbol=prepared.raw_bars,
        instruments=InstrumentMaster(prepared.instruments),
        fx_rates=fx_rates,
        policy_rates=policy_rates,
        index_membership=membership_lookup_from_map(prepared.membership),
        progress_cb=progress_cb,
    )
    if run_diag is not None:
        result.diagnostics["strategy_runner"] = {
            "elapsed_seconds": run_diag.elapsed_seconds,
            "total_rebalance_days": run_diag.total_rebalance_days,
            "empty_weight_days": run_diag.empty_weight_days,
            "effective_lookback_days": run_diag.effective_lookback_days,
        }
    result.diagnostics["policy_rate_symbols_used"] = used_rates
    result.diagnostics["policy_rate_symbols_missing"] = [
        ccy for ccy in request.policy_rate_symbols if ccy.upper() not in used_rates
    ]
    result.diagnostics["fx_symbols_used"] = used_fx
    if request.applied_strategy_settings:
        result.diagnostics["strategy_settings_overrides"] = request.applied_strategy_settings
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
    mer_annual: float = 0.0
    default_policy_rate: float = 0.0
    policy_rate_symbols: dict[str, str] = field(default_factory=dict)
    fx_symbols: dict[str, str] = field(default_factory=dict)
    max_workers: int = 8
    auto_repay_margin: bool = True
    delisting_grace_sessions: int = 5
    delisting_haircut_bps: float = 1000.0
    max_gross_leverage: float | None = None
    min_cash_pct: float = 0.0
    optimize_mode: str = "blend"  # blend | risk_aversion | target_te
    risk_aversion: float = 5.0
    target_tracking_error: float = 0.10
    bounds: dict[str, tuple[float, float]] = field(default_factory=dict)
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
            mer_annual=sim.mer_annual,
            default_policy_rate=sim.default_policy_rate,
            policy_rate_symbols=dict(effective.policy_rate_symbols),
            fx_symbols=dict(effective.fx_symbols),
            max_workers=max(1, int(effective.norgate_max_workers)),
            auto_repay_margin=sim.auto_repay_margin,
            delisting_grace_sessions=sim.delisting_grace_sessions,
            delisting_haircut_bps=sim.delisting_haircut_bps,
            max_gross_leverage=effective.max_gross_leverage,
            min_cash_pct=effective.min_cash_pct,
            optimize_mode=optimize_mode,
            risk_aversion=risk_aversion,
            target_tracking_error=target_tracking_error,
            bounds=dict(bounds or {}),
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
) -> tuple[dict[pd.Timestamp, dict[str, float]], list[pd.Timestamp]]:
    days = sorted({d for w in sleeve_weights for d in w})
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
            start=request.start,
            end=request.end,
            lookback_days=lookback_days,
            rebalance_freq=freq,
            progress_cb=sleeve_progress,
        )
        sleeve_weights.append(w)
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
        mer_annual=request.mer_annual,
        default_policy_rate=request.default_policy_rate,
        auto_repay_margin=request.auto_repay_margin,
        delisting_grace_sessions=request.delisting_grace_sessions,
        delisting_haircut_bps=request.delisting_haircut_bps,
    )
    fx_rates, policy_rates, used_fx, used_rates = _load_fx_and_rates(
        source,
        base=base,
        instruments=all_instruments,
        start=request.start,
        end=request.end,
        fx_symbols=request.fx_symbols,
        policy_rate_symbols=request.policy_rate_symbols,
        progress_cb=progress_cb,
    )

    if optimize and request.optimize_mode in ("risk_aversion", "target_te"):
        # Run each sleeve standalone through the ledger engine to produce its return stream.
        sleeve_returns: dict[str, pd.Series] = {}
        sleeve_results: dict[str, SimulationResult] = {}
        for i, sleeve in enumerate(request.sleeves):
            prep_i = prepared_by_sleeve[i]
            combined_one, days = _combine_sleeves([sleeve_weights[i]], [1.0])
            res = AccountingBacktestEngine(sim_cfg).run(
                weights_by_signal=combined_one,
                trading_days=days,
                bars_by_symbol=prep_i.raw_bars,
                instruments=InstrumentMaster(prep_i.instruments),
                fx_rates=fx_rates,
                policy_rates=policy_rates,
                index_membership=membership_lookup_from_map(prep_i.membership),
                progress_cb=(lambda done, total, phase, _n=sleeve.name: _emit(progress_cb, done, total, f"Simulating sleeve {_n}")) if progress_cb else None,
            )
            sleeve_results[sleeve.name] = res
            sleeve_returns[sleeve.name] = res.returns.dropna()
        returns_df = pd.DataFrame(sleeve_returns).dropna(how="all").fillna(0.0)
        names = [s.name for s in request.sleeves]
        mu = returns_df[names].mean() * 252.0
        cov = shrinkage_covariance(returns_df[names]) * 252.0
        bounds = {
            s.name: request.bounds.get(s.name, (0.0, 1.0)) for s in request.sleeves
        }
        max_gross = request.max_gross_leverage if request.max_gross_leverage is not None else 1.0
        _emit(progress_cb, 0, 1, "Optimizing sleeve allocations")
        if request.optimize_mode == "target_te":
            solved = risk_budgeted_weights(
                mu, cov, bounds, max_gross, float(request.target_tracking_error)
            )
        else:
            solved = mean_variance_weights(
                mu, cov, bounds, max_gross, float(request.risk_aversion)
            )
        allocations = [float(solved.get(s.name, 0.0)) for s in request.sleeves]
        _emit(progress_cb, 1, 1, "Optimizing sleeve allocations")
        optimization_meta = {
            "optimize_mode": request.optimize_mode,
            "solved_sleeve_weights": {n: float(v) for n, v in solved.items()},
            "sleeve_metrics": {
                s.name: {
                    "final_nav": float(sleeve_results[s.name].nav.iloc[-1]),
                    "total_return": float(
                        sleeve_results[s.name].nav.iloc[-1] / sleeve_results[s.name].nav.iloc[0] - 1
                    ),
                    "annualized_return": float(mu.get(s.name, 0.0)),
                    "annualized_vol": float((cov.loc[s.name, s.name]) ** 0.5) if s.name in cov else 0.0,
                }
                for s in request.sleeves
            },
        }

    combined, days = _combine_sleeves(sleeve_weights, allocations)
    if request.max_gross_leverage is not None:
        combined = {
            day: _scale_weights(w, request.max_gross_leverage, request.min_cash_pct)
            for day, w in combined.items()
        }
    result = AccountingBacktestEngine(sim_cfg).run(
        weights_by_signal=combined,
        trading_days=days,
        bars_by_symbol=all_raw_bars,
        instruments=InstrumentMaster(all_instruments),
        fx_rates=fx_rates,
        policy_rates=policy_rates,
        index_membership=membership_lookup_from_map(membership_for_execution),
        progress_cb=(lambda done, total, phase: _emit(progress_cb, done, total, "Simulating blended portfolio")) if progress_cb else None,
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
    result.diagnostics["policy_rate_symbols_used"] = used_rates
    result.diagnostics["fx_symbols_used"] = used_fx
    if request.applied_sleeve_overrides:
        result.diagnostics["strategy_settings_overrides"] = request.applied_sleeve_overrides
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
        request.optimize_mode = "risk_aversion"
    result, meta = _run_sleeves_and_combine(
        request, source=source, optimize=True, progress_cb=progress_cb
    )
    result.diagnostics["optimization"] = meta
    return result
