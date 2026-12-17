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
    MARGIN_DEPOSIT,
    MARGIN_DEPOSIT_VALUATION,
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
        return {
            "initial_capital": float(self.nav.iloc[0]) if len(self.nav) else 0.0,
            "final_nav": float(self.nav.iloc[-1]) if len(self.nav) else 0.0,
            "total_return": total_return,
            **metrics,
            "fills": len(self.fills),
            "rejected": len(self.rejected),
            "residuals": len(self.residual_orders),
            "cost_totals": self.cost_totals,
            "diagnostics": self.diagnostics,
        }


class _DayBars:
    """Cheap per-day bar lookup used by the execution engine (avoids pandas scans per order)."""

    def __init__(self, bars_by_day: Mapping[str, Mapping[pd.Timestamp, pd.Series]], ts: pd.Timestamp):
        self._bars = bars_by_day
        self._ts = ts

    def get(self, symbol: str):
        return self._bars.get(symbol, {}).get(self._ts)


class _AdvLookup:
    """Per-day trailing ADV lookup backed by precomputed rolling series."""

    def __init__(
        self,
        metric_frames: Mapping[str, tuple[pd.Series, pd.Series]],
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
        if key in self._cache:
            return self._cache[key]
        shares_s, dollars_s = self._metrics[symbol]
        sh = shares_s.asof(self._ts) if len(shares_s) else 0.0
        dl = dollars_s.asof(self._ts) if len(dollars_s) else 0.0
        sh = 0.0 if pd.isna(sh) else float(sh)
        dl = 0.0 if pd.isna(dl) else float(dl)
        snap = AdvSnapshot(max(d(sh), Decimal("0")), max(d(dl), Decimal("0")), 0)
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
        self._margin_local: dict[str, Decimal] = {}
        self._restricted_cash_local: dict[str, Decimal] = {}
        self._fills: list[Fill] = []
        self._rejected: list[RejectedOrder] = []
        self._residuals: list[OrderRequest] = []
        self._missing_sessions: dict[str, int] = {}
        self._events: list[dict[str, Any]] = []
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
                        self._residuals,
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
        self._bars_prepared: dict[str, pd.DataFrame] = {}
        self._bars_by_day: dict[str, dict[pd.Timestamp, pd.Series]] = {}
        self._adv_metrics: dict[str, tuple[pd.Series, pd.Series]] = {}
        for sym, raw in bars_by_symbol.items():
            if raw is None or len(raw) == 0:
                self._bars_prepared[sym] = pd.DataFrame()
                self._bars_by_day[sym] = {}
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
                b["split_factor"] = 1.0
            b["volume"] = pd.to_numeric(b["volume"], errors="coerce").fillna(0.0)
            b["close"] = pd.to_numeric(b["close"], errors="coerce")
            b["dividend"] = pd.to_numeric(b["dividend"], errors="coerce").fillna(0.0)
            b["split_factor"] = pd.to_numeric(b["split_factor"], errors="coerce").fillna(1.0)
            self._bars_prepared[sym] = b
            self._bars_by_day[sym] = {ts: row for ts, row in b.iterrows()}
            vol = b["volume"].astype(float)
            dollars = (vol * b["close"].astype(float)).astype(float)
            self._adv_metrics[sym] = (
                vol.rolling(window, min_periods=1).mean(),
                dollars.rolling(window, min_periods=1).mean(),
            )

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
            # If the run starts before the first fx observation, use the earliest known rate
            # rather than silently dropping the currency.
            aligned = aligned.bfill().ffill()
            self._fx_daily[ccy] = aligned.astype(float)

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
            aligned = s.reindex(pd.DatetimeIndex(days).union(s.index)).ffill().reindex(days).bfill().fillna(default)
            self._policy_daily[ccy] = aligned.astype(float)

    def _map_execute_targets(
        self, weights_by_signal: Mapping[Any, Mapping[str, float]], days: list[pd.Timestamp]
    ) -> dict[pd.Timestamp, dict[str, float]]:
        targets: dict[pd.Timestamp, dict[str, float]] = {}
        for raw_key, weights in weights_by_signal.items():
            key = pd.Timestamp(raw_key).normalize()
            # If the signal date isn't a trading day, act on the next trading day.
            signal_day = next((d for d in days if d >= key), None)
            if signal_day is None:
                continue
            idx = days.index(signal_day)
            if idx + 1 >= len(days):
                continue
            targets[days[idx + 1]] = {str(s): float(w) for s, w in weights.items() if w is not None}
        return targets

    # ----------------------------------------------------------------------------------
    # small lookups
    # ----------------------------------------------------------------------------------
    def _currencies(self) -> set[str]:
        currencies = {self._base} | set(self._fx_daily)
        for inst in self._master.as_dict().values():
            currencies.add(inst.currency)
        return currencies

    def _fx(self, ts: pd.Timestamp, currency: str) -> Decimal:
        if currency == self._base:
            return _ONE
        series = self._fx_daily.get(currency)
        if series is None:
            raise ValueError(f"no FX series for currency {currency}")
        return d(float(series.loc[ts]))

    def _policy(self, ts: pd.Timestamp, currency: str) -> Decimal:
        series = self._policy_daily.get(currency)
        if series is None:
            return d(self.config.default_policy_rate)
        return d(float(series.loc[ts]))

    def _bar(self, symbol: str, ts: pd.Timestamp) -> pd.Series | None:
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

    def _borrow_base(self, ts: pd.Timestamp, amount: Decimal) -> None:
        if amount <= 0:
            return
        self._post(
            ts,
            "Margin borrow",
            [
                Posting.base(CASH, amount, self._base),
                Posting.base(MARGIN_LOAN, -amount, self._base),
            ],
            metadata={"event": "margin_borrow"},
        )
        self._events.append({"date": ts.date().isoformat(), "event": "margin_borrow",
                             "amount": float(amount)})

    def _restricted(self, currency: str) -> Decimal:
        return self._restricted_cash_local.get(currency, Decimal("0"))

    def _free_cash(self, currency: str) -> Decimal:
        return self._ledger.local_balance(CASH, currency) - self._restricted(currency)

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

    def _ensure_base_liquidity(self, ts: pd.Timestamp, amount_base: Decimal) -> None:
        if amount_base <= 0:
            return
        free = self._free_cash(self._base)
        if free >= amount_base:
            return
        need = amount_base - free
        need -= self._disinvest_parked(ts, self._base, need)
        if need > 0:
            if not self.config.allow_margin:
                raise InsufficientCashError(
                    f"insufficient {self._base} cash: need {amount_base}, free {free}"
                )
            self._borrow_base(ts, need)

    def _add_cash(self, ts: pd.Timestamp, currency: str, amount_local: Decimal) -> None:
        """Raise local cash externally (conversion from base or base-currency borrowing)."""
        if amount_local <= 0:
            return
        if currency == self._base:
            if not self.config.allow_margin:
                raise InsufficientCashError(
                    f"insufficient {currency} cash: need {amount_local}"
                )
            self._borrow_base(ts, amount_local)
            return
        fx = self._fx(ts, currency)
        base_paid = amount_local * fx * (_ONE + d(self.config.fx_spread_bps) / d("10000"))
        self._ensure_base_liquidity(ts, base_paid)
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

    def _ensure_cash(self, ts: pd.Timestamp, currency: str, amount_local: Decimal) -> None:
        """Ensure *free* (unrestricted) `currency` cash covers `amount_local`."""
        if amount_local <= 0:
            return
        shortfall = amount_local - self._free_cash(currency)
        if shortfall <= 0:
            return
        shortfall -= self._disinvest_parked(ts, currency, shortfall)
        if shortfall > 0:
            self._add_cash(ts, currency, shortfall)

    def _required_short_collateral_local(self, pos: PositionState) -> Decimal:
        if pos.is_future or pos.quantity >= 0 or pos.last_price_local is None:
            return Decimal("0")
        return abs(pos.quantity) * pos.last_price_local * d(self.config.short_collateral_ratio)

    def _sync_short_collateral(self, ts: pd.Timestamp) -> None:
        """Keep restricted cash equal to `short_collateral_ratio` x short market value per
        currency.  Collateral is carved out of CASH (never counted as free cash twice); any
        shortfall is funded by parked cash disinvestment, FX conversion or margin borrowing."""
        required: dict[str, Decimal] = {}
        for pos in self._positions.values():
            req = self._required_short_collateral_local(pos)
            if req > 0:
                ccy = pos.instrument.currency
                required[ccy] = required.get(ccy, Decimal("0")) + req
        for ccy in set(self._restricted_cash_local) | set(required):
            target = required.get(ccy, Decimal("0"))
            if target <= 0:
                self._restricted_cash_local.pop(ccy, None)
                continue
            balance = self._ledger.local_balance(CASH, ccy)
            if balance < target:
                deficit = target - balance
                deficit -= self._disinvest_parked(ts, ccy, deficit)
                if deficit > 0:
                    self._add_cash(ts, ccy, deficit)
            self._restricted_cash_local[ccy] = target

    def _release_short_collateral(self, currency: str, amount_local: Decimal) -> None:
        if amount_local <= 0:
            return
        current = self._restricted_cash_local.get(currency, Decimal("0"))
        remaining = current - amount_local
        if remaining <= _TOL:
            self._restricted_cash_local.pop(currency, None)
        else:
            self._restricted_cash_local[currency] = remaining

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
        self._ensure_cash(ts, inst.currency, total)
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
        released = self._required_short_collateral_local(pos) * (qty / abs_qty)
        self._release_short_collateral(inst.currency, released)
        total = notional + commission
        self._ensure_cash(ts, inst.currency, total)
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
        self._ensure_cash(ts, inst.currency, commission)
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
        raw-vs-CAPITAL ratio jumps on the ex-date row, which is where `split_factor` is set."""
        for sym, pos in list(self._positions.items()):
            if pos.is_future:
                continue
            bar = self._bar(sym, ts)
            if bar is None:
                continue
            split = float(bar.get("split_factor", 1.0) or 1.0)
            if abs(split - 1.0) > 1e-6 and split > 0:
                old_qty = pos.quantity
                pos.quantity = pos.quantity * d(split)
                self._events.append(
                    {"date": ts.date().isoformat(), "event": "split", "symbol": sym,
                     "factor": split, "old_quantity": float(old_qty),
                     "new_quantity": float(pos.quantity)}
                )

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
                self._ensure_cash(ts, pos.instrument.currency, div_local)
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
                    self._ensure_cash(ts, inst.currency, -pnl_local)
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
        required_local: dict[str, Decimal] = {}
        for sym, pos in self._positions.items():
            if not pos.is_future:
                continue
            req = pos.instrument.initial_margin_for(pos.quantity)
            if req > 0:
                ccy = pos.instrument.currency
                required_local[ccy] = required_local.get(ccy, Decimal("0")) + req
        currencies = set(self._margin_local) | set(required_local)
        for ccy in currencies:
            current = self._margin_local.get(ccy, Decimal("0"))
            target = required_local.get(ccy, Decimal("0"))
            diff = target - current
            if abs(diff) <= _TOL:
                continue
            fx = self._fx(ts, ccy)
            if diff > 0:
                self._ensure_cash(ts, ccy, diff)
                self._post(
                    ts,
                    f"Post futures margin deposit {ccy}",
                    [
                        Posting.local(MARGIN_DEPOSIT, diff, ccy, fx),
                        Posting.local(CASH, -diff, ccy, fx),
                    ],
                    metadata={"event": "futures_margin_posting", "currency": ccy},
                )
            else:
                release = -diff
                self._post(
                    ts,
                    f"Release futures margin deposit {ccy}",
                    [
                        Posting.local(CASH, release, ccy, fx),
                        Posting.local(MARGIN_DEPOSIT, -release, ccy, fx),
                    ],
                    metadata={"event": "futures_margin_release", "currency": ccy},
                )
            if target == 0:
                self._margin_local.pop(ccy, None)
            else:
                self._margin_local[ccy] = target

    def _accrue_interest(self, ts: pd.Timestamp, fx_map: Mapping[str, Decimal]) -> None:
        cfg = self.config
        day_count = d(cfg.interest_day_count)
        # 1. Auto-repay margin loan from base operating/parked cash, respecting restrictions.
        if cfg.auto_repay_margin:
            loan = -self._ledger.base_balance(MARGIN_LOAN)
            if loan > 0:
                base_parked = self._ledger.local_balance(PARKED_CASH, self._base)
                if base_parked > 0:
                    self._disinvest_parked(ts, self._base, min(loan, base_parked))
                free_base = self._free_cash(self._base)
                if free_base > 0:
                    repay = min(loan, free_base)
                    self._post(
                        ts,
                        "Automatic margin repayment from base cash",
                        [
                            Posting.base(MARGIN_LOAN, repay, self._base),
                            Posting.base(CASH, -repay, self._base),
                        ],
                        metadata={"event": "margin_repayment"},
                    )
        # 2. Sweep free operating cash into parked cash (never touching restricted collateral).
        if cfg.cash_sweep_enabled:
            for ccy in list(self._ledger.account_local_balances(CASH)):
                free = self._free_cash(ccy)
                if free <= 0:
                    continue
                rate = self._policy(ts, ccy) - d(cfg.cash_parking_spread)
                if rate <= 0:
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
        self._ensure_cash(ts, self._base, fee)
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
        # 2. FX translation of all foreign-currency cash and parked cash.
        cash_local = self._ledger.account_local_balances(CASH)
        parked_local = self._ledger.account_local_balances(PARKED_CASH)
        target_cash_base = sum(
            (bal * self._fx(ts, ccy) for ccy, bal in cash_local.items()), Decimal("0")
        ) + sum(
            (bal * self._fx(ts, ccy) for ccy, bal in parked_local.items()), Decimal("0")
        )
        current_cash_base = (
            self._ledger.base_balance(CASH)
            + self._ledger.base_balance(PARKED_CASH)
            + self._ledger.base_balance(FX_VALUATION)
        )
        diff = target_cash_base - current_cash_base
        if abs(diff) > _TOL:
            self._post(
                ts,
                "FX revaluation of cash",
                [
                    Posting.base(FX_VALUATION, diff, base),
                    Posting.base(FX_GAIN, -diff, base),
                ],
                metadata={"event": "fx_revaluation", "kind": "cash"},
            )
        # 3. FX translation of futures margin deposits.
        target_dep_base = sum(
            (amt * self._fx(ts, ccy) for ccy, amt in self._margin_local.items()), Decimal("0")
        )
        current_dep_base = self._ledger.base_balance(MARGIN_DEPOSIT) + self._ledger.base_balance(
            MARGIN_DEPOSIT_VALUATION
        )
        dep_diff = target_dep_base - current_dep_base
        if abs(dep_diff) > _TOL:
            self._post(
                ts,
                "FX revaluation of margin deposit",
                [
                    Posting.base(MARGIN_DEPOSIT_VALUATION, dep_diff, base),
                    Posting.base(FX_GAIN, -dep_diff, base),
                ],
                metadata={"event": "fx_revaluation", "kind": "margin_deposit"},
            )

    # ----------------------------------------------------------------------------------
    # reporting rows
    # ----------------------------------------------------------------------------------
    def _exposure_row(self, ts: pd.Timestamp, nav: Decimal) -> dict[str, Any]:
        cash_base = (
            self._ledger.base_balance(CASH)
            + self._ledger.base_balance(PARKED_CASH)
            + self._ledger.base_balance(FX_VALUATION)
        )
        parked_base = sum(
            (bal * self._fx(ts, ccy) for ccy, bal in self._ledger.account_local_balances(PARKED_CASH).items()),
            Decimal("0"),
        )
        restricted_base = sum(
            (amt * self._fx(ts, ccy) for ccy, amt in self._restricted_cash_local.items()),
            Decimal("0"),
        )
        operating_base = cash_base - parked_base
        # Parked cash is liquid (disinvested before borrowing/converting); free cash includes it.
        free_cash_base = operating_base - restricted_base + parked_base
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
        margin_deposit_base = self._ledger.base_balance(
            MARGIN_DEPOSIT
        ) + self._ledger.base_balance(MARGIN_DEPOSIT_VALUATION)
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
            "futures_margin_deposit": float(margin_deposit_base),
            "margin_loan": float(margin_loan),
            "short_borrow_payable": float(borrow_payable),
            "gross_exposure": float(long_securities + short_securities + futures_notional_base),
        }

    def _cash_row(self, ts: pd.Timestamp) -> dict[str, float]:
        cash_local = self._ledger.account_local_balances(CASH)
        parked_local = self._ledger.account_local_balances(PARKED_CASH)
        rows: dict[str, float] = {}
        for ccy in sorted(set(cash_local) | set(parked_local) | set(self._restricted_cash_local)):
            operating = cash_local.get(ccy, Decimal("0"))
            parked = parked_local.get(ccy, Decimal("0"))
            restricted = self._restricted_cash_local.get(ccy, Decimal("0"))
            rows[ccy] = float(operating + parked)
            rows[f"{ccy}__operating"] = float(operating)
            rows[f"{ccy}__parked"] = float(parked)
            rows[f"{ccy}__restricted"] = float(restricted)
            rows[f"{ccy}__free"] = float(operating - restricted + parked)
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
        rows: list[dict[str, Any]] = []
        for ccy in sorted(set(cash_local) | set(parked_local) | set(self._restricted_cash_local)):
            operating = cash_local.get(ccy, Decimal("0"))
            parked = parked_local.get(ccy, Decimal("0"))
            restricted = self._restricted_cash_local.get(ccy, Decimal("0"))
            fx = self._fx(ts, ccy)
            rows.append({
                "date": ts.date().isoformat(),
                "currency": ccy,
                "operating_cash": float(operating),
                "parked_cash": float(parked),
                "restricted_cash": float(restricted),
                "free_cash": float(operating - restricted + parked),
                "fx_rate": float(fx),
                "total_base": float((operating + parked) * fx),
            })
        return rows
