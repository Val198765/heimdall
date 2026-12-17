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
    DIVIDEND_INCOME,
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


@dataclass
class PositionState:
    symbol: str
    instrument: Instrument
    quantity: Decimal = Decimal("0")
    carrying_base: Decimal = Decimal("0")  # equities: ledger carrying value in base currency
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

    def summary(self) -> dict[str, Any]:
        return {
            "initial_capital": float(self.nav.iloc[0]) if len(self.nav) else 0.0,
            "final_nav": float(self.nav.iloc[-1]) if len(self.nav) else 0.0,
            "total_return": float(self.nav.iloc[-1] / self.nav.iloc[0] - 1)
            if len(self.nav) and self.nav.iloc[0]
            else 0.0,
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
        self._fills: list[Fill] = []
        self._rejected: list[RejectedOrder] = []
        self._residuals: list[OrderRequest] = []
        self._missing_sessions: dict[str, int] = {}
        self._events: list[dict[str, Any]] = []
        self._index_membership = index_membership
        self._fx_rates_raw = fx_rates or {}
        self._policy_rates_raw = policy_rates or {}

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
            with monitor.stage("cash_interest"):
                self._accrue_interest(ts, fx_map)
                self._charge_mer(ts, fx_map)
            with monitor.stage("mark_to_market"):
                self._mark_to_market(ts)

            nav = self._ledger.net_assets()
            nav_rows.append(float(nav))
            exposure_rows.append(self._exposure_row(ts, nav))
            cash_rows.append(self._cash_row(ts))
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

    def _ensure_cash(self, ts: pd.Timestamp, currency: str, amount_local: Decimal) -> None:
        """Make sure `currency` cash covers `amount_local`, borrowing/converting as configured."""
        if amount_local <= 0:
            return
        available = self._ledger.local_balance(CASH, currency)
        shortfall = amount_local - available
        if shortfall <= 0:
            return
        if currency == self._base:
            if not self.config.allow_margin:
                raise InsufficientCashError(
                    f"insufficient {currency} cash: need {amount_local}, have {available}"
                )
            self._borrow_base(ts, shortfall)
            return
        fx = self._fx(ts, currency)
        base_paid = shortfall * fx * (_ONE + d(self.config.fx_spread_bps) / d("10000"))
        base_available = self._ledger.local_balance(CASH, self._base)
        if base_available < base_paid:
            need = base_paid - base_available
            if not self.config.allow_margin:
                raise InsufficientCashError(
                    f"insufficient {self._base} cash for FX conversion: need {base_paid}, "
                    f"have {base_available}"
                )
            self._borrow_base(ts, need)
        base_to = shortfall * fx
        loss = base_paid - base_to
        postings = [
            Posting.local(CASH, shortfall, currency, fx),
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
                             "from": self._base, "to": currency, "local_amount": float(shortfall)})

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

    def _apply_equity_fill(
        self, ts: pd.Timestamp, fill: Fill, inst: Instrument, fx: Decimal
    ) -> list[tuple[str, Decimal, Decimal]]:
        account = f"{SECURITIES}:{fill.symbol}"
        commission = fill.commission_local
        notional = fill.notional_local
        if fill.side == "BUY":
            total_local = notional + commission
            self._ensure_cash(ts, inst.currency, total_local)
            self._post(
                ts,
                f"Buy {fill.quantity} {fill.symbol} @ {fill.fill_price}",
                [
                    Posting.base(account, notional * fx, self._base),
                    Posting.local(COMMISSION_EXPENSE, commission, inst.currency, fx),
                    Posting.local(CASH, -(total_local), inst.currency, fx),
                ],
                reference=f"fill:{fill.symbol}:{ts.date().isoformat()}:BUY",
                metadata={"symbol": fill.symbol, "side": "BUY"},
            )
            pos = self._positions.get(fill.symbol)
            if pos is None:
                pos = PositionState(fill.symbol, inst)
                self._positions[fill.symbol] = pos
            pos.quantity += fill.quantity
            pos.carrying_base += notional * fx
            pos.last_price_local = fill.fill_price
            return []
        # SELL (long-only)
        pos = self._positions.get(fill.symbol)
        if pos is None or pos.quantity < fill.quantity - _TOL:
            raise RuntimeError(
                f"cannot sell {fill.quantity} {fill.symbol}: position is "
                f"{pos.quantity if pos else 0}"
            )
        carrying_removed = pos.carrying_base * (fill.quantity / pos.quantity)
        proceeds_local = notional - commission
        gross_base = notional * fx
        commission_base = commission * fx
        proceeds_base = proceeds_local * fx
        realized_plug = carrying_removed - gross_base
        self._post(
            ts,
            f"Sell {fill.quantity} {fill.symbol} @ {fill.fill_price}",
            [
                Posting.local(CASH, proceeds_local, inst.currency, fx),
                Posting.local(COMMISSION_EXPENSE, commission, inst.currency, fx),
                Posting.base(account, -carrying_removed, self._base),
                Posting.base(REALIZED_GAIN, realized_plug, self._base),
            ],
            reference=f"fill:{fill.symbol}:{ts.date().isoformat()}:SELL",
            metadata={"symbol": fill.symbol, "side": "SELL"},
        )
        # sanity: proceeds_base + commission_base - carrying_removed + realized_plug == 0
        assert abs(proceeds_base + commission_base - carrying_removed + realized_plug) <= _TOL
        pos.quantity -= fill.quantity
        pos.carrying_base -= carrying_removed
        if abs(pos.quantity) <= _TOL:
            self._positions.pop(fill.symbol, None)
        return []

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
            last_price = pos.last_price_local
            haircut = d(cfg.delisting_haircut_bps) / d("10000")
            fill_price = last_price * (_ONE - haircut)
            # Round the liquidation price down to a sensible cent/tick.
            tick = inst.tick_size if inst.tick_size > 0 else d("0.01")
            from decimal import ROUND_FLOOR

            fill_price = (fill_price / tick).to_integral_value(rounding=ROUND_FLOOR) * tick
            if fill_price <= 0:
                fill_price = last_price
            notional = pos.quantity * fill_price
            fill = Fill(
                symbol=sym,
                side="SELL",
                quantity=pos.quantity,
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
                    "quantity": float(pos.quantity),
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
            if div > 0 and pos.quantity > 0:
                fx = self._fx(ts, pos.instrument.currency)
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
        cash_local = self._ledger.account_local_balances(CASH)
        for ccy, balance in cash_local.items():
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
                    Posting.local(CASH, interest, ccy, fx),
                    Posting.local(INTEREST_INCOME, -interest, ccy, fx),
                ],
                metadata={"event": "cash_parking_interest", "currency": ccy},
            )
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
        if cfg.auto_repay_margin:
            loan = -self._ledger.base_balance(MARGIN_LOAN)
            base_cash = self._ledger.local_balance(CASH, self._base)
            if loan > 0 and base_cash > 0:
                repay = min(loan, base_cash)
                self._post(
                    ts,
                    "Automatic margin repayment from base cash",
                    [
                        Posting.base(MARGIN_LOAN, repay, self._base),
                        Posting.base(CASH, -repay, self._base),
                    ],
                    metadata={"event": "margin_repayment"},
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
        # 1. Equities: revalue security asset accounts to qty * local close * fx.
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
        # 2. FX translation of all foreign-currency cash.
        cash_local = self._ledger.account_local_balances(CASH)
        target_cash_base = sum(
            (bal * self._fx(ts, ccy) for ccy, bal in cash_local.items()), Decimal("0")
        )
        current_cash_base = self._ledger.base_balance(CASH) + self._ledger.base_balance(FX_VALUATION)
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
        cash_base = self._ledger.base_balance(CASH) + self._ledger.base_balance(FX_VALUATION)
        securities_base = Decimal("0")
        futures_notional_base = Decimal("0")
        for sym, pos in self._positions.items():
            if pos.instrument.is_future:
                if pos.last_price_local is not None:
                    fx = self._fx(ts, pos.instrument.currency)
                    futures_notional_base += abs(pos.quantity) * pos.instrument.point_value * pos.last_price_local * fx
            else:
                securities_base += pos.carrying_base
        margin_deposit_base = self._ledger.base_balance(
            MARGIN_DEPOSIT
        ) + self._ledger.base_balance(MARGIN_DEPOSIT_VALUATION)
        margin_loan = -self._ledger.base_balance(MARGIN_LOAN)
        return {
            "nav": float(nav),
            "cash": float(cash_base),
            "securities": float(securities_base),
            "futures_notional": float(futures_notional_base),
            "futures_margin_deposit": float(margin_deposit_base),
            "margin_loan": float(margin_loan),
            "gross_exposure": float(securities_base + futures_notional_base),
        }

    def _cash_row(self, ts: pd.Timestamp) -> dict[str, float]:
        cash_local = self._ledger.account_local_balances(CASH)
        return {ccy: float(bal) for ccy, bal in cash_local.items()}
