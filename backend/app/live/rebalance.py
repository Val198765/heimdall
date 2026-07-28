"""Diffs target weights against an account's *actual current* holdings to produce a whole-share
MOC trade list -- the live counterpart to `engine/share_accounting.py`'s simulated NAV walk.

That module proved the rounding/scaling math (`target_qty = round(target_dollars / price)`,
`investable_fraction = min(max_gross_leverage, 1 - min_cash_pct)`) inside a backtest, always
diffing against its own simulated prior-day share count. Here the "prior" side of the diff is
whatever IBKR reports the account actually holds right now -- so the same math rebalances
correctly whether the account starts flat, partially invested, or holding a completely different
prior book: a symbol held but absent from `target_weights` simply gets a full-liquidation delta,
with no separate code path needed.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.live.costs import estimate_commission, estimate_slippage, estimate_trade_cost


class TradeInstruction(BaseModel):
    symbol: str
    side: str  # "BUY" | "SELL"
    quantity: float  # positive share count
    current_qty: float
    target_qty: float
    current_weight: float
    target_weight: float
    order_type: str = "MOC"
    price: float = 0.0  # the EOD close this trade was sized against
    market_value: float = 0.0  # quantity * price
    estimated_commission: float = 0.0  # see `commission_source` for where this number came from
    estimated_slippage: float = 0.0  # always the 3bps-of-notional buffer, see live/costs.py
    estimated_cost: float = 0.0  # commission + slippage
    # "formula": live/costs.py's hardcoded IBKR-fixed-schedule approximation (no broker round
    # trip needed, always available). "ibkr_whatif": IBKR's own real, account-specific
    # commission via a what-if order request -- see `IBKRClient.whatif_commission`. The preview
    # endpoint upgrades every trade to "ibkr_whatif" when it can; this stays "formula" only if
    # that lookup fails for a symbol (or when nothing enriched it at all, e.g. in tests).
    commission_source: str = "formula"


def _investable_scale(
    target_weights: dict[str, float], min_cash_pct: float, max_gross_leverage: float
) -> float:
    """Shared by `generate_trade_list` and `compute_rebalance_stats` so "after" exposure
    figures always reflect the same leverage-cap scaling the actual trade list was built with,
    not a separately-derived approximation.

    `max_gross_leverage` is the real cap on gross exposure -- values above 1.0 mean genuine
    margin leverage, which this account's buying power supports. `min_cash_pct` is a separate,
    independent floor: only when it's actually set (>0) does it additionally reduce exposure to
    reserve that much of NAV as uninvested cash. It must never silently act as an implicit 1.0x
    ceiling the way `min(max_gross_leverage, 1 - min_cash_pct)` does when `min_cash_pct == 0` --
    that would make it impossible to ever exceed 1.0x gross even with a raised leverage cap."""
    investable_fraction = max_gross_leverage
    if min_cash_pct > 0:
        investable_fraction = min(investable_fraction, max(0.0, 1.0 - min_cash_pct))
    gross_weight = sum(abs(w) for w in target_weights.values())
    return (
        1.0
        if gross_weight <= investable_fraction or gross_weight == 0
        else investable_fraction / gross_weight
    )


def generate_trade_list(
    target_weights: dict[str, float],
    current_positions: dict[str, float],
    prices: dict[str, float],
    net_liquidation: float,
    min_cash_pct: float = 0.0,
    max_gross_leverage: float = 1.0,
) -> list[TradeInstruction]:
    """`prices` must have an entry for every symbol in `target_weights` or `current_positions`
    with a nonzero position -- raises `KeyError` (via the price lookup below) otherwise, the
    same "can't trade without a price" boundary `share_accounting.py` enforces by holding
    instead. A live rebalance should never silently skip a symbol it can't price; the caller
    (the API layer) is expected to fetch prices for exactly this symbol set before calling in.
    """
    scale = _investable_scale(target_weights, min_cash_pct, max_gross_leverage)

    touched = set(target_weights) | set(current_positions)
    instructions: list[TradeInstruction] = []

    for symbol in touched:
        price = prices[symbol]
        current_qty = current_positions.get(symbol, 0.0)
        target_weight = target_weights.get(symbol, 0.0) * scale
        target_dollars = target_weight * net_liquidation
        target_qty = float(round(target_dollars / price)) if price > 0 else current_qty

        delta = target_qty - current_qty
        if round(delta) == 0:
            continue

        current_weight = (current_qty * price) / net_liquidation if net_liquidation else 0.0
        quantity = abs(delta)
        instructions.append(
            TradeInstruction(
                symbol=symbol,
                side="BUY" if delta > 0 else "SELL",
                quantity=quantity,
                current_qty=current_qty,
                target_qty=target_qty,
                current_weight=current_weight,
                target_weight=target_weight,
                price=price,
                market_value=quantity * price,
                estimated_commission=estimate_commission(quantity, price),
                estimated_slippage=estimate_slippage(quantity, price),
                estimated_cost=estimate_trade_cost(quantity, price),
            )
        )

    return instructions


class RebalanceStats(BaseModel):
    """Portfolio-level before/after exposure -- distinct from the per-symbol `TradeInstruction`
    list, since "after" exposure needs every target-weight symbol (including ones already at
    target, which never appear in the trade list), not just the ones that actually trade."""

    turnover_dollars: float
    gross_exposure_before: float  # sum |weight| across current holdings
    net_exposure_before: float  # sum weight (signed) across current holdings
    gross_exposure_after: float  # sum |weight| across scaled target weights
    net_exposure_after: float  # sum weight (signed) across scaled target weights


def compute_rebalance_stats(
    trades: list[TradeInstruction],
    target_weights: dict[str, float],
    current_positions: dict[str, float],
    prices: dict[str, float],
    net_liquidation: float,
    min_cash_pct: float = 0.0,
    max_gross_leverage: float = 1.0,
) -> RebalanceStats:
    scale = _investable_scale(target_weights, min_cash_pct, max_gross_leverage)
    scaled_targets = {s: w * scale for s, w in target_weights.items()}
    current_weights = {
        s: (qty * prices[s]) / net_liquidation
        for s, qty in current_positions.items()
        if net_liquidation and s in prices
    }

    return RebalanceStats(
        turnover_dollars=sum(t.quantity * prices[t.symbol] for t in trades),
        gross_exposure_before=sum(abs(w) for w in current_weights.values()),
        net_exposure_before=sum(current_weights.values()),
        gross_exposure_after=sum(abs(w) for w in scaled_targets.values()),
        net_exposure_after=sum(scaled_targets.values()),
    )
