"""Shared "how much of NAV can actually be invested" math.

Used everywhere a set of target weights needs to be scaled down (never up) to respect a gross
leverage cap and/or a cash floor: whole-share accounting, live rebalancing, and the multi-sleeve
portfolio/risk-optimization endpoints all need the identical formula. Having independent copies
of this formula is exactly how `engine/share_accounting.py` silently diverged from
`live/rebalance.py`'s (correct) version -- see docs/ENGINE_ISSUES.md's cash/collateral audit.
"""

from __future__ import annotations

from typing import Mapping


def investable_fraction(min_cash_pct: float, max_gross_leverage: float) -> float:
    """The largest gross exposure (as a multiple of NAV) currently allowed.

    `max_gross_leverage` is the real ceiling -- values above 1.0 mean genuine margin leverage,
    which the account's buying power is assumed to support. `min_cash_pct` is a separate,
    independent floor: only when it's actually set (> 0) does it additionally tighten that
    ceiling to reserve that much of NAV as uninvested cash.

    It must never silently act as an implicit 1.0x ceiling when `min_cash_pct == 0` -- i.e. this
    must NOT be `min(max_gross_leverage, max(0.0, 1.0 - min_cash_pct))`, which evaluates to
    `min(max_gross_leverage, 1.0)` whenever `min_cash_pct == 0` and so makes it impossible to
    ever exceed 1.0x gross even with a raised leverage cap. `engine/share_accounting.py` shipped
    with exactly that bug (confirmed: with the default `min_cash_pct=0.0`, a strategy configured
    for `max_gross_leverage=2.0` was silently capped to 1.0x gross in whole-share mode) until
    this shared function replaced the inline formula."""
    fraction = max_gross_leverage
    if min_cash_pct > 0:
        fraction = min(fraction, max(0.0, 1.0 - min_cash_pct))
    return fraction


def scale_to_investable_fraction(
    weights: dict[str, float], min_cash_pct: float, max_gross_leverage: float
) -> float:
    """The uniform scale factor (<= 1.0) to apply to `weights` so their gross exposure (sum of
    absolute values) never exceeds `investable_fraction(min_cash_pct, max_gross_leverage)`.
    Returns 1.0 (no scaling) when gross exposure is already within the cap, or is zero."""
    cap = investable_fraction(min_cash_pct, max_gross_leverage)
    gross = sum(abs(w) for w in weights.values())
    if gross <= cap or gross == 0:
        return 1.0
    return cap / gross


def scale_target_weights(
    weights: dict[str, float] | Mapping[str, float],
    min_cash_pct: float,
    max_gross_leverage: float | None,
) -> dict[str, float]:
    """Accounting/live target-weight scaling with an independent cash-buffer floor.

    Unlevered strategies (gross <= 1.0) and caps <= 1.0 reserve ``min_cash_pct`` out of own
    capital (gross capped at ``min(max_gross_leverage, 1 - min_cash_pct)``).  A genuinely
    levered request (gross > 1.0 with ``max_gross_leverage > 1``) may use the full gross
    leverage cap; the simulator borrows extra where needed to keep the free-cash floor intact.
    """
    out = {str(k): float(v) for k, v in weights.items()}
    gross = sum(abs(v) for v in out.values())
    if gross <= 0:
        return out
    cap = None if max_gross_leverage is None else max(0.0, float(max_gross_leverage))
    if cap is None:
        effective_cap = gross
        if gross <= 1.0 + 1e-12 and min_cash_pct > 0:
            effective_cap = min(gross, max(0.0, 1.0 - float(min_cash_pct)))
    elif gross <= 1.0 + 1e-12 or cap <= 1.0 + 1e-12:
        effective_cap = cap
        if min_cash_pct > 0:
            effective_cap = min(cap, max(0.0, 1.0 - float(min_cash_pct)))
    else:
        effective_cap = cap
    scale = min(1.0, effective_cap / gross) if effective_cap > 0 else 0.0
    return {k: v * scale for k, v in out.items()}
