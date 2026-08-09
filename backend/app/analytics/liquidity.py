"""Days-to-liquidate: how long, at a capped participation rate of trailing average daily
volume, it would take to fully exit each position -- a different question from the cost
model's slippage bps (which prices the market impact of a trade), this prices *time* instead.
Standard institutional convention: no more than X% of a name's own trailing ADV per day,
commonly 3% for a liquidity-conscious book (see docs/FUTURE_IDEAS.md #11)."""

from __future__ import annotations

import pandas as pd

DEFAULT_PARTICIPATION_RATE = 0.03
DEFAULT_ADV_WINDOW_DAYS = 30


def days_to_liquidate(
    weights: dict[str, float],
    nav: float,
    bars_by_symbol: dict[str, pd.DataFrame],
    participation_rate: float = DEFAULT_PARTICIPATION_RATE,
    adv_window: int = DEFAULT_ADV_WINDOW_DAYS,
) -> dict[str, float | None]:
    """Returns `{symbol: days_to_liquidate}` for every symbol in `weights` with a nonzero
    position. `None` when volume/price data isn't available to estimate it, rather than
    silently reporting 0 (which would read as "instant" instead of "unknown").

    `bars_by_symbol` must have a `volume` column, with its last row being the as-of date the
    position is priced at -- callers typically pass the same bulk-fetched bars the backtest
    engine already fetched for the run, sliced to (or ending at) the run's last day."""
    out: dict[str, float | None] = {}
    for symbol, weight in weights.items():
        if weight == 0:
            continue
        bars = bars_by_symbol.get(symbol)
        if bars is None or bars.empty or "volume" not in bars.columns or "close" not in bars.columns:
            out[symbol] = None
            continue
        recent_volume = bars["volume"].tail(adv_window)
        adv = float(recent_volume.mean()) if not recent_volume.empty else 0.0
        price = float(bars["close"].iloc[-1])
        if adv <= 0 or price <= 0 or nav <= 0:
            out[symbol] = None
            continue
        position_shares = (abs(weight) * nav) / price
        out[symbol] = position_shares / (participation_rate * adv)
    return out
