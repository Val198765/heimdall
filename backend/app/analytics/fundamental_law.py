"""Grinold-Kahn Fundamental Law of Active Management: IR ~= IC * sqrt(BR) * TC.

Grounds "how aggressively should this sleeve be sized" in the actual empirical drivers of its
information ratio, instead of an abstract risk-aversion number:

- IC (information coefficient): how good the signal actually is -- the correlation between
  what a sleeve tilted toward each rebalance and what subsequently happened.
- BR (breadth): how many genuinely independent bets it takes per year to express that skill.
- TC (transfer coefficient): how much of the *unconstrained* optimal signal survives real-world
  constraints (bounds, leverage caps) into the *actual* weights traded.

v1 simplification, documented rather than hidden: `breadth` here counts non-zero positions per
rebalance and annualizes by trading days -- this overstates breadth under daily rebalancing of
the same names, since consecutive days' bets on AAPL are not independent bets the way research
coverage of 50 distinct names would be. The Clarke/de Silva/Thorley autocorrelation-adjusted
effective-breadth estimator is the natural refinement once this is validated against realized
numbers (see docs/ROADMAP.md).
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def information_coefficient(
    weights_history: pd.DataFrame, forward_returns: pd.DataFrame, periods_per_year: int = 252
) -> float | None:
    """Mean cross-sectional rank correlation (Spearman) between each rebalance's weights and
    the forward return realized by each name over the following period. `forward_returns` must
    be aligned so that `forward_returns.loc[d]` is the return realized *after* the weights
    decided on day `d` -- i.e. already shifted by the caller to the correct execute/realize
    window (see `engine/backtest.py`'s day N -> N+1 -> N+2 timing).

    Returns `None` (not NaN, so it survives JSON) if there's no overlapping data to score --
    including the common case of an equal-weight in/out strategy, where every held name gets
    the exact same weight: IC measures whether *bigger conviction* predicted *bigger return*,
    which is undefined when there's no conviction dispersion among the names held (only a
    binary in/out decision). A proportional-conviction signal (weight scaled by score, not
    equal-weighted) is what this is meant to score."""
    common_days = weights_history.index.intersection(forward_returns.index)
    daily_ic: list[float] = []
    for day in common_days:
        w = weights_history.loc[day].dropna()
        r = forward_returns.loc[day].reindex(w.index).dropna()
        w = w.reindex(r.index)
        if len(w) < 3 or w.std() == 0 or r.std() == 0:
            continue
        ic = w.rank().corr(r.rank())
        if ic == ic:  # not NaN
            daily_ic.append(float(ic))
    if not daily_ic:
        return None
    return float(np.mean(daily_ic))


def breadth(weights_history: pd.DataFrame, periods_per_year: int = 252) -> float | None:
    """Mean number of non-zero positions per rebalance, annualized by trading days. See the
    module docstring for the "overstates breadth under daily rebalancing" caveat."""
    if weights_history.empty:
        return None
    active_counts = (weights_history.fillna(0) != 0).sum(axis=1)
    if active_counts.empty:
        return None
    return float(active_counts.mean() * periods_per_year)


def effective_breadth(weights_history: pd.DataFrame, periods_per_year: int = 252) -> float | None:
    """Clarke/de Silva/Thorley-style correction to `breadth()`: discounts the naive per-
    rebalance active-position count by how serially correlated each name's own weight series
    is across consecutive rebalances. `breadth()` treats a position held unchanged for 10
    straight days as 10 independent bets; if that position never actually changes (lag-1
    autocorrelation rho=1), those are really one bet held 10 days, not ten -- effective breadth
    should discount toward that. Conversely, a name whose weight is uncorrelated day to day
    (rho=0) really is contributing independent bets each rebalance, matching the naive count.

    Implementation: `rho` is the average lag-1 autocorrelation across all symbol weight
    series (0 where undefined -- e.g. a symbol that's never held), then the naive breadth is
    scaled by the standard AR(1) effective-sample-size correction `(1 - rho) / (1 + rho)`
    (Bartlett/Quenouille) -- rho near 1 (sticky positions) drives effective breadth toward 0;
    rho near 0 (genuinely fresh bets each rebalance) leaves it near the naive count unchanged.

    Per the module docstring: use once the simple v1 `breadth()` has been validated against a
    few real strategies' realized IR, as the natural refinement for daily-rebalanced signals
    that hold the same names for many consecutive days."""
    naive = breadth(weights_history, periods_per_year)
    if naive is None:
        return None
    filled = weights_history.fillna(0)
    autocorrs: list[float] = []
    for col in filled.columns:
        series = filled[col]
        if len(series) < 3 or (series == 0).all():
            continue  # never held at all -- not a bet, not a persistence signal either way
        if series.std() == 0:
            # Held at one unchanged nonzero weight for the entire window: maximal persistence
            # (rho=1), not "undefined" -- `.autocorr()` returns NaN here (zero variance), which
            # would otherwise silently skip exactly the pathological case this function exists
            # to catch.
            autocorrs.append(1.0)
            continue
        rho = series.autocorr(lag=1)
        if rho == rho:  # not NaN
            autocorrs.append(float(rho))
    if not autocorrs:
        return naive
    rho_avg = float(np.mean(autocorrs))
    rho_avg = max(-0.999, min(0.999, rho_avg))  # guard the (1 + rho) denominator near rho=-1
    return max(0.0, naive * (1 - rho_avg) / (1 + rho_avg))


def transfer_coefficient(
    unconstrained_weights: pd.Series, constrained_weights: pd.Series
) -> float | None:
    """Correlation between the weights an unconstrained optimizer would have chosen and the
    weights actually used after bounds/leverage constraints bind -- 1.0 means constraints didn't
    cost anything, lower means real constraint drag on the sleeve's effective skill."""
    names = unconstrained_weights.index.union(constrained_weights.index)
    u = unconstrained_weights.reindex(names).fillna(0.0)
    c = constrained_weights.reindex(names).fillna(0.0)
    if len(names) < 3 or u.std() == 0 or c.std() == 0:
        return None
    tc = u.corr(c)
    return float(tc) if tc == tc else None


def fundamental_law_ir(ic: float | None, br: float | None, tc: float = 1.0) -> float | None:
    """IR ~= IC * sqrt(BR) * TC -- the implied information ratio these three empirical inputs
    predict, for comparison against the sleeve's actually realized IR (`ex_post.information_ratio`)."""
    if ic is None or br is None or br < 0:
        return None
    return float(ic * np.sqrt(br) * tc)
