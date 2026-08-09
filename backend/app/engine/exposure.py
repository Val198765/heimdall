"""Shared "how much of NAV can actually be invested" math.

Used everywhere a set of target weights needs to be scaled down (never up) to respect a gross
leverage cap and/or a cash floor: whole-share accounting, live rebalancing, and the multi-sleeve
portfolio/risk-optimization endpoints all need the identical formula. Having independent copies
of this formula is exactly how `engine/share_accounting.py` silently diverged from
`live/rebalance.py`'s (correct) version -- see docs/ENGINE_ISSUES.md's cash/collateral audit.
"""

from __future__ import annotations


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
