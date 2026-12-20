"""Ledger-backed accounting backtest simulator.

This is the authoritative, realistic backtest path: every trade, dividend, interest accrual,
FX conversion, margin borrow, revaluation and futures variation-margin settlement is posted to
the double-entry `Ledger`.  NAV is derived from the ledger, never synthesised from a return
multiplier.  Prices/volumes/fx/rates are supplied as per-run in-memory data (no market-data
cache is written to disk).

Scope of this first increment:
- Long-only equities (rails are built for more; negative equity weights are rejected and
  reported rather than silently approximated), any currency with per-run FX series.
- Futures: signed integer contracts, point value, initial margin deposit, daily settlement to
  cash (variation margin), roll handled by targeting specific contract symbols.
- End-of-day auction execution via `app.accounting.execution`: filters, ADV participation cap,
  residual carry, adverse spread/slippage/impact, commission.
- Cash management: per-currency cash, automatic FX conversion from base cash (with spread),
  base-currency margin borrowing when cash is insufficient, daily cash-parking interest at the
  policy rate minus a spread, margin-loan interest capitalised at policy rate plus a spread,
  optional automatic repayment from positive base cash.
- Corporate actions on raw prices: dividends credited on the entitlement row date; splits
  inferred via `split_factor` (raw vs CAPITAL-adjusted close) scale share counts.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Mapping, Sequence

import pandas as pd

from app.accounting.execution import (
    AdvSnapshot,
    ExecutionConfig,
    Fill,
    OrderRequest,
    RejectedOrder,
    _membership_lookup,
    execute_orders,
    plan_target_orders,
)
from app.accounting.instruments import Instrument, InstrumentMaster
from app.accounting.ledger import (
    CASH,
    CAPITAL,
    COMMISSION_EXPENSE,
    DIVIDEND_EXPENSE,
    DIVIDEND_INCOME,
    PARKED_CASH,
    SHORT_BORROW_EXPENSE,
    SHORT_BORROW_PAYABLE,
    SHORT_SECURITY,
    FX_GAIN,
    FX_LOSS,
    FX_VALUATION,
    INTEREST_EXPENSE,
    INTEREST_INCOME,
    SHORT_COLLATERAL,
    FUTURES_MARGIN,
    FUTURES_MARGIN_VALUATION,
    MARGIN_LOAN,
    MER_EXPENSE,
    REALIZED_GAIN,
    SECURITIES,
    UNREALIZED_GAIN,
    FUTURES_MTM,
    JournalEntry,
    Ledger,
    Posting,
    d,
)
from app.accounting.performance import compute_return_metrics
from app.core.telemetry import ResourceMonitor

_ONE = Decimal("1")
_TOL = Decimal("0.0001")


class InsufficientCashError(RuntimeError):
    pass


def _q(value: Any) -> Decimal:
    return d(value).quantize(Decimal("0.01"))


@dataclass
class SimulationConfig:
    base_currency: str = "USD"
    initial_capital: float = 1_000_000.0
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    cash_parking_spread: float = 0.0
    margin_spread: float = 0.01
    fx_spread_bps: float = 5.0
    allow_margin: bool = True
    # Margin borrowing is treated as the revolver/margin-loan liability; both flags permit
    # automatic draw/paydown. `min_cash_pct` is an independent free-cash floor (fraction of
    # NAV) maintained after execution/top-ups; leveraged target weights may borrow so the
    # floor stays intact.
    allow_revolver: bool = True
    min_cash_pct: float = 0.0
    interest_day_count: int = 360
    mer_annual: float = 0.0
    auto_repay_margin: bool = True
    default_policy_rate: float = 0.0
    # Delisting / long-suspension handling: after this many consecutive trading sessions with
    # no bar for a held equity, liquidate it at its last known close minus the haircut below.
    # Five sessions avoids liquidating names on a cross-market holiday or short halt.
    delisting_grace_sessions: int = 5
    delisting_haircut_bps: float = 1000.0
    # Short equity collateral policy: 1.02 = 102% of short market value must be held as
    # restricted collateral (sale proceeds + 2% own cash), never double-counted as free cash.
    short_collateral_ratio: float = 1.02
    short_borrow_bps: float = 30.0
    cash_sweep_enabled: bool = True
    capture_history: bool = True

    def __post_init__(self) -> None:
        self.base_currency = self.base_currency.upper()
        if len(self.base_currency) != 3:
            raise ValueError("base_currency must be a 3-letter code")
        if self.initial_capital <= 0:
            raise ValueError("initial_capital must be positive")
        if self.interest_day_count <= 0:
            raise ValueError("interest_day_count must be positive")
        if self.fx_spread_bps < 0:
            raise ValueError("fx_spread_bps cannot be negative")
        if self.delisting_grace_sessions < 1:
            raise ValueError("delisting_grace_sessions must be >= 1")
        if self.delisting_haircut_bps < 0:
            raise ValueError("delisting_haircut_bps cannot be negative")
        if self.short_collateral_ratio < 1.0:
            raise ValueError("short_collateral_ratio must be >= 1.0")
        if self.short_borrow_bps < 0:
            raise ValueError("short_borrow_bps cannot be negative")
        if not (0.0 <= self.min_cash_pct <= 1.0):
            raise ValueError("min_cash_pct must be between 0 and 1")


@dataclass
class PositionState:
    symbol: str
    instrument: Instrument
    quantity: Decimal = Decimal("0")
    carrying_base: Decimal = Decimal("0")  # long equities: ledger carrying value in base currency
    liability_base: Decimal = Decimal("0")  # short equities: liability carrying value in base currency
    last_price_local: Decimal | None = None

    @property
    def is_future(self) -> bool:
        return self.instrument.is_future


@dataclass
class SimulationResult:
    nav: pd.Series
    returns: pd.Series
    ledger: Ledger
    fills: list[Fill]
    rejected: list[RejectedOrder]
    residual_orders: list[OrderRequest]
    exposure: pd.DataFrame
    cash_by_currency: pd.DataFrame
    cost_totals: dict[str, float]
    final_trial_balance: dict[str, Any]
    diagnostics: dict[str, Any]
    events: list[dict[str, Any]] = field(default_factory=list)
    holdings_history: pd.DataFrame = field(default_factory=pd.DataFrame)
    cash_history: pd.DataFrame = field(default_factory=pd.DataFrame)
    benchmark: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        total_return = (
            float(self.nav.iloc[-1] / self.nav.iloc[0] - 1)
            if len(self.nav) and self.nav.iloc[0]
            else 0.0
        )
        metrics = compute_return_metrics(self.returns)
        metrics["total_return"] = total_return
        rejected_by_reason: dict[str, int] = {}
        for rejected in self.rejected:
            key = str(rejected.reason or "unknown")
            rejected_by_reason[key] = rejected_by_reason.get(key, 0) + 1
        rejected_by_reason = dict(
            sorted(rejected_by_reason.items(), key=lambda kv: (-kv[1], kv[0]))
        )
        return {
            "initial_capital": float(self.nav.iloc[0]) if len(self.nav) else 0.0,
            "final_nav": float(self.nav.iloc[-1]) if len(self.nav) else 0.0,
            "total_return": total_return,
            **metrics,
            "fills": len(self.fills),
            "rejected": len(self.rejected),
            "rejected_by_reason": rejected_by_reason,
            "residuals": len(self.residual_orders),
            "cost_totals": self.cost_totals,
            "diagnostics": self.diagnostics,
        }


@dataclass(slots=True)
class _BarRow:
    """Lightweight bar row for the day loop (avoids constructing a pandas Series per row)."""
    close: float
    volume: float
    dividend: float = 0.0
    split_factor: float = 1.0

    def __getitem__(self, key: str) -> float:
        if key == "close":
            return self.close
        if key == "volume":
            return self.volume
        if key == "dividend":
            return self.dividend
        if key == "split_factor":
            return self.split_factor
        raise KeyError(key)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default


class _DayBars:
    """Cheap per-day bar lookup used by the execution engine (avoids pandas scans per order)."""

    def __init__(self, bars_by_day: Mapping[str, Mapping[pd.Timestamp, Any]], ts: pd.Timestamp):
        self._bars = bars_by_day
        self._ts = ts

    def get(self, symbol: str):
        return self._bars.get(symbol, {}).get(self._ts)


class _AdvLookup:
    """O(1) per-day trailing ADV lookup over precomputed point-in-time values."""

    def __init__(
        self,
        metric_frames: Mapping[str, Mapping[pd.Timestamp, tuple[float, float]]],
        ts: pd.Timestamp,
        cache: dict[tuple[str, pd.Timestamp], AdvSnapshot],
    ):
        self._metrics = metric_frames
        self._ts = ts
        self._cache = cache

    def __contains__(self, symbol: str) -> bool:
        return symbol in self._metrics

    def __getitem__(self, symbol: str) -> AdvSnapshot:
        key = (symbol, self._ts)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        pair = self._metrics[symbol].get(self._ts)
        if pair is None:
            sh_f = dl_f = 0.0
        else:
            sh_f, dl_f = pair
        snap = AdvSnapshot(max(d(sh_f), Decimal("0")), max(d(dl_f), Decimal("0")), 0)
        self._cache[key] = snap
        return snap


class AccountingBacktestEngine:
    def __init__(self, config: SimulationConfig | None = None):
        self.config = config or SimulationConfig()

    # ----------------------------------------------------------------------------------
    def run(
        self,
        *,
        weights_by_signal: Mapping[Any, Mapping[str, float]],
        trading_days: Sequence[Any],
        bars_by_symbol: Mapping[str, pd.DataFrame],
        instruments: InstrumentMaster | Mapping[str, Instrument],
        fx_rates: Mapping[str, pd.Series] | None = None,
        policy_rates: Mapping[str, pd.Series] | None = None,
        index_membership: Any = None,
        progress_cb=None,
        roll_events: Mapping[Any, Any] | None = None,
    ) -> SimulationResult:
        cfg = self.config
        monitor = ResourceMonitor("accounting_backtest")
        self._monitor = monitor
        self._base = cfg.base_currency
        self._ledger = Ledger(self._base)
        self._master = (
            InstrumentMaster(dict(instruments.as_dict()))
            if isinstance(instruments, InstrumentMaster)
            else InstrumentMaster(dict(instruments))
        )
        self._positions: dict[str, PositionState] = {}
        self._futures_prev: dict[str, tuple[Decimal, Decimal]] = {}
        # Tracked per-symbol/per-contract subaccount currencies (balances live in the ledger).
        self._margin_currency: dict[str, str] = {}
        self._margin_qty: dict[str, Decimal] = {}
        self._collateral_currency: dict[str, str] = {}
        self._fills: list[Fill] = []
        self._rejected: list[RejectedOrder] = []
        self._residuals: list[OrderRequest] = []
        self._missing_sessions: dict[str, int] = {}
        self._events: list[dict[str, Any]] = []
        # Daily financing accumulators: intraday revolver draws are summarized into one
        # margin_borrow event per day (plus one margin_repayment event if the day ends with
        # net repayment and no new draws).
        self._day_borrow_amount = Decimal("0")
        self._day_borrow_count = 0
        self._day_borrow_reasons: dict[str, Decimal] = {}
        self._day_repay_amount = Decimal("0")
        self._day_start_loan = Decimal("0")
        self._index_membership = index_membership
        self._fx_rates_raw = fx_rates or {}
        self._policy_rates_raw = policy_rates or {}
        self._roll_events: dict[pd.Timestamp, list[tuple[str, str]]] = {}
        for raw_day, pairs in (roll_events or {}).items():
            ts_key = pd.Timestamp(raw_day).normalize()
            self._roll_events.setdefault(ts_key, []).extend(list(pairs))

        days = self._normalise_days(trading_days)
        if not days:
            raise ValueError("trading_days cannot be empty")
        self._days = days
        self._day_set = set(days)
        with monitor.stage("prepare_data"):
            self._prepare_bars(bars_by_symbol, days)
            self._prepare_fx(days)
            self._prepare_policy_rates(days)
            execute_targets = self._map_execute_targets(weights_by_signal, days)

        initial = d(cfg.initial_capital)
        self._ledger.post(
            days[0].date(),
            "Initial capital",
            [Posting.base(CASH, initial, self._base), Posting.base(CAPITAL, -initial, self._base)],
        )

        nav_rows: list[float] = []
        exposure_rows: list[dict[str, Any]] = []
        cash_rows: list[dict[str, float]] = []
        holdings_history_rows: list[dict[str, Any]] = []
        cash_history_rows: list[dict[str, Any]] = []
        adv_cache: dict[tuple[str, pd.Timestamp], AdvSnapshot] = {}

        for ts in days:
            day_trades: list[tuple[str, Decimal, Decimal]] = []  # futures (symbol, signed_qty, price)
            self._day_borrow_amount = Decimal("0")
            self._day_borrow_count = 0
            self._day_borrow_reasons = {}
            self._day_repay_amount = Decimal("0")
            self._day_start_loan = max(-self._ledger.base_balance(MARGIN_LOAN), Decimal("0"))
            execute_weights = execute_targets.get(ts)
            fx_map = {c: self._fx(ts, c) for c in self._currencies()}
            with monitor.stage("corporate_actions"):
                self._apply_splits(ts)
                self._handle_stale_positions(ts, fx_map)
            with monitor.stage("mark_to_market"):
                if execute_weights is not None:
                    self._mark_to_market(ts)
                    self._sync_short_collateral(ts)
                    self._mark_to_market(ts)
            with monitor.stage("futures_roll"):
                self._process_roll_events(ts, day_trades, fx_map)
            day_bars = _DayBars(self._bars_by_day, ts)
            adv_lookup = _AdvLookup(self._adv_metrics, ts, adv_cache)

            if execute_weights is not None:
                with monitor.stage("plan_orders"):
                    nav_base = self._estimated_nav(ts)
                    prices_local = self._prices_on(ts)
                    current_positions = {s: p.quantity for s, p in self._positions.items()}
                    orders, plan_rejected = plan_target_orders(
                        execute_weights,
                        current_positions,
                        nav_base,
                        prices_local,
                        fx_map,
                        self._master,
                        day=ts.date(),
                    )
                    self._rejected.extend(plan_rejected)
                    # A fresh rebalance supersedes any unfilled residual orders: the new target
                    # order was computed from actual current positions, so it already includes
                    # any remaining delta.
                    self._residuals = []
                    orders = self._filter_nonmember_increases(ts, orders)
                with monitor.stage("execute_orders"):
                    outcome = execute_orders(
                        ts.date(),
                        orders,
                        self._bars_prepared,
                        self._master,
                        cfg.execution,
                        index_membership=self._index_membership,
                        fx_rates=fx_map,
                        held_symbols=set(self._positions),
                        now=ts.date(),
                        bars_on_day=day_bars,
                        adv_by_symbol=adv_lookup,
                    )
                    self._fills.extend(outcome.fills)
                    self._rejected.extend(outcome.rejected)
                    self._residuals = list(outcome.residual_orders)
                    self._events.extend({**e, "date": ts.date().isoformat()} for e in outcome.events)
                with monitor.stage("apply_fills"):
                    for fill in outcome.fills:
                        day_trades.extend(self._apply_fill(ts, fill, fx_map))
            elif self._residuals:
                with monitor.stage("execute_residuals"):
                    outcome = execute_orders(
                        ts.date(),
                        self._filter_nonmember_increases(ts, self._residuals),
                        self._bars_prepared,
                        self._master,
                        cfg.execution,
                        index_membership=self._index_membership,
                        fx_rates=fx_map,
                        held_symbols=set(self._positions),
                        now=ts.date(),
                        bars_on_day=day_bars,
                        adv_by_symbol=adv_lookup,
                    )
                    self._fills.extend(outcome.fills)
                    self._rejected.extend(outcome.rejected)
                    self._residuals = list(outcome.residual_orders)
                    self._events.extend({**e, "date": ts.date().isoformat()} for e in outcome.events)
                    for fill in outcome.fills:
                        day_trades.extend(self._apply_fill(ts, fill, fx_map))

            with monitor.stage("corporate_actions"):
                self._apply_corporate_actions(ts, fx_map)
            with monitor.stage("futures_settlement"):
                self._settle_futures(ts, day_trades, fx_map)
            with monitor.stage("mark_to_market"):
                self._mark_to_market(ts)
                self._sync_short_collateral(ts)
                self._mark_to_market(ts)
            with monitor.stage("cash_interest"):
                self._accrue_interest(ts, fx_map)
                self._charge_mer(ts, fx_map)
            with monitor.stage("mark_to_market"):
                self._mark_to_market(ts)
                self._sync_short_collateral(ts)
            with monitor.stage("cash_buffer"):
                self._ensure_cash_buffer(ts)
                self._mark_to_market(ts)
            self._flush_daily_margin_events(ts)

            nav = self._ledger.net_assets()
            nav_rows.append(float(nav))
            exposure_rows.append(self._exposure_row(ts, nav))
            cash_rows.append(self._cash_row(ts))
            if cfg.capture_history:
                holdings_history_rows.extend(self._holdings_history_rows(ts, nav))
                cash_history_rows.extend(self._cash_history_rows(ts))
            if progress_cb is not None:
                try:
                    progress_cb(len(nav_rows), len(days), "Simulating ledger")
                except Exception:
                    pass

        index = pd.DatetimeIndex(days)
        nav_series = pd.Series(nav_rows, index=index, name="nav")
        returns = nav_series.pct_change()
        if len(returns):
            returns.iloc[0] = nav_series.iloc[0] / float(cfg.initial_capital) - 1.0
        returns.name = "return"
        exposure = pd.DataFrame(exposure_rows, index=index)
        cash_df = pd.DataFrame(cash_rows, index=index)
        with monitor.stage("reporting"):
            income = self._ledger.income_statement()
            cost_totals = {
                "commissions": float(income.get(COMMISSION_EXPENSE, Decimal("0"))),
                "interest_income": float(income.get(INTEREST_INCOME, Decimal("0"))),
                "interest_expense": float(income.get(INTEREST_EXPENSE, Decimal("0"))),
                "fx_pnl": float(income.get(FX_GAIN, Decimal("0")) - income.get(FX_LOSS, Decimal("0"))),
                "dividends": float(income.get(DIVIDEND_INCOME, Decimal("0"))),
                "realized_gain": float(income.get(REALIZED_GAIN, Decimal("0"))),
                "unrealized_gain": float(income.get(UNREALIZED_GAIN, Decimal("0"))),
                "futures_mtm": float(income.get(FUTURES_MTM, Decimal("0"))),
                "mer": float(income.get(MER_EXPENSE, Decimal("0"))),
                "short_borrow_expense": float(income.get(SHORT_BORROW_EXPENSE, Decimal("0"))),
                "dividend_expense": float(income.get(DIVIDEND_EXPENSE, Decimal("0"))),
            }
            trial = self._ledger.trial_balance()
            diagnostics = monitor.snapshot()
        return SimulationResult(
            nav=nav_series,
            returns=returns,
            ledger=self._ledger,
            fills=self._fills,
            rejected=self._rejected,
            residual_orders=self._residuals,
            exposure=exposure,
            cash_by_currency=cash_df,
            cost_totals=cost_totals,
            final_trial_balance=trial,
            diagnostics=diagnostics,
            events=self._events,
            holdings_history=pd.DataFrame(holdings_history_rows),
            cash_history=pd.DataFrame(cash_history_rows),
        )

    # ----------------------------------------------------------------------------------
    # preparation helpers
    # ----------------------------------------------------------------------------------
    @staticmethod
    def _normalise_days(trading_days: Sequence[Any]) -> list[pd.Timestamp]:
        days: list[pd.Timestamp] = []
        for raw in trading_days:
            ts = pd.Timestamp(raw).normalize()
            if not days or ts != days[-1]:
                days.append(ts)
        days = sorted(dict.fromkeys(days))
        return days

    def _prepare_bars(self, bars_by_symbol: Mapping[str, pd.DataFrame], days: list[pd.Timestamp]) -> None:
        window = self.config.execution.adv_window
        day_ts = pd.DatetimeIndex(days)
        self._bars_prepared: dict[str, pd.DataFrame] = {}
        self._bars_by_day: dict[str, dict[pd.Timestamp, _BarRow]] = {}
        self._adv_metrics: dict[str, dict[pd.Timestamp, tuple[float, float]]] = {}
        self._split_events: dict[pd.Timestamp, list[tuple[str, float]]] = {}
        for sym, raw in bars_by_symbol.items():
            if raw is None or len(raw) == 0:
                self._bars_prepared[sym] = pd.DataFrame()
                self._bars_by_day[sym] = {}
                self._adv_metrics[sym] = {}
                continue
            b = raw.copy()
            b.index = pd.to_datetime(b.index).normalize()
            b = b.sort_index()
            b = b[~b.index.duplicated(keep="last")]
            if "close" not in b.columns:
                raise ValueError(f"bars for {sym} missing 'close' column")
            if "volume" not in b.columns:
                b["volume"] = 0.0
            if "dividend" not in b.columns:
                b["dividend"] = 0.0
            if "split_factor" not in b.columns:
                # Some feeds/legacy frames call the same ex-date share-count multiplier
                # `split_ratio`; accept it so a split is never silently treated as 1.0.
                b["split_factor"] = b["split_ratio"] if "split_ratio" in b.columns else 1.0
            b["volume"] = pd.to_numeric(b["volume"], errors="coerce").fillna(0.0)
            b["close"] = pd.to_numeric(b["close"], errors="coerce")
            b["dividend"] = pd.to_numeric(b["dividend"], errors="coerce").fillna(0.0)
            b["split_factor"] = pd.to_numeric(b["split_factor"], errors="coerce").fillna(1.0)
            b["split_factor"] = b["split_factor"].where(b["split_factor"] > 0, 1.0)
            self._bars_prepared[sym] = b
            close_arr = b["close"].to_numpy(dtype=float)
            vol_arr = b["volume"].to_numpy(dtype=float)
            div_arr = b["dividend"].to_numpy(dtype=float)
            split_arr = b["split_factor"].to_numpy(dtype=float)
            self._bars_by_day[sym] = {
                pd.Timestamp(ts): _BarRow(
                    close=float(close_arr[i]), volume=float(vol_arr[i]),
                    dividend=float(div_arr[i]), split_factor=float(split_arr[i]),
                )
                for i, ts in enumerate(b.index)
            }
            for i, ts in enumerate(b.index):
                factor = float(split_arr[i])
                if factor > 0 and abs(factor - 1.0) > 1e-6:
                    self._split_events.setdefault(pd.Timestamp(ts), []).append((sym, factor))
            vol_series = pd.Series(vol_arr, index=b.index, dtype=float)
            dollars_series = pd.Series(vol_arr * close_arr, index=b.index, dtype=float)
            shares_roll = vol_series.rolling(window, min_periods=1).mean().to_numpy(dtype=float)
            dollars_roll = dollars_series.rolling(window, min_periods=1).mean().to_numpy(dtype=float)
            positions = b.index.searchsorted(day_ts, side="right") - 1
            adv_map: dict[pd.Timestamp, tuple[float, float]] = {}
            for j, ts in enumerate(day_ts):
                pos = int(positions[j])
                if pos >= 0:
                    adv_map[pd.Timestamp(ts)] = (float(shares_roll[pos]), float(dollars_roll[pos]))
                else:
                    adv_map[pd.Timestamp(ts)] = (0.0, 0.0)
            self._adv_metrics[sym] = adv_map

    def _prepare_fx(self, days: list[pd.Timestamp]) -> None:
        self._fx_daily: dict[str, pd.Series] = {
            self._base: pd.Series(1.0, index=days, dtype=float)
        }
        needed = {self._base}
        for inst in self._master.as_dict().values():
            needed.add(inst.currency)
        for ccy in needed:
            if ccy == self._base:
                continue
            series = self._fx_rates_raw.get(ccy)
            if series is None or len(series) == 0:
                raise ValueError(
                    f"missing FX series for {ccy} (base {self._base}); pass fx_rates[{ccy!r}] "
                    "as base-currency units per 1 unit of local currency"
                )
            s = series.copy()
            s.index = pd.to_datetime(s.index).normalize()
            s = pd.to_numeric(s.sort_index(), errors="coerce")
            aligned = s.reindex(pd.DatetimeIndex(days).union(s.index)).ffill().reindex(days)
            if aligned.isna().all():
                raise ValueError(f"FX series for {ccy} has no usable observations")
            if aligned.isna().any():
                first_valid = s.dropna().index.min()
                raise ValueError(
                    f"FX series for {ccy} starts at {first_valid.date().isoformat() if hasattr(first_valid, 'date') else first_valid} "
                    f"after the run start {days[0].date().isoformat()}; refusing to backfill from a future "
                    "rate (lookahead). Extend the FX history or choose a later start."
                )
            aligned = aligned.astype(float)
            self._fx_daily[ccy] = aligned
        self._fx_lookup: dict[str, dict[pd.Timestamp, Decimal]] = {
            self._base: {pd.Timestamp(ts): _ONE for ts in days},
            **{
                ccy: {pd.Timestamp(ts): d(float(v)) for ts, v in series.items()}
                for ccy, series in self._fx_daily.items()
                if ccy != self._base
            },
        }

    def _prepare_policy_rates(self, days: list[pd.Timestamp]) -> None:
        self._policy_daily: dict[str, pd.Series] = {}
        default = float(self.config.default_policy_rate)
        for ccy in {self._base} | set(self._fx_daily):
            series = self._policy_rates_raw.get(ccy)
            if series is None or len(series) == 0:
                self._policy_daily[ccy] = pd.Series(default, index=days, dtype=float)
                continue
            s = series.copy()
            s.index = pd.to_datetime(s.index).normalize()
            s = pd.to_numeric(s.sort_index(), errors="coerce")
            # Causal forward-fill only; leading gaps use the configured default policy rate,
            # never a future observed rate backfilled into earlier dates.
            aligned = s.reindex(pd.DatetimeIndex(days).union(s.index)).ffill().reindex(days).fillna(default)
            self._policy_daily[ccy] = aligned.astype(float)
        self._policy_lookup: dict[str, dict[pd.Timestamp, Decimal]] = {
            ccy: {pd.Timestamp(ts): d(float(v)) for ts, v in series.items()}
            for ccy, series in self._policy_daily.items()
        }

    def _map_execute_targets(
        self, weights_by_signal: Mapping[Any, Mapping[str, float]], days: list[pd.Timestamp]
    ) -> dict[pd.Timestamp, dict[str, float]]:
        """Map each signal day T to the next trading day's close (T+1) in O(R log D)."""
        targets: dict[pd.Timestamp, dict[str, float]] = {}
        n_days = len(days)
        for raw_key, weights in weights_by_signal.items():
            key = pd.Timestamp(raw_key).normalize()
            # If the signal date isn't a trading day, act on the next trading day.
            pos = bisect_left(days, key)
            if pos >= n_days or pos + 1 >= n_days:
                continue
            targets[days[pos + 1]] = {str(s): float(w) for s, w in weights.items() if w is not None}
        return targets

    # ----------------------------------------------------------------------------------
    # small lookups
    # ----------------------------------------------------------------------------------
    def _currencies(self) -> set[str]:
        cached = getattr(self, "_currency_cache", None)
        if cached is not None:
            return cached
        currencies = {self._base} | set(self._fx_daily)
        for inst in self._master.as_dict().values():
            currencies.add(inst.currency)
        self._currency_cache = currencies
        return currencies

    def _fx(self, ts: pd.Timestamp, currency: str) -> Decimal:
        if currency == self._base:
            return _ONE
        lookup = getattr(self, "_fx_lookup", {}).get(currency)
        if lookup is None:
            raise ValueError(f"no FX series for currency {currency}")
        return lookup[ts]

    def _policy(self, ts: pd.Timestamp, currency: str) -> Decimal:
        lookup = getattr(self, "_policy_lookup", {}).get(currency)
        if lookup is None:
            return d(self.config.default_policy_rate)
        return lookup[ts]

    def _bar(self, symbol: str, ts: pd.Timestamp) -> _BarRow | None:
        return self._bars_by_day.get(symbol, {}).get(ts)

    def _prices_on(self, ts: pd.Timestamp) -> dict[str, Decimal]:
        prices: dict[str, Decimal] = {}
        for sym, by_day in self._bars_by_day.items():
            bar = by_day.get(ts)
            if bar is None:
                continue
            try:
                close = float(bar["close"])
            except (KeyError, TypeError, ValueError):
                continue
            if pd.notna(close) and close > 0:
                prices[sym] = d(close)
        return prices

    def _estimated_nav(self, ts: pd.Timestamp) -> Decimal:
        nav = self._ledger.net_assets()
        # Add today's not-yet-settled variation margin on existing futures positions so order
        # sizing sees a mark-to-market NAV at today's close.
        for sym, (prev_qty, prev_settle) in self._futures_prev.items():
            if prev_qty == 0:
                continue
            pos = self._positions.get(sym)
            if pos is None:
                continue
            bar = self._bar(sym, ts)
            if bar is None:
                continue
            close = float(bar["close"])
            if pd.isna(close) or close <= 0:
                continue
            settle = d(close)
            fx = self._fx(ts, pos.instrument.currency)
            nav += prev_qty * pos.instrument.point_value * (settle - prev_settle) * fx
        return nav

    def _filter_nonmember_increases(
        self, ts: pd.Timestamp, orders: list[OrderRequest]
    ) -> list[OrderRequest]:
        """Allow only exits/reductions for names that are not current index members on the
        execution date; skip increases/new entries (e.g. a constituent removed between the
        day-T signal and the T+1 close) quietly instead of emitting a rejected-order error on
        every subsequent rebalance."""
        # Only PIT-membership callables (the production service path) carry the date-aware
        # membership transitions this filter targets; keep explicit static memberships passed
        # directly to execute_orders/tests on the normal reject-and-record path.
        if self._index_membership is None or not callable(self._index_membership):
            return orders
        day = ts.date()
        kept: list[OrderRequest] = []
        for order in orders:
            if _membership_lookup(self._index_membership, order.symbol, day):
                kept.append(order)
                continue
            cur = order.current_quantity
            tgt = order.target_quantity
            is_exit = abs(tgt) < abs(cur) and (
                cur == 0 or tgt == 0 or (cur > 0) == (tgt > 0)
            )
            if is_exit:
                kept.append(order)
        return kept

    # ----------------------------------------------------------------------------------
    # cash & postings
    # ----------------------------------------------------------------------------------
    def _post(
        self,
        ts: pd.Timestamp,
        description: str,
        postings: list[Posting],
        *,
        reference: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> JournalEntry:
        return self._ledger.post(
            ts.date(), description, postings, reference=reference, metadata=metadata
        )

    def _can_borrow(self) -> bool:
        """Borrowing is permitted only when both margin and revolver permissions are enabled."""
        return bool(self.config.allow_margin and self.config.allow_revolver)

    @staticmethod
    def _collateral_account(symbol: str) -> str:
        return f"{SHORT_COLLATERAL}:{symbol}"

    @staticmethod
    def _margin_account(symbol: str) -> str:
        return f"{FUTURES_MARGIN}:{symbol}"

    def _borrow_base(
        self, ts: pd.Timestamp, amount: Decimal, *, reason: str = "liquidity"
    ) -> None:
        if amount <= 0:
            return
        if not self._can_borrow():
            raise InsufficientCashError(
                f"borrowing disabled (allow_margin={self.config.allow_margin}, "
                f"allow_revolver={self.config.allow_revolver})"
            )
        self._post(
            ts,
            "Revolver draw / margin borrow",
            [
                Posting.base(CASH, amount, self._base),
                Posting.base(MARGIN_LOAN, -amount, self._base),
            ],
            metadata={"event": "margin_borrow", "facility": "revolver", "reason": reason},
        )
        self._day_borrow_amount += amount
        self._day_borrow_count += 1
        self._day_borrow_reasons[reason] = self._day_borrow_reasons.get(reason, Decimal("0")) + amount

    def _flush_daily_margin_events(self, ts: pd.Timestamp) -> None:
        """Emit one consolidated financing event for the day's revolver activity.

        Individual fills/charges may draw the facility several times intraday; those draws are
        summed with an explicit reason breakdown, starting/ending loan balance and annualized
        rate so the Events tab explains both how much was borrowed and why. Auto-repayments are
        folded into the same daily summary (or shown as a standalone repayment event on days
        without new draws).
        """
        draws = self._day_borrow_amount
        repaid = self._day_repay_amount
        ending_loan = max(-self._ledger.base_balance(MARGIN_LOAN), Decimal("0"))
        if draws > 0:
            try:
                rate = float(self._policy(ts, self._base) + d(self.config.margin_spread))
            except Exception:  # noqa: BLE001 - rate is informational only
                rate = float(self.config.margin_spread)
            reasons = {
                key: float(value)
                for key, value in sorted(self._day_borrow_reasons.items())
                if value > 0
            }
            event: dict[str, Any] = {
                "date": ts.date().isoformat(),
                "event": "margin_borrow",
                "facility": "revolver",
                "currency": self._base,
                "amount": float(draws),
                "draw_count": self._day_borrow_count,
                "starting_balance": float(self._day_start_loan),
                "ending_balance": float(ending_loan),
                "rate_annualized": rate,
                "reasons": reasons,
            }
            if repaid > 0:
                event["repaid"] = float(repaid)
            self._events.append(event)
        elif repaid > 0:
            self._events.append(
                {
                    "date": ts.date().isoformat(),
                    "event": "margin_repayment",
                    "facility": "revolver",
                    "currency": self._base,
                    "amount": float(repaid),
                    "starting_balance": float(self._day_start_loan),
                    "ending_balance": float(ending_loan),
                    "rate_annualized": float(
                        self._policy(ts, self._base) + d(self.config.margin_spread)
                    ),
                }
            )
        self._day_borrow_amount = Decimal("0")
        self._day_borrow_count = 0
        self._day_borrow_reasons = {}
        self._day_repay_amount = Decimal("0")

    def _restricted_local(self, currency: str) -> Decimal:
        total = Decimal("0")
        for sym, ccy in self._collateral_currency.items():
            if ccy == currency:
                total += self._ledger.local_balance(self._collateral_account(sym), currency)
        return total

    def _margin_local_for_currency(self, currency: str) -> Decimal:
        total = Decimal("0")
        for sym, ccy in self._margin_currency.items():
            if ccy == currency:
                total += self._ledger.local_balance(self._margin_account(sym), currency)
        return total

    def _free_cash(self, currency: str) -> Decimal:
        # `asset:cash` is unrestricted operating cash; restricted collateral / futures margin
        # live in their own ledger subaccounts and parked cash is disinvested explicitly.
        return self._ledger.local_balance(CASH, currency)

    def _total_free_cash_base(self, ts: pd.Timestamp) -> Decimal:
        cash_local = self._ledger.account_local_balances(CASH)
        parked_local = self._ledger.account_local_balances(PARKED_CASH)
        total = Decimal("0")
        for ccy in set(cash_local) | set(parked_local):
            bal = cash_local.get(ccy, Decimal("0")) + parked_local.get(ccy, Decimal("0"))
            if bal != 0:
                total += bal * self._fx(ts, ccy)
        return total

    def _disinvest_parked(self, ts: pd.Timestamp, currency: str, amount_local: Decimal) -> Decimal:
        if amount_local <= 0:
            return Decimal("0")
        parked = self._ledger.local_balance(PARKED_CASH, currency)
        transfer = min(max(parked, Decimal("0")), amount_local)
        if transfer > 0:
            fx = self._fx(ts, currency)
            self._post(
                ts,
                f"Disinvest parked cash {currency}",
                [
                    Posting.local(CASH, transfer, currency, fx),
                    Posting.local(PARKED_CASH, -transfer, currency, fx),
                ],
                metadata={"event": "cash_sweep_disinvest", "currency": currency},
            )
        return transfer

    def _ensure_base_liquidity(
        self, ts: pd.Timestamp, amount_base: Decimal, *, reason: str = "fx_conversion"
    ) -> None:
        if amount_base <= 0:
            return
        free = self._free_cash(self._base)
        if free >= amount_base:
            return
        need = amount_base - free
        need -= self._disinvest_parked(ts, self._base, need)
        if need > 0:
            if not self._can_borrow():
                raise InsufficientCashError(
                    f"insufficient {self._base} cash: need {amount_base}, free {free}"
                )
            self._borrow_base(ts, need, reason=reason)

    def _add_cash(
        self, ts: pd.Timestamp, currency: str, amount_local: Decimal, *, reason: str = "liquidity"
    ) -> None:
        """Raise local cash externally (conversion from base or base-currency borrowing)."""
        if amount_local <= 0:
            return
        if currency == self._base:
            if not self._can_borrow():
                raise InsufficientCashError(
                    f"insufficient {currency} cash: need {amount_local}"
                )
            self._borrow_base(ts, amount_local, reason=reason)
            return
        fx = self._fx(ts, currency)
        base_paid = amount_local * fx * (_ONE + d(self.config.fx_spread_bps) / d("10000"))
        self._ensure_base_liquidity(ts, base_paid, reason=reason)
        base_to = amount_local * fx
        loss = base_paid - base_to
        postings = [
            Posting.local(CASH, amount_local, currency, fx),
            Posting.local(CASH, -base_paid, self._base, _ONE),
        ]
        if loss > 0:
            postings.append(Posting.local(FX_LOSS, loss, self._base, _ONE))
        self._post(
            ts,
            f"FX conversion {self._base}->{currency}",
            postings,
            metadata={"event": "fx_conversion", "from": self._base, "to": currency},
        )
        self._events.append({"date": ts.date().isoformat(), "event": "fx_conversion",
                             "from": self._base, "to": currency,
                             "local_amount": float(amount_local)})

    def _ensure_cash(
        self,
        ts: pd.Timestamp,
        currency: str,
        amount_local: Decimal,
        *,
        reason: str = "trade_settlement",
    ) -> None:
        """Ensure *unrestricted* `currency` cash covers `amount_local`."""
        if amount_local <= 0:
            return
        shortfall = amount_local - self._free_cash(currency)
        if shortfall <= 0:
            return
        shortfall -= self._disinvest_parked(ts, currency, shortfall)
        if shortfall > 0:
            self._add_cash(ts, currency, shortfall, reason=reason)

    def _required_short_collateral_local(self, pos: PositionState) -> Decimal:
        if pos.is_future or pos.quantity >= 0 or pos.last_price_local is None:
            return Decimal("0")
        return abs(pos.quantity) * pos.last_price_local * d(self.config.short_collateral_ratio)

    def _sync_short_collateral(self, ts: pd.Timestamp) -> None:
        """Maintain per-short ledger collateral subaccounts at `short_collateral_ratio` x short
        market value, marked daily.  Each `asset:short_collateral:<SYMBOL>` is funded from
        unrestricted cash (disinvesting parked cash or drawing the revolver/margin facility when
        needed) and released back to cash on cover/when the requirement falls."""
        targets: dict[str, Decimal] = {}
        ccy_by_symbol: dict[str, str] = {}
        for sym, pos in self._positions.items():
            req = self._required_short_collateral_local(pos)
            if req > 0:
                targets[sym] = req
                ccy_by_symbol[sym] = pos.instrument.currency
                self._collateral_currency[sym] = pos.instrument.currency
        symbols = set(self._collateral_currency) | set(targets)
        for sym in sorted(symbols):
            ccy = ccy_by_symbol.get(sym) or self._collateral_currency.get(sym)
            if not ccy:
                continue
            target = targets.get(sym, Decimal("0"))
            account = self._collateral_account(sym)
            current = self._ledger.local_balance(account, ccy)
            diff = target - current
            if abs(diff) <= _TOL:
                continue
            fx = self._fx(ts, ccy)
            if diff > 0:
                cash_available = self._ledger.local_balance(CASH, ccy)
                if cash_available < diff:
                    deficit = diff - cash_available
                    deficit -= self._disinvest_parked(ts, ccy, deficit)
                    if deficit > 0:
                        self._add_cash(ts, ccy, deficit, reason="short_collateral")
                self._post(
                    ts,
                    f"Pledge short collateral {sym}",
                    [
                        Posting.local(account, diff, ccy, fx),
                        Posting.local(CASH, -diff, ccy, fx),
                    ],
                    metadata={
                        "event": "short_collateral_pledge", "symbol": sym,
                        "currency": ccy, "amount_local": float(diff),
                        "required_local": float(target),
                    },
                )
                self._events.append({
                    "date": ts.date().isoformat(), "event": "short_collateral_pledge",
                    "symbol": sym, "currency": ccy, "amount_local": float(diff),
                    "required_local": float(target),
                })
            else:
                release = -diff
                self._post(
                    ts,
                    f"Release short collateral {sym}",
                    [
                        Posting.local(CASH, release, ccy, fx),
                        Posting.local(account, -release, ccy, fx),
                    ],
                    metadata={
                        "event": "short_collateral_release", "symbol": sym,
                        "currency": ccy, "amount_local": float(release),
                        "required_local": float(target),
                    },
                )
                self._events.append({
                    "date": ts.date().isoformat(), "event": "short_collateral_release",
                    "symbol": sym, "currency": ccy, "amount_local": float(release),
                    "required_local": float(target),
                })

    def _release_short_collateral_for_symbol(
        self, ts: pd.Timestamp, symbol: str, currency: str, amount_local: Decimal
    ) -> Decimal:
        """Transfer proportional collateral for a cover from the symbol subaccount back to cash."""
        if amount_local <= 0:
            return Decimal("0")
        account = self._collateral_account(symbol)
        current = self._ledger.local_balance(account, currency)
        release = min(max(current, Decimal("0")), amount_local)
        if release > 0:
            fx = self._fx(ts, currency)
            self._post(
                ts,
                f"Release short collateral on cover {symbol}",
                [
                    Posting.local(CASH, release, currency, fx),
                    Posting.local(account, -release, currency, fx),
                ],
                metadata={
                    "event": "short_collateral_release", "symbol": symbol,
                    "currency": currency, "amount_local": float(release), "reason": "cover",
                },
            )
        return release

    def _ensure_cash_buffer(self, ts: pd.Timestamp) -> None:
        """Maintain the configured free-cash floor (fraction of NAV) across operating + parked
        cash.  A shortfall draws the revolver/margin facility when permitted."""
        pct = d(self.config.min_cash_pct)
        if pct <= 0:
            return
        nav = self._ledger.net_assets()
        if nav <= 0:
            return
        target = nav * pct
        current = self._total_free_cash_base(ts)
        shortfall = target - current
        if shortfall <= _TOL:
            return
        if self._can_borrow():
            self._borrow_base(ts, shortfall, reason="cash_buffer_topup")
        else:
            self._events.append({
                "date": ts.date().isoformat(), "event": "cash_buffer_shortfall",
                "amount_base": float(shortfall), "target_base": float(target),
                "available_base": float(current),
            })

    # ----------------------------------------------------------------------------------
    # trade application
    # ----------------------------------------------------------------------------------
    def _apply_fill(
        self, ts: pd.Timestamp, fill: Fill, fx_map: Mapping[str, Decimal]
    ) -> list[tuple[str, Decimal, Decimal]]:
        """Post a fill to the ledger and update positions.  Returns futures trades for EOD."""
        inst = self._master.get(fill.symbol)
        fx = self._fx(ts, inst.currency)
        if inst.is_future:
            return self._apply_futures_fill(ts, fill, inst, fx)
        return self._apply_equity_fill(ts, fill, inst, fx)

    def _equity_fill_price(self, fill: Fill) -> Decimal:
        return fill.fill_price

    def _apply_equity_fill(
        self, ts: pd.Timestamp, fill: Fill, inst: Instrument, fx: Decimal
    ) -> list[tuple[str, Decimal, Decimal]]:
        """Apply an equity fill, splitting position flips into close/open legs."""
        side = fill.side.upper()
        qty = fill.quantity
        commission = fill.commission_local
        price = fill.fill_price
        pos = self._positions.get(fill.symbol)
        current = pos.quantity if pos is not None else Decimal("0")

        if side == "SELL":
            if current > 0:
                close_q = qty if qty <= current else current
                comm_part = commission * close_q / qty
                self._close_long(ts, fill, inst, fx, close_q, comm_part, price)
                remainder = qty - close_q
                if remainder > _TOL:
                    self._open_short(ts, fill, inst, fx, remainder, commission - comm_part, price)
            else:
                self._open_short(ts, fill, inst, fx, qty, commission, price)
        else:  # BUY
            if current < 0:
                cover_q = qty if qty <= abs(current) else abs(current)
                comm_part = commission * cover_q / qty
                self._cover_short(ts, fill, inst, fx, cover_q, comm_part, price)
                remainder = qty - cover_q
                if remainder > _TOL:
                    self._open_long(ts, fill, inst, fx, remainder, commission - comm_part, price)
            else:
                self._open_long(ts, fill, inst, fx, qty, commission, price)
        return []

    def _open_long(self, ts, fill, inst, fx, qty, commission, price):
        notional = qty * price
        total = notional + commission
        self._ensure_cash(ts, inst.currency, total, reason="trade_settlement")
        account = f"{SECURITIES}:{fill.symbol}"
        self._post(
            ts,
            f"Buy {qty} {fill.symbol} @ {price}",
            [
                Posting.base(account, notional * fx, self._base),
                Posting.local(COMMISSION_EXPENSE, commission, inst.currency, fx),
                Posting.local(CASH, -total, inst.currency, fx),
            ],
            reference=f"fill:{fill.symbol}:{ts.date().isoformat()}:BUY",
            metadata={"symbol": fill.symbol, "side": "BUY"},
        )
        pos = self._positions.get(fill.symbol)
        if pos is None:
            pos = PositionState(fill.symbol, inst)
            self._positions[fill.symbol] = pos
        pos.quantity += qty
        pos.carrying_base += notional * fx
        pos.last_price_local = price

    def _close_long(self, ts, fill, inst, fx, qty, commission, price):
        pos = self._positions.get(fill.symbol)
        if pos is None or pos.quantity < qty - _TOL:
            raise RuntimeError(f"cannot sell {qty} {fill.symbol}: position is {pos.quantity if pos else 0}")
        notional = qty * price
        carrying_removed = pos.carrying_base * (qty / pos.quantity)
        proceeds_local = notional - commission
        realized_plug = carrying_removed - notional * fx
        account = f"{SECURITIES}:{fill.symbol}"
        self._post(
            ts,
            f"Sell {qty} {fill.symbol} @ {price}",
            [
                Posting.local(CASH, proceeds_local, inst.currency, fx),
                Posting.local(COMMISSION_EXPENSE, commission, inst.currency, fx),
                Posting.base(account, -carrying_removed, self._base),
                Posting.base(REALIZED_GAIN, realized_plug, self._base),
            ],
            reference=f"fill:{fill.symbol}:{ts.date().isoformat()}:SELL",
            metadata={"symbol": fill.symbol, "side": "SELL"},
        )
        pos.quantity -= qty
        pos.carrying_base -= carrying_removed
        if abs(pos.quantity) <= _TOL:
            self._positions.pop(fill.symbol, None)

    def _open_short(self, ts, fill, inst, fx, qty, commission, price):
        notional = qty * price
        liability = notional * fx
        account = f"{SHORT_SECURITY}:{fill.symbol}"
        self._post(
            ts,
            f"Short sell {qty} {fill.symbol} @ {price}",
            [
                Posting.local(CASH, notional, inst.currency, fx),
                Posting.base(account, -liability, self._base),
                Posting.local(COMMISSION_EXPENSE, commission, inst.currency, fx),
                Posting.local(CASH, -commission, inst.currency, fx),
            ],
            reference=f"fill:{fill.symbol}:{ts.date().isoformat()}:SHORT",
            metadata={"symbol": fill.symbol, "side": "SELL", "position_effect": "open_short"},
        )
        pos = self._positions.get(fill.symbol)
        if pos is None:
            pos = PositionState(fill.symbol, inst)
            self._positions[fill.symbol] = pos
        pos.quantity -= qty
        pos.liability_base += liability
        pos.last_price_local = price
        self._sync_short_collateral(ts)
        self._events.append({
            "date": ts.date().isoformat(), "event": "short_sale", "symbol": fill.symbol,
            "quantity": float(qty), "price": float(price),
            "collateral_required_local": float(qty * price * d(self.config.short_collateral_ratio)),
        })

    def _cover_short(self, ts, fill, inst, fx, qty, commission, price):
        pos = self._positions.get(fill.symbol)
        if pos is None or pos.quantity > -qty + _TOL:
            raise RuntimeError(f"cannot cover {qty} {fill.symbol}: position is {pos.quantity if pos else 0}")
        abs_qty = abs(pos.quantity)
        notional = qty * price
        liability_removed = pos.liability_base * (qty / abs_qty)
        collateral_account = self._collateral_account(fill.symbol)
        collateral_now = self._ledger.local_balance(collateral_account, inst.currency)
        released = collateral_now * (qty / abs_qty) if collateral_now > 0 else Decimal("0")
        self._release_short_collateral_for_symbol(ts, fill.symbol, inst.currency, released)
        total = notional + commission
        self._ensure_cash(ts, inst.currency, total, reason="short_cover")
        account = f"{SHORT_SECURITY}:{fill.symbol}"
        realized_plug = notional * fx - liability_removed
        self._post(
            ts,
            f"Cover short {qty} {fill.symbol} @ {price}",
            [
                Posting.base(account, liability_removed, self._base),
                Posting.local(COMMISSION_EXPENSE, commission, inst.currency, fx),
                Posting.local(CASH, -total, inst.currency, fx),
                Posting.base(REALIZED_GAIN, realized_plug, self._base),
            ],
            reference=f"fill:{fill.symbol}:{ts.date().isoformat()}:COVER",
            metadata={"symbol": fill.symbol, "side": "BUY", "position_effect": "cover_short"},
        )
        pos.quantity += qty
        pos.liability_base -= liability_removed
        if abs(pos.quantity) <= _TOL:
            self._positions.pop(fill.symbol, None)
        self._sync_short_collateral(ts)
        self._events.append({
            "date": ts.date().isoformat(), "event": "short_cover", "symbol": fill.symbol,
            "quantity": float(qty), "price": float(price),
        })

    def _process_roll_events(self, ts: pd.Timestamp, day_trades: list, fx_map: Mapping[str, Decimal]) -> None:
        """Roll dated futures positions at today's close proxy: close old contract, open the new
        contract for the same signed contract count, paying two auction spreads + commissions."""
        from decimal import ROUND_CEILING, ROUND_FLOOR

        for old_sym, new_sym in self._roll_events.get(ts, []):
            pos = self._positions.get(old_sym)
            if pos is None or abs(pos.quantity) <= _TOL or not pos.is_future:
                continue
            old_bar = self._bar(old_sym, ts)
            new_bar = self._bar(new_sym, ts)
            if old_bar is None or new_bar is None:
                self._events.append({
                    "date": ts.date().isoformat(), "event": "futures_roll_skipped",
                    "from": old_sym, "to": new_sym, "reason": "missing_contract_bar",
                })
                continue
            old_inst = self._master.get(old_sym)
            new_inst = self._master.get(new_sym)
            signed_qty = pos.quantity
            qty = abs(signed_qty)
            cfg = self.config.execution
            total_bps = d(cfg.auction_spread_bps + cfg.slippage_bps)

            def make_roll_fill(sym, inst, side, close_px, reason):
                sign = Decimal("1") if side == "BUY" else Decimal("-1")
                raw_px = close_px * (_ONE + sign * total_bps / Decimal("10000"))
                tick = inst.tick_size if inst.tick_size > 0 else d("0.01")
                rounding = ROUND_CEILING if side == "BUY" else ROUND_FLOOR
                px = (raw_px / tick).to_integral_value(rounding=rounding) * tick
                if px <= 0:
                    px = close_px
                comm = qty * d(cfg.futures_commission_per_contract)
                if cfg.commission_bps:
                    comm += qty * px * inst.point_value * d(cfg.commission_bps) / Decimal("10000")
                return Fill(
                    symbol=sym, side=side, quantity=qty, date=ts.date(),
                    close_price=close_px, fill_price=px,
                    notional_local=qty * px * inst.point_value, commission_local=comm,
                    currency=inst.currency, participation=Decimal("0"), total_bps=total_bps,
                    asset_class="future", order_reason=reason, multiplier=inst.point_value,
                )

            old_close = d(float(old_bar["close"]))
            new_close = d(float(new_bar["close"]))
            close_side = "SELL" if signed_qty > 0 else "BUY"
            open_side = "BUY" if signed_qty > 0 else "SELL"
            close_fill = make_roll_fill(old_sym, old_inst, close_side, old_close, "futures_roll_close")
            open_fill = make_roll_fill(new_sym, new_inst, open_side, new_close, "futures_roll_open")
            self._fills.append(close_fill)
            day_trades.extend(self._apply_fill(ts, close_fill, fx_map))
            self._fills.append(open_fill)
            day_trades.extend(self._apply_fill(ts, open_fill, fx_map))
            self._transfer_margin_on_roll(ts, old_sym, new_sym, qty, old_inst, new_inst)
            roll_spread_cost_local = (
                abs(close_fill.fill_price - old_close) * qty * old_inst.point_value
                + abs(open_fill.fill_price - new_close) * qty * new_inst.point_value
            )
            self._events.append({
                "date": ts.date().isoformat(), "event": "futures_roll",
                "from": old_sym, "to": new_sym, "contracts": float(qty),
                "side": "long" if signed_qty > 0 else "short",
                "old_close": float(old_close), "new_close": float(new_close),
                "old_fill": float(close_fill.fill_price), "new_fill": float(open_fill.fill_price),
                "commission_local": float(close_fill.commission_local + open_fill.commission_local),
                "roll_spread_cost_local": float(roll_spread_cost_local),
                "currency": old_inst.currency,
            })

    def _apply_futures_fill(
        self, ts: pd.Timestamp, fill: Fill, inst: Instrument, fx: Decimal
    ) -> list[tuple[str, Decimal, Decimal]]:
        commission = fill.commission_local
        self._ensure_cash(ts, inst.currency, commission, reason="trade_settlement")
        self._post(
            ts,
            f"Futures {fill.side} {fill.quantity} {fill.symbol} @ {fill.fill_price}",
            [
                Posting.local(COMMISSION_EXPENSE, commission, inst.currency, fx),
                Posting.local(CASH, -commission, inst.currency, fx),
            ],
            reference=f"fill:{fill.symbol}:{ts.date().isoformat()}:{fill.side}",
            metadata={"symbol": fill.symbol, "side": fill.side, "asset_class": "future"},
        )
        signed_qty = fill.quantity if fill.side == "BUY" else -fill.quantity
        pos = self._positions.get(fill.symbol)
        if pos is None:
            pos = PositionState(fill.symbol, inst)
            self._positions[fill.symbol] = pos
        pos.quantity += signed_qty
        pos.last_price_local = fill.fill_price
        if abs(pos.quantity) <= _TOL:
            self._positions.pop(fill.symbol, None)
        return [(fill.symbol, signed_qty, fill.fill_price)]

    # ----------------------------------------------------------------------------------
    # corporate actions, futures settlement, interest, marking
    # ----------------------------------------------------------------------------------
    def _apply_splits(self, ts: pd.Timestamp) -> None:
        """Apply split factors at the start of the ex-date (before marks/trades).  Norgate's
        raw-vs-CAPITAL ratio jumps on the ex-date row, which is where `split_factor` is set.

        Unfilled residual orders created before the ex-date are expressed in pre-split shares;
        scale their quantities as well so a stock split cannot leave a residual order buying or
        selling only half of the intended post-split position.
        """
        split_by_symbol = dict(self._split_events.get(ts, []))
        if not split_by_symbol:
            return

        for sym, split in split_by_symbol.items():
            pos = self._positions.get(sym)
            if pos is not None and not pos.is_future:
                old_qty = pos.quantity
                pos.quantity = pos.quantity * d(split)
                self._events.append(
                    {"date": ts.date().isoformat(), "event": "split", "symbol": sym,
                     "factor": split, "old_quantity": float(old_qty),
                     "new_quantity": float(pos.quantity)}
                )
            for order in self._residuals:
                if order.symbol != sym:
                    continue
                factor = d(split)
                order.quantity = order.quantity * factor
                order.current_quantity = order.current_quantity * factor
                order.target_quantity = order.target_quantity * factor

    def _handle_stale_positions(
        self, ts: pd.Timestamp, fx_map: Mapping[str, Decimal]
    ) -> None:
        """Liquidate held equities that have had no bar for `delisting_grace_sessions`.

        Norgate keeps a delisted symbol's history but stops producing bars.  Holding it
        forever at the last close would hide a real loss and trap the position; instead, after
        the grace period, sell at the last close minus `delisting_haircut_bps` (default 10%),
        post the trade through the normal ledger path and record a `delisting_liquidation`
        event so the assumption is visible in the blotter.
        """
        cfg = self.config
        for sym, pos in list(self._positions.items()):
            if pos.is_future:
                continue
            if self._bar(sym, ts) is not None:
                self._missing_sessions.pop(sym, None)
                continue
            bars = self._bars_prepared.get(sym)
            if bars is None or bars.empty or bars.index.max() >= ts:
                continue
            if pos.last_price_local is None:
                continue
            count = self._missing_sessions.get(sym, 0) + 1
            self._missing_sessions[sym] = count
            if count < cfg.delisting_grace_sessions:
                continue
            inst = pos.instrument
            fx = self._fx(ts, inst.currency)
            from decimal import ROUND_CEILING, ROUND_FLOOR

            last_price = pos.last_price_local
            haircut = d(cfg.delisting_haircut_bps) / d("10000")
            is_short = pos.quantity < 0
            raw_fill = last_price * (_ONE + haircut) if is_short else last_price * (_ONE - haircut)
            tick = inst.tick_size if inst.tick_size > 0 else d("0.01")
            rounding = ROUND_CEILING if is_short else ROUND_FLOOR
            fill_price = (raw_fill / tick).to_integral_value(rounding=rounding) * tick
            if fill_price <= 0:
                fill_price = last_price
            qty = abs(pos.quantity)
            notional = qty * fill_price
            fill = Fill(
                symbol=sym,
                side="BUY" if is_short else "SELL",
                quantity=qty,
                date=ts.date(),
                close_price=last_price,
                fill_price=fill_price,
                notional_local=notional,
                commission_local=Decimal("0"),
                currency=inst.currency,
                participation=Decimal("0"),
                total_bps=d(cfg.delisting_haircut_bps),
                asset_class="equity",
                order_reason="delisting_liquidation",
            )
            self._fills.append(fill)
            self._apply_equity_fill(ts, fill, inst, fx)
            self._missing_sessions.pop(sym, None)
            self._events.append(
                {
                    "date": ts.date().isoformat(),
                    "event": "delisting_liquidation",
                    "symbol": sym,
                    "quantity": float(qty),
                    "side": fill.side,
                    "last_price": float(last_price),
                    "liquidation_price": float(fill_price),
                    "haircut_bps": float(cfg.delisting_haircut_bps),
                    "sessions_missing": count,
                }
            )

    def _apply_corporate_actions(self, ts: pd.Timestamp, fx_map: Mapping[str, Decimal]) -> None:
        for sym, pos in list(self._positions.items()):
            if pos.is_future:
                continue
            bar = self._bar(sym, ts)
            if bar is None:
                continue
            div = float(bar.get("dividend", 0.0) or 0.0)
            if div <= 0:
                continue
            fx = self._fx(ts, pos.instrument.currency)
            if pos.quantity > 0:
                div_local = pos.quantity * d(div)
                self._post(
                    ts,
                    f"Dividend {sym} {div}/share",
                    [
                        Posting.local(CASH, div_local, pos.instrument.currency, fx),
                        Posting.local(DIVIDEND_INCOME, -div_local, pos.instrument.currency, fx),
                    ],
                    metadata={"symbol": sym, "event": "dividend"},
                )
                self._events.append({
                    "date": ts.date().isoformat(), "event": "dividend", "symbol": sym,
                    "amount_per_share": div, "quantity": float(pos.quantity),
                    "cash_local": float(div_local), "currency": pos.instrument.currency,
                })
            elif pos.quantity < 0:
                # Short seller owes the dividend to the stock lender.
                div_local = abs(pos.quantity) * d(div)
                self._ensure_cash(ts, pos.instrument.currency, div_local, reason="short_dividend")
                self._post(
                    ts,
                    f"Dividend paid on short {sym} {div}/share",
                    [
                        Posting.local(DIVIDEND_EXPENSE, div_local, pos.instrument.currency, fx),
                        Posting.local(CASH, -div_local, pos.instrument.currency, fx),
                    ],
                    metadata={"symbol": sym, "event": "short_dividend_paid"},
                )
                self._events.append({
                    "date": ts.date().isoformat(), "event": "short_dividend_paid", "symbol": sym,
                    "amount_per_share": div, "quantity": float(abs(pos.quantity)),
                    "cash_local": float(div_local), "currency": pos.instrument.currency,
                })

    def _transfer_margin_on_roll(
        self, ts: pd.Timestamp, old_sym: str, new_sym: str,
        qty: Decimal, old_inst: Instrument, new_inst: Instrument,
    ) -> None:
        """Transfer initial margin from the expiring contract subaccount to the new contract
        subaccount so a roll does not needlessly round-trip cash or borrow."""
        if old_inst.currency != new_inst.currency:
            return
        ccy = old_inst.currency
        old_acct = self._margin_account(old_sym)
        new_acct = self._margin_account(new_sym)
        old_bal = max(self._ledger.local_balance(old_acct, ccy), Decimal("0"))
        if old_bal <= _TOL:
            return
        new_required = new_inst.initial_margin_for(qty)
        new_current = max(self._ledger.local_balance(new_acct, ccy), Decimal("0"))
        transfer = min(old_bal, max(new_required - new_current, Decimal("0")))
        if transfer <= _TOL:
            return
        fx = self._fx(ts, ccy)
        self._margin_currency[old_sym] = ccy
        self._margin_currency[new_sym] = ccy
        self._post(
            ts,
            f"Transfer futures margin {old_sym} -> {new_sym}",
            [
                Posting.local(new_acct, transfer, ccy, fx),
                Posting.local(old_acct, -transfer, ccy, fx),
            ],
            metadata={
                "event": "futures_margin_transfer", "from": old_sym, "to": new_sym,
                "currency": ccy, "amount_local": float(transfer),
            },
        )
        self._events.append({
            "date": ts.date().isoformat(), "event": "futures_margin_transfer",
            "from": old_sym, "to": new_sym, "currency": ccy,
            "amount_local": float(transfer),
        })

    def _draw_excess_futures_margin_for_vm(
        self, ts: pd.Timestamp, sym: str, inst: Instrument, loss_local: Decimal
    ) -> Decimal:
        """Transfer excess futures margin (above maintenance requirement) to cash to fund a
        negative daily settlement.  Returns the local-currency amount drawn."""
        if loss_local <= 0:
            return Decimal("0")
        ccy = inst.currency
        account = self._margin_account(sym)
        current = max(self._ledger.local_balance(account, ccy), Decimal("0"))
        if current <= _TOL:
            return Decimal("0")
        pos = self._positions.get(sym)
        qty = pos.quantity if pos is not None else Decimal("0")
        maintenance = inst.maintenance_margin_for(qty) if pos is not None else Decimal("0")
        excess = max(current - maintenance, Decimal("0"))
        draw = min(loss_local, excess)
        if draw <= _TOL:
            return Decimal("0")
        fx = self._fx(ts, ccy)
        self._post(
            ts,
            f"Use excess futures margin for variation margin {sym}",
            [
                Posting.local(CASH, draw, ccy, fx),
                Posting.local(account, -draw, ccy, fx),
            ],
            metadata={
                "event": "futures_margin_vm_draw", "symbol": sym,
                "currency": ccy, "amount_local": float(draw),
            },
        )
        self._events.append({
            "date": ts.date().isoformat(), "event": "futures_margin_vm_draw",
            "symbol": sym, "currency": ccy, "amount_local": float(draw),
        })
        return draw

    def _settle_futures(
        self,
        ts: pd.Timestamp,
        day_trades: list[tuple[str, Decimal, Decimal]],
        fx_map: Mapping[str, Decimal],
    ) -> None:
        trades_by_symbol: dict[str, list[tuple[Decimal, Decimal]]] = {}
        for sym, signed_qty, price in day_trades:
            trades_by_symbol.setdefault(sym, []).append((signed_qty, price))
        open_futures = {s for s, p in self._positions.items() if p.is_future}
        symbols = set(self._futures_prev) | open_futures | set(trades_by_symbol)
        for sym in symbols:
            inst = self._master.get(sym)
            if not inst.is_future:
                continue
            prev_qty, prev_settle = self._futures_prev.get(sym, (Decimal("0"), Decimal("0")))
            trades = trades_by_symbol.get(sym, [])
            bar = self._bar(sym, ts)
            close = None
            if bar is not None:
                try:
                    c = float(bar["close"])
                    if pd.notna(c) and c > 0:
                        close = d(c)
                except (KeyError, TypeError, ValueError):
                    close = None
            pos = self._positions.get(sym)
            if close is None:
                # No bar today: carry the previous settlement forward (no phantom P&L).
                settle = prev_settle if prev_settle else (pos.last_price_local if pos and pos.last_price_local else Decimal("0"))
            else:
                settle = close
            pnl_local = Decimal("0")
            if prev_qty != 0 and prev_settle > 0:
                pnl_local += prev_qty * inst.point_value * (settle - prev_settle)
            for signed_qty, trade_price in trades:
                pnl_local += signed_qty * inst.point_value * (settle - trade_price)
            if pnl_local != 0:
                fx = self._fx(ts, inst.currency)
                if pnl_local < 0:
                    # Excess margin in the contract's own subaccount (balance above its
                    # maintenance-margin requirement) is usable for variation margin before
                    # touching operating cash, parked cash, or the revolver.  Margin earns no
                    # interest, so drawing it first also preserves interest-bearing cash.
                    # The draw credits cash; ensure cash covers the full settlement debit.
                    self._draw_excess_futures_margin_for_vm(ts, sym, inst, -pnl_local)
                    self._ensure_cash(ts, inst.currency, -pnl_local, reason="futures_variation_margin")
                self._post(
                    ts,
                    f"Futures daily settlement {sym}",
                    [
                        Posting.local(CASH, pnl_local, inst.currency, fx),
                        Posting.local(FUTURES_MTM, -pnl_local, inst.currency, fx),
                    ],
                    metadata={"symbol": sym, "event": "futures_settlement"},
                )
            qty_end = self._positions[sym].quantity if sym in self._positions else Decimal("0")
            if qty_end != 0 and settle > 0:
                self._futures_prev[sym] = (qty_end, settle)
                if sym in self._positions:
                    self._positions[sym].last_price_local = settle
            else:
                self._futures_prev.pop(sym, None)
        self._adjust_margin_deposit(ts)

    def _adjust_margin_deposit(self, ts: pd.Timestamp) -> None:
        """Maintain per-contract futures margin subaccounts (`asset:futures_margin:<SYMBOL>`).

        New or increased positions are funded to initial margin.  A negative variation-margin
        draw may leave an existing contract's subaccount between its maintenance and initial
        requirements (the excess-margin VM buffer); it is only replenished to initial margin on
        a maintenance breach (a margin call) or when the position is increased.  Any balance
        above initial margin is released back to cash.  Closed contracts release everything.
        """
        required_by_symbol: dict[str, tuple[Decimal, Decimal, Decimal, str]] = {}
        for sym, pos in self._positions.items():
            if not pos.is_future:
                continue
            initial = pos.instrument.initial_margin_for(pos.quantity)
            maintenance = pos.instrument.maintenance_margin_for(pos.quantity)
            ccy = pos.instrument.currency
            self._margin_currency[sym] = ccy
            if abs(pos.quantity) > _TOL and initial > 0:
                required_by_symbol[sym] = (initial, maintenance, pos.quantity, ccy)
        symbols = set(self._margin_currency) | set(self._margin_qty) | set(required_by_symbol)
        for sym in sorted(symbols):
            account = self._margin_account(sym)
            if sym in required_by_symbol:
                initial, maintenance, qty, ccy = required_by_symbol[sym]
                current = self._ledger.local_balance(account, ccy)
                prev_qty = self._margin_qty.get(sym, Decimal("0"))
                increased = abs(qty) > abs(prev_qty) + _TOL
                if current <= _TOL or increased:
                    target = initial
                elif maintenance > 0 and current < maintenance - _TOL:
                    target = initial  # maintenance breach -> margin call restores initial
                elif current > initial + _TOL:
                    target = initial  # release excess above initial margin
                else:
                    target = current  # between maintenance and initial: leave VM buffer
                self._margin_qty[sym] = qty
            else:
                ccy = self._margin_currency.get(sym)
                self._margin_qty.pop(sym, None)
                if not ccy:
                    continue
                current = self._ledger.local_balance(account, ccy)
                if abs(current) <= _TOL:
                    continue
                initial = Decimal("0")
                target = Decimal("0")
            diff = target - current
            if abs(diff) <= _TOL:
                continue
            fx = self._fx(ts, ccy)
            if diff > 0:
                self._ensure_cash(ts, ccy, diff, reason="futures_margin")
                self._post(
                    ts,
                    f"Post futures margin deposit {sym} ({ccy})",
                    [
                        Posting.local(account, diff, ccy, fx),
                        Posting.local(CASH, -diff, ccy, fx),
                    ],
                    metadata={
                        "event": "futures_margin_posting", "symbol": sym,
                        "currency": ccy, "amount_local": float(diff),
                        "required_local": float(target),
                    },
                )
                self._events.append({
                    "date": ts.date().isoformat(), "event": "futures_margin_posting",
                    "symbol": sym, "currency": ccy, "amount_local": float(diff),
                })
            else:
                release = -diff
                self._post(
                    ts,
                    f"Release futures margin deposit {sym} ({ccy})",
                    [
                        Posting.local(CASH, release, ccy, fx),
                        Posting.local(account, -release, ccy, fx),
                    ],
                    metadata={
                        "event": "futures_margin_release", "symbol": sym,
                        "currency": ccy, "amount_local": float(release),
                        "required_local": float(target),
                    },
                )
                self._events.append({
                    "date": ts.date().isoformat(), "event": "futures_margin_release",
                    "symbol": sym, "currency": ccy, "amount_local": float(release),
                })

    def _accrue_interest(self, ts: pd.Timestamp, fx_map: Mapping[str, Decimal]) -> None:
        cfg = self.config
        day_count = d(cfg.interest_day_count)
        # 1. Auto-repay margin/revolver debt from free cash above the cash-buffer floor.
        if cfg.auto_repay_margin:
            loan = -self._ledger.base_balance(MARGIN_LOAN)
            if loan > 0:
                nav = self._ledger.net_assets()
                floor = max(nav, Decimal("0")) * d(cfg.min_cash_pct) if cfg.min_cash_pct > 0 else Decimal("0")
                total_free = self._total_free_cash_base(ts)
                repayable = max(total_free - floor, Decimal("0"))
                repay = min(loan, repayable)
                if repay > 0:
                    cash_base = self._ledger.local_balance(CASH, self._base)
                    if cash_base < repay:
                        needed = repay - cash_base
                        base_parked = self._ledger.local_balance(PARKED_CASH, self._base)
                        if base_parked > 0:
                            self._disinvest_parked(ts, self._base, min(needed, base_parked))
                    repay = min(repay, self._ledger.local_balance(CASH, self._base))
                    if repay > 0:
                        self._post(
                            ts,
                            "Automatic revolver / margin repayment from base cash",
                            [
                                Posting.base(MARGIN_LOAN, repay, self._base),
                                Posting.base(CASH, -repay, self._base),
                            ],
                            metadata={"event": "margin_repayment", "facility": "revolver"},
                        )
                        self._day_repay_amount += repay
        # 2. Sweep free operating cash into parked cash (sweep is a cash-management step,
        # independent of whether the policy rate is currently positive).
        if cfg.cash_sweep_enabled:
            for ccy in list(self._ledger.account_local_balances(CASH)):
                free = self._free_cash(ccy)
                if free <= 0:
                    continue
                fx = self._fx(ts, ccy)
                self._post(
                    ts,
                    f"Sweep operating cash to parked cash {ccy}",
                    [
                        Posting.local(PARKED_CASH, free, ccy, fx),
                        Posting.local(CASH, -free, ccy, fx),
                    ],
                    metadata={"event": "cash_sweep", "currency": ccy},
                )
        # 3. Interest earned on parked cash (or operating cash if sweep disabled).
        income_account = PARKED_CASH if cfg.cash_sweep_enabled else CASH
        for ccy, balance in self._ledger.account_local_balances(income_account).items():
            if balance <= 0:
                continue
            rate = self._policy(ts, ccy) - d(cfg.cash_parking_spread)
            if rate <= 0:
                continue
            interest = balance * rate / day_count
            fx = self._fx(ts, ccy)
            self._post(
                ts,
                f"Cash parking interest {ccy}",
                [
                    Posting.local(income_account, interest, ccy, fx),
                    Posting.local(INTEREST_INCOME, -interest, ccy, fx),
                ],
                metadata={"event": "cash_parking_interest", "currency": ccy},
            )
        # 4. Margin loan interest.
        loan = -self._ledger.base_balance(MARGIN_LOAN)
        if loan > 0:
            rate = self._policy(ts, self._base) + d(cfg.margin_spread)
            if rate > 0:
                interest = loan * rate / day_count
                self._post(
                    ts,
                    "Margin loan interest",
                    [
                        Posting.base(INTEREST_EXPENSE, interest, self._base),
                        Posting.base(MARGIN_LOAN, -interest, self._base),
                    ],
                    metadata={"event": "margin_interest"},
                )
        # 5. Short borrow fees accrue as a payable (no cash double-count).
        borrow_bps = d(cfg.short_borrow_bps)
        if borrow_bps > 0:
            for pos in self._positions.values():
                if pos.is_future or pos.quantity >= 0 or pos.last_price_local is None:
                    continue
                fx = self._fx(ts, pos.instrument.currency)
                short_mv_base = abs(pos.quantity) * pos.last_price_local * fx
                fee = short_mv_base * borrow_bps / d("10000") / day_count
                if fee <= 0:
                    continue
                self._post(
                    ts,
                    f"Short borrow fee accrual {pos.symbol}",
                    [
                        Posting.base(SHORT_BORROW_EXPENSE, fee, self._base),
                        Posting.base(SHORT_BORROW_PAYABLE, -fee, self._base),
                    ],
                    metadata={"symbol": pos.symbol, "event": "short_borrow_accrual"},
                )

    def _charge_mer(self, ts: pd.Timestamp, fx_map: Mapping[str, Decimal]) -> None:
        if self.config.mer_annual <= 0:
            return
        nav = self._ledger.net_assets()
        if nav <= 0:
            return
        fee = nav * d(self.config.mer_annual) / d(252)
        self._ensure_cash(ts, self._base, fee, reason="management_fee")
        self._post(
            ts,
            "Management fee accrual",
            [
                Posting.base(MER_EXPENSE, fee, self._base),
                Posting.base(CASH, -fee, self._base),
            ],
            metadata={"event": "mer"},
        )

    def _mark_to_market(self, ts: pd.Timestamp) -> None:
        base = self._base
        # 1. Equities: revalue long asset accounts / short liability accounts to market.
        for sym, pos in self._positions.items():
            if pos.is_future:
                continue
            bar = self._bar(sym, ts)
            if bar is not None:
                try:
                    close = float(bar["close"])
                    if pd.notna(close) and close > 0:
                        pos.last_price_local = d(close)
                except (KeyError, TypeError, ValueError):
                    pass
            if pos.last_price_local is None:
                continue
            fx = self._fx(ts, pos.instrument.currency)
            if pos.quantity >= 0:
                target = pos.quantity * pos.last_price_local * fx
                delta = target - pos.carrying_base
                if abs(delta) > _TOL:
                    account = f"{SECURITIES}:{sym}"
                    self._post(
                        ts,
                        f"Mark to market {sym}",
                        [
                            Posting.base(account, delta, base),
                            Posting.base(UNREALIZED_GAIN, -delta, base),
                        ],
                        metadata={"symbol": sym, "event": "mark_to_market"},
                    )
                    pos.carrying_base = target
            else:
                target = abs(pos.quantity) * pos.last_price_local * fx
                # Signed liability account balance is -liability_base.
                signed_delta = pos.liability_base - target
                if abs(signed_delta) > _TOL:
                    account = f"{SHORT_SECURITY}:{sym}"
                    self._post(
                        ts,
                        f"Mark to market short {sym}",
                        [
                            Posting.base(account, signed_delta, base),
                            Posting.base(UNREALIZED_GAIN, -signed_delta, base),
                        ],
                        metadata={"symbol": sym, "event": "mark_to_market_short"},
                    )
                    pos.liability_base = target
        # 2. FX translation of cash, parked cash and per-short collateral subaccounts.
        fx_currencies = (
            set(self._ledger.account_local_balances(CASH))
            | set(self._ledger.account_local_balances(PARKED_CASH))
            | set(self._collateral_currency.values())
        )
        target_cash_base = Decimal("0")
        for ccy in fx_currencies:
            local_total = (
                self._ledger.local_balance(CASH, ccy)
                + self._ledger.local_balance(PARKED_CASH, ccy)
                + self._restricted_local(ccy)
            )
            if local_total != 0:
                target_cash_base += local_total * self._fx(ts, ccy)
        collateral_accounts = [
            self._collateral_account(sym) for sym in self._collateral_currency
        ]
        current_cash_base = (
            self._ledger.base_balance(CASH)
            + self._ledger.base_balance(PARKED_CASH)
            + self._ledger.base_balance(FX_VALUATION)
            + sum((self._ledger.base_balance(a) for a in collateral_accounts), Decimal("0"))
        )
        diff = target_cash_base - current_cash_base
        if abs(diff) > _TOL:
            self._post(
                ts,
                "FX revaluation of cash and collateral",
                [
                    Posting.base(FX_VALUATION, diff, base),
                    Posting.base(FX_GAIN, -diff, base),
                ],
                metadata={"event": "fx_revaluation", "kind": "cash"},
            )
        # 3. FX translation of per-contract futures margin subaccounts.
        margin_accounts = [self._margin_account(sym) for sym in self._margin_currency]
        target_dep_base = Decimal("0")
        for ccy in set(self._margin_currency.values()):
            local_margin = self._margin_local_for_currency(ccy)
            if local_margin != 0:
                target_dep_base += local_margin * self._fx(ts, ccy)
        current_dep_base = (
            sum((self._ledger.base_balance(a) for a in margin_accounts), Decimal("0"))
            + self._ledger.base_balance(FUTURES_MARGIN_VALUATION)
        )
        dep_diff = target_dep_base - current_dep_base
        if abs(dep_diff) > _TOL:
            self._post(
                ts,
                "FX revaluation of futures margin",
                [
                    Posting.base(FUTURES_MARGIN_VALUATION, dep_diff, base),
                    Posting.base(FX_GAIN, -dep_diff, base),
                ],
                metadata={"event": "fx_revaluation", "kind": "margin_deposit"},
            )

    # ----------------------------------------------------------------------------------
    # reporting rows
    # ----------------------------------------------------------------------------------
    def _exposure_row(self, ts: pd.Timestamp, nav: Decimal) -> dict[str, Any]:
        cash_local = self._ledger.account_local_balances(CASH)
        parked_local = self._ledger.account_local_balances(PARKED_CASH)
        operating_base = sum(
            (bal * self._fx(ts, ccy) for ccy, bal in cash_local.items()), Decimal("0")
        )
        parked_base = sum(
            (bal * self._fx(ts, ccy) for ccy, bal in parked_local.items()), Decimal("0")
        )
        restricted_base = Decimal("0")
        for ccy in set(self._collateral_currency.values()):
            restricted_base += self._restricted_local(ccy) * self._fx(ts, ccy)
        futures_margin_base = Decimal("0")
        for ccy in set(self._margin_currency.values()):
            futures_margin_base += self._margin_local_for_currency(ccy) * self._fx(ts, ccy)
        # `cash` is cash and equivalents including restricted short collateral; `free_cash` is
        # unrestricted operating + parked cash available for trading/FX/margin.
        cash_base = operating_base + parked_base + restricted_base
        free_cash_base = operating_base + parked_base
        long_securities = Decimal("0")
        short_securities = Decimal("0")
        futures_notional_base = Decimal("0")
        for pos in self._positions.values():
            if pos.instrument.is_future:
                if pos.last_price_local is not None:
                    fx = self._fx(ts, pos.instrument.currency)
                    futures_notional_base += (
                        abs(pos.quantity) * pos.instrument.point_value * pos.last_price_local * fx
                    )
            elif pos.quantity > 0:
                long_securities += pos.carrying_base
            elif pos.quantity < 0:
                short_securities += pos.liability_base
        margin_loan = -self._ledger.base_balance(MARGIN_LOAN)
        borrow_payable = -self._ledger.base_balance(SHORT_BORROW_PAYABLE)
        return {
            "nav": float(nav),
            "cash": float(cash_base),
            "operating_cash": float(operating_base),
            "parked_cash": float(parked_base),
            "restricted_cash": float(restricted_base),
            "free_cash": float(free_cash_base),
            "securities": float(long_securities),
            "short_securities": float(short_securities),
            "futures_notional": float(futures_notional_base),
            "futures_margin_deposit": float(futures_margin_base),
            "margin_loan": float(margin_loan),
            "short_borrow_payable": float(borrow_payable),
            "gross_exposure": float(long_securities + short_securities + futures_notional_base),
        }

    def _cash_row(self, ts: pd.Timestamp) -> dict[str, float]:
        cash_local = self._ledger.account_local_balances(CASH)
        parked_local = self._ledger.account_local_balances(PARKED_CASH)
        currencies = (
            set(cash_local) | set(parked_local)
            | set(self._collateral_currency.values()) | set(self._margin_currency.values())
        )
        rows: dict[str, float] = {}
        for ccy in sorted(currencies):
            operating = cash_local.get(ccy, Decimal("0"))
            parked = parked_local.get(ccy, Decimal("0"))
            restricted = self._restricted_local(ccy)
            margin_cash = self._margin_local_for_currency(ccy)
            total = operating + parked + restricted
            rows[ccy] = float(total)
            rows[f"{ccy}__operating"] = float(operating)
            rows[f"{ccy}__parked"] = float(parked)
            rows[f"{ccy}__restricted"] = float(restricted)
            rows[f"{ccy}__futures_margin"] = float(margin_cash)
            rows[f"{ccy}__free"] = float(operating + parked)
            rows[f"{ccy}__total"] = float(total)
        return rows

    def _holdings_history_rows(self, ts: pd.Timestamp, nav: Decimal) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        nav_f = float(nav) if nav else 0.0
        for sym, pos in sorted(self._positions.items()):
            if pos.quantity == 0:
                continue
            fx = self._fx(ts, pos.instrument.currency)
            price = pos.last_price_local if pos.last_price_local is not None else Decimal("0")
            if pos.is_future:
                mv_base = abs(pos.quantity) * pos.instrument.point_value * price * fx
                mv_local = abs(pos.quantity) * pos.instrument.point_value * price
                side = "long" if pos.quantity > 0 else "short"
            else:
                mv_base = abs(pos.quantity) * price * fx
                mv_local = abs(pos.quantity) * price
                side = "long" if pos.quantity > 0 else "short"
            rows.append({
                "date": ts.date().isoformat(),
                "symbol": sym,
                "asset_class": pos.instrument.asset_class.value,
                "side": side,
                "quantity": float(pos.quantity),
                "currency": pos.instrument.currency,
                "price_local": float(price),
                "fx_rate": float(fx),
                "market_value_local": float(mv_local),
                "market_value_base": float(mv_base),
                "weight": float(mv_base / d(nav_f)) if nav_f else 0.0,
                "carrying_base": float(pos.carrying_base if pos.quantity > 0 else -pos.liability_base),
            })
        return rows

    def _cash_history_rows(self, ts: pd.Timestamp) -> list[dict[str, Any]]:
        cash_local = self._ledger.account_local_balances(CASH)
        parked_local = self._ledger.account_local_balances(PARKED_CASH)
        currencies = (
            set(cash_local) | set(parked_local)
            | set(self._collateral_currency.values()) | set(self._margin_currency.values())
        )
        rows: list[dict[str, Any]] = []
        for ccy in sorted(currencies):
            operating = cash_local.get(ccy, Decimal("0"))
            parked = parked_local.get(ccy, Decimal("0"))
            restricted = self._restricted_local(ccy)
            margin_cash = self._margin_local_for_currency(ccy)
            fx = self._fx(ts, ccy)
            total = operating + parked + restricted
            rows.append({
                "date": ts.date().isoformat(),
                "currency": ccy,
                "operating_cash": float(operating),
                "parked_cash": float(parked),
                "restricted_cash": float(restricted),
                "futures_margin_cash": float(margin_cash),
                "free_cash": float(operating + parked),
                "fx_rate": float(fx),
                "total_base": float(total * fx),
            })
        return rows
