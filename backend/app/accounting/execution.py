"""Order planning and end-of-day auction execution simulation.

Design goals:
- No lookahead: orders generated from a signal on day N execute on day N+1 at that day's close,
  with liquidity measured from bars up to and including the execution day.
- Investability filters (point-in-time index membership, minimum price, minimum trailing ADV
  dollars) apply to opening/increasing orders; exits are allowed for tradable names so the book
  is not trapped in a name that lost eligibility, but still respect the volume cap.
- Volume participation cap: never fill more than `max_participation_rate` x trailing ADV on a
  single day.  Excess clips into a residual order when `carry_residual` is enabled.
- Auction fill: close +/- adverse spread, slippage and linear impact in bps.  Buys pay up,
  sells receive less.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Any, Collection, Mapping

import pandas as pd

from app.accounting.instruments import AssetClass, Instrument, InstrumentMaster
from app.accounting.ledger import d


@dataclass
class ExecutionConfig:
    max_participation_rate: float = 0.03
    adv_window: int = 30
    auction_spread_bps: float = 2.0
    slippage_bps: float = 3.0
    impact_bps: float = 5.0
    commission_per_share: float = 0.005
    min_commission: float = 1.0
    commission_bps: float = 0.0
    futures_commission_per_contract: float = 2.5
    min_price: float = 1.0
    min_adv_dollars: float = 1_000_000.0
    carry_residual: bool = True
    max_residual_calendar_days: int = 5

    def __post_init__(self) -> None:
        if not (0 < self.max_participation_rate <= 1):
            raise ValueError("max_participation_rate must be in (0, 1]")
        if self.adv_window <= 0:
            raise ValueError("adv_window must be positive")
        if min(
            self.auction_spread_bps,
            self.slippage_bps,
            self.impact_bps,
            self.commission_per_share,
            self.min_commission,
            self.commission_bps,
            self.futures_commission_per_contract,
        ) < 0:
            raise ValueError("cost parameters cannot be negative")


@dataclass(frozen=True)
class AdvSnapshot:
    shares: Decimal
    dollars: Decimal
    observations: int


@dataclass
class OrderRequest:
    symbol: str
    side: str  # BUY | SELL
    quantity: Decimal
    current_quantity: Decimal = Decimal("0")
    target_quantity: Decimal = Decimal("0")
    target_weight: float = 0.0
    created_on: date | None = None
    expires_on: date | None = None
    reason: str = "rebalance"
    order_id: str | None = None


@dataclass
class RejectedOrder:
    symbol: str
    side: str
    requested_quantity: Decimal
    reason: str
    date: date | None = None
    target_weight: float = 0.0


@dataclass
class Fill:
    symbol: str
    side: str
    quantity: Decimal
    date: date
    close_price: Decimal
    fill_price: Decimal
    notional_local: Decimal
    commission_local: Decimal
    currency: str
    participation: Decimal
    total_bps: Decimal
    asset_class: str = "equity"
    order_reason: str = ""
    multiplier: Decimal = Decimal("1")
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def spread_slippage_cost_local(self) -> Decimal:
        """Adverse difference between auction fill and the official close."""
        return abs(self.fill_price - self.close_price) * self.quantity * self.multiplier


@dataclass
class ExecutionOutcome:
    fills: list[Fill] = field(default_factory=list)
    rejected: list[RejectedOrder] = field(default_factory=list)
    residual_orders: list[OrderRequest] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)


def _to_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return pd.Timestamp(value).date()


def _bar_row(bars: pd.DataFrame | None, day: date) -> pd.Series | None:
    if bars is None or bars.empty:
        return None
    target = pd.Timestamp(day)
    idx = pd.to_datetime(bars.index).normalize()
    mask = idx == target
    if not mask.any():
        return None
    return bars.iloc[int(mask.argmax())]


def compute_adv(
    bars: pd.DataFrame | None,
    as_of: date,
    window: int = 30,
) -> AdvSnapshot:
    """Point-in-time trailing ADV using only rows with index <= as_of."""
    if bars is None or bars.empty or "volume" not in bars.columns:
        return AdvSnapshot(Decimal("0"), Decimal("0"), 0)
    idx = pd.to_datetime(bars.index).normalize()
    sliced = bars.loc[idx <= pd.Timestamp(as_of)]
    if "close" not in sliced.columns:
        return AdvSnapshot(Decimal("0"), Decimal("0"), 0)
    sliced = sliced.dropna(subset=["volume", "close"]).tail(window)
    if sliced.empty:
        return AdvSnapshot(Decimal("0"), Decimal("0"), 0)
    shares = sliced["volume"].astype(float).mean()
    dollars = (sliced["volume"].astype(float) * sliced["close"].astype(float)).mean()
    return AdvSnapshot(
        shares=max(d(shares), Decimal("0")),
        dollars=max(d(dollars), Decimal("0")),
        observations=len(sliced),
    )


def _membership_lookup(index_membership: Any, symbol: str, day: date) -> bool:
    if index_membership is None:
        return True
    if callable(index_membership):
        return bool(index_membership(symbol, day))
    if isinstance(index_membership, Mapping):
        for key in (day, pd.Timestamp(day), day.isoformat()):
            if key in index_membership:
                members = index_membership[key]
                return symbol in members
        return False
    if isinstance(index_membership, Collection):
        return symbol in index_membership
    return bool(index_membership)


def _get_instrument(instruments: InstrumentMaster | Mapping[str, Instrument], symbol: str) -> Instrument:
    if isinstance(instruments, InstrumentMaster):
        return instruments.get(symbol)
    return instruments[symbol]


def check_eligibility(
    symbol: str,
    side: str,
    day: date,
    bar: pd.Series | None,
    adv: AdvSnapshot,
    config: ExecutionConfig,
    index_membership: Any = None,
    held: bool = False,
    is_exit: bool = False,
) -> str | None:
    """Returns a rejection reason, or None if the order may proceed to sizing/capping."""
    if bar is None:
        return "no_bar_on_date"
    try:
        close = float(bar["close"])
        volume = float(bar["volume"])
    except (KeyError, TypeError, ValueError):
        return "incomplete_bar"
    if not (close > 0) or pd.isna(close):
        return "no_valid_price"
    if not (volume > 0) or pd.isna(volume):
        return "no_volume"
    # Exits/reductions are allowed for any tradable name.
    if is_exit:
        return None
    if not _membership_lookup(index_membership, symbol, day):
        return "not_index_member"
    if close < config.min_price:
        return "below_min_price"
    if adv.dollars < d(config.min_adv_dollars):
        return "below_min_adv_dollars"
    if adv.shares <= 0:
        return "no_adv"
    return None


def plan_target_orders(
    target_weights: Mapping[str, float],
    current_positions: Mapping[str, Decimal | float],
    nav_base: Decimal | float,
    prices_local: Mapping[str, Decimal | float],
    fx_rates: Mapping[str, Decimal | float],
    instruments: InstrumentMaster | Mapping[str, Instrument],
    day: date | None = None,
) -> tuple[list[OrderRequest], list[RejectedOrder]]:
    """Turn target portfolio weights into whole-share / integer-contract orders."""
    nav = d(nav_base)
    orders: list[OrderRequest] = []
    rejected: list[RejectedOrder] = []
    symbols = sorted(set(target_weights) | set(current_positions))
    for symbol in symbols:
        weight = float(target_weights.get(symbol, 0.0) or 0.0)
        weight_dec = d(weight)
        current = d(current_positions.get(symbol, 0))
        try:
            inst = _get_instrument(instruments, symbol)
        except KeyError:
            rejected.append(
                RejectedOrder(symbol, "HOLD", Decimal("0"), "unknown_instrument", day, weight)
            )
            continue
        if symbol not in prices_local:
            if abs(weight) < 1e-12 and current == 0:
                continue
            side = "BUY" if weight_dec * nav >= 0 else "SELL"
            rejected.append(
                RejectedOrder(symbol, side, Decimal("0"), "no_price", day, weight)
            )
            continue
        price = d(prices_local[symbol])
        if price <= 0:
            rejected.append(
                RejectedOrder(symbol, "HOLD", Decimal("0"), "no_valid_price", day, weight)
            )
            continue
        if inst.is_continuous and abs(weight) > 1e-12:
            rejected.append(
                RejectedOrder(
                    symbol, "HOLD", Decimal("0"), "continuous_futures_not_tradable", day, weight
                )
            )
            continue
        fx = max(d(fx_rates.get(inst.currency, Decimal("1"))), Decimal("0.00000001"))
        nav_local = nav / fx
        if inst.asset_class == AssetClass.EQUITY:
            if weight < -1e-12:
                rejected.append(
                    RejectedOrder(
                        symbol, "SELL", Decimal("0"), "short_equity_not_supported", day, weight
                    )
                )
                # Keep existing long position if a negative target was requested -- do not
                # silently liquidate on an unsupported signal.
                target_qty = max(current, Decimal("0"))
            else:
                target_qty = d(round(float(weight_dec * nav_local / price)))
                if target_qty < 0:
                    target_qty = Decimal("0")
        elif inst.asset_class == AssetClass.FUTURE:
            contract_notional = price * inst.point_value
            if contract_notional <= 0:
                rejected.append(
                    RejectedOrder(symbol, "HOLD", Decimal("0"), "invalid_contract_notional", day, weight)
                )
                continue
            target_qty = d(round(float(weight_dec * nav_local / contract_notional)))
        else:
            target_qty = d(round(float(weight_dec * nav_local / price)))

        delta = target_qty - current
        if abs(delta) < Decimal("0.5"):
            continue
        orders.append(
            OrderRequest(
                symbol=symbol,
                side="BUY" if delta > 0 else "SELL",
                quantity=abs(delta),
                current_quantity=current,
                target_quantity=target_qty,
                target_weight=weight,
                created_on=day,
                reason="rebalance",
            )
        )
    return orders, rejected


def execute_orders(
    day: date,
    orders: list[OrderRequest],
    bars_by_symbol: Mapping[str, pd.DataFrame],
    instruments: InstrumentMaster | Mapping[str, Instrument],
    config: ExecutionConfig,
    index_membership: Any = None,
    fx_rates: Mapping[str, Decimal | float] | None = None,
    held_symbols: Collection[str] | None = None,
    now: date | None = None,
    bars_on_day: Mapping[str, pd.Series] | None = None,
    adv_by_symbol: Mapping[str, AdvSnapshot] | None = None,
) -> ExecutionOutcome:
    """Execute orders at `day`'s close-auction proxy with filters and participation caps."""
    fx_rates = fx_rates or {}
    held = set(held_symbols or ())
    outcome = ExecutionOutcome()
    cap_date = now or day
    for order in orders:
        symbol = order.symbol
        if order.expires_on is not None and cap_date > order.expires_on:
            outcome.rejected.append(
                RejectedOrder(symbol, order.side, order.quantity, "residual_expired", day, order.target_weight)
            )
            continue
        try:
            inst = _get_instrument(instruments, symbol)
        except KeyError:
            outcome.rejected.append(
                RejectedOrder(symbol, order.side, order.quantity, "unknown_instrument", day, order.target_weight)
            )
            continue
        bars = bars_by_symbol.get(symbol)
        if bars_on_day is not None:
            bar = bars_on_day.get(symbol)
        else:
            bar = _bar_row(bars, day)
        if adv_by_symbol is not None and symbol in adv_by_symbol:
            adv = adv_by_symbol[symbol]
        else:
            adv = compute_adv(bars, day, config.adv_window)
        held_symbol = symbol in held or order.current_quantity > 0
        # Treat an order as an exit/reduction when it moves the position closer to flat.
        cur_q = order.current_quantity
        tgt_q = order.target_quantity
        is_exit = abs(tgt_q) < abs(cur_q) and (cur_q == 0 or tgt_q == 0 or (cur_q > 0) == (tgt_q > 0))
        reason = check_eligibility(
            symbol,
            order.side,
            day,
            bar,
            adv,
            config,
            index_membership=index_membership,
            held=held_symbol,
            is_exit=is_exit,
        )
        if reason:
            outcome.rejected.append(
                RejectedOrder(symbol, order.side, order.quantity, reason, day, order.target_weight)
            )
            continue
        assert bar is not None
        close = d(float(bar["close"]))
        # Cap at max participation of trailing ADV.  Futures ADV is in contracts.
        cap_qty = d(config.max_participation_rate * float(adv.shares)).to_integral_value(
            rounding=ROUND_FLOOR
        )
        if cap_qty <= 0:
            outcome.rejected.append(
                RejectedOrder(symbol, order.side, order.quantity, "below_volume_cap", day, order.target_weight)
            )
            continue
        fill_qty = min(order.quantity, cap_qty)
        remaining = order.quantity - fill_qty
        if remaining > 0:
            if config.carry_residual:
                expiry = order.expires_on or (
                    day + timedelta(days=config.max_residual_calendar_days)
                )
                outcome.residual_orders.append(
                    replace(
                        order,
                        quantity=remaining,
                        created_on=order.created_on or day,
                        expires_on=expiry,
                        reason="residual",
                    )
                )
                outcome.events.append(
                    {"symbol": symbol, "event": "capped", "requested": float(order.quantity),
                     "filled": float(fill_qty), "residual": float(remaining)}
                )
            else:
                outcome.events.append(
                    {"symbol": symbol, "event": "capped_no_carry", "requested": float(order.quantity),
                     "filled": float(fill_qty), "dropped": float(remaining)}
                )
                # With carry disabled, either reject entirely or fill the cap.  Standard
                # interpretation: the unfillable part is dropped, the permitted part trades.
        participation = fill_qty / adv.shares if adv.shares > 0 else Decimal("0")
        utilization = float(participation) / config.max_participation_rate
        impact = config.impact_bps * min(utilization, 1.0)
        total_bps = d(config.auction_spread_bps + config.slippage_bps + impact)
        sign = Decimal("1") if order.side == "BUY" else Decimal("-1")
        fill_price = close * (Decimal("1") + sign * total_bps / Decimal("10000"))
        # Round to tick size where sensible (avoid sub-cent absurdity for equities too).
        tick = inst.tick_size if inst.tick_size > 0 else Decimal("0.01")
        if tick > 0:
            # Always round adverse to the tick: buys round up, sells round down, so tick
            # rounding can never silently erase the modelled cost.
            rounding = ROUND_CEILING if order.side == "BUY" else ROUND_FLOOR
            steps = (fill_price / tick).to_integral_value(rounding=rounding)
            fill_price = steps * tick
            if fill_price <= 0:
                fill_price = close
        multiplier = inst.point_value if inst.is_future else Decimal("1")
        notional_local = fill_qty * fill_price * multiplier
        if inst.is_future:
            commission = fill_qty * d(config.futures_commission_per_contract)
            if config.commission_bps:
                commission += notional_local * d(config.commission_bps) / Decimal("10000")
        else:
            commission = max(
                d(config.min_commission),
                fill_qty * d(config.commission_per_share)
                + notional_local * d(config.commission_bps) / Decimal("10000"),
            )
        fill = Fill(
            symbol=symbol,
            side=order.side,
            quantity=fill_qty,
            date=day,
            close_price=close,
            fill_price=fill_price,
            notional_local=notional_local,
            commission_local=commission,
            currency=inst.currency,
            participation=participation,
            total_bps=total_bps,
            asset_class=inst.asset_class.value,
            order_reason=order.reason,
            multiplier=multiplier,
            metadata={"requested_quantity": str(order.quantity), "adv_shares": str(adv.shares)},
        )
        outcome.fills.append(fill)
    return outcome
