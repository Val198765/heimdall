"""Realistic per-order cost estimate for live paper trades -- IBKR's actual fixed commission
schedule plus a flat slippage assumption, distinct from the flat backtest-style bps-of-turnover
figure `analytics/costs.py` uses (that one is calibrated for a whole fund's annualized cost
drag; this one prices one specific order about to be sent to a real broker).

IBKR fixed (non-Lite) US equity commission: $0.005/share, $1.00 minimum per order, capped at 1%
of trade value (ibkr.com pricing page, "IBKR Pro - Fixed", US stocks).

Slippage: 3bps of trade notional per side/leg -- a flat assumption (no limit-order-book/market-
impact model here). This is per *leg*, not a same-symbol round trip: a rebalance that buys AAA
and separately sells BBB is two independent 3bps legs, not one 6bps round trip on one name --
6bps only applies if the same symbol is both bought and sold across two trades (rare here, since
`rebalance.generate_trade_list` nets each symbol to a single delta).
"""

from __future__ import annotations

IBKR_COMMISSION_PER_SHARE = 0.005
IBKR_MIN_COMMISSION = 1.00
IBKR_MAX_COMMISSION_PCT_OF_NOTIONAL = 0.01
IBKR_FUTURES_COMMISSION_PER_CONTRACT = 2.50
SLIPPAGE_BPS_PER_SIDE = 3.0


def estimate_commission(
    quantity: float,
    price: float,
    *,
    multiplier: float = 1.0,
    asset_class: str = "equity",
) -> float:
    """Formula fallback estimate; futures use a per-contract estimate and are normally
    replaced by the account's real IBKR what-if commission in previews."""
    if str(asset_class).lower() == "future":
        return IBKR_FUTURES_COMMISSION_PER_CONTRACT * abs(quantity)
    notional = abs(quantity) * price * abs(multiplier)
    if notional <= 0:
        return 0.0
    # Floor at the $1 minimum, then cap at 1% of trade value -- the cap has to win over the
    # floor for very small notional orders (a $50 order should never cost $1, that's 2%), so it
    # applies last, not the other way around.
    floored = max(IBKR_MIN_COMMISSION, IBKR_COMMISSION_PER_SHARE * abs(quantity))
    return min(floored, IBKR_MAX_COMMISSION_PCT_OF_NOTIONAL * notional)


def estimate_slippage(
    quantity: float,
    price: float,
    slippage_bps: float = SLIPPAGE_BPS_PER_SIDE,
    *,
    multiplier: float = 1.0,
) -> float:
    return abs(quantity) * price * abs(multiplier) * slippage_bps / 10_000


def estimate_trade_cost(
    quantity: float,
    price: float,
    slippage_bps: float = SLIPPAGE_BPS_PER_SIDE,
    *,
    multiplier: float = 1.0,
    asset_class: str = "equity",
) -> float:
    return estimate_commission(
        quantity, price, multiplier=multiplier, asset_class=asset_class
    ) + estimate_slippage(quantity, price, slippage_bps, multiplier=multiplier)
