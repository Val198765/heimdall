"""Brinson-Fachler performance attribution: decomposes active return (portfolio - benchmark)
into allocation (over/underweighting a sector vs. the benchmark), selection (picking better
names within a sector), and interaction effects -- the standard way a PM explains *why* a
portfolio beat or missed its benchmark, not just *that* it did (see docs/FUTURE_IDEAS.md #4).

v1 simplification, documented rather than hidden: this terminal's "benchmark" throughout the
rest of the app is a single symbol (e.g. SPY), not a basket with disclosed per-constituent
weights -- Norgate's data license gives point-in-time index *membership* (who's in/out) but
not each member's actual index weight. The API layer approximates "benchmark weights" as an
equal weight across an index's point-in-time constituents (see api/backtest.py), which is a
real, defensible proxy (not a fabricated one) but not the cap-weighted benchmark a client-facing
report would ultimately want -- upgrading it to real cap weights is a data-source problem, not
an attribution-math problem, once/if a source for those weights is available.
"""

from __future__ import annotations

import pandas as pd

UNCLASSIFIED = "Unclassified"


def _sector_of(symbol: str, sector_map: dict[str, str]) -> str:
    return sector_map.get(symbol, UNCLASSIFIED)


def brinson_fachler(
    portfolio_weights: pd.Series,
    benchmark_weights: pd.Series,
    symbol_returns: pd.Series,
    sector_map: dict[str, str],
) -> dict[str, dict[str, float]]:
    """Single-period sector attribution. All three `Series` are indexed by symbol; a symbol
    missing from `sector_map` is grouped under "Unclassified" rather than dropped, so a
    partially-synced classification cache still produces a usable (if partly opaque) report.

    Returns `{sector: {allocation, selection, interaction, total, portfolio_weight,
    benchmark_weight, portfolio_return, benchmark_return}}` -- `total` per sector sums (with
    the whole cross-section) to the period's active return `R_p - R_b`."""
    symbols = portfolio_weights.index.union(benchmark_weights.index).union(symbol_returns.index)
    wp = portfolio_weights.reindex(symbols).fillna(0.0)
    wb = benchmark_weights.reindex(symbols).fillna(0.0)
    r = symbol_returns.reindex(symbols).fillna(0.0)

    sectors = sorted({_sector_of(s, sector_map) for s in symbols})
    sector_wp: dict[str, float] = {}
    sector_wb: dict[str, float] = {}
    sector_rp: dict[str, float] = {}
    sector_rb: dict[str, float] = {}

    for sector in sectors:
        members = [s for s in symbols if _sector_of(s, sector_map) == sector]
        wp_s = float(wp.loc[members].sum())
        wb_s = float(wb.loc[members].sum())
        rp_s = float((wp.loc[members] * r.loc[members]).sum() / wp_s) if wp_s != 0 else 0.0
        rb_s = float((wb.loc[members] * r.loc[members]).sum() / wb_s) if wb_s != 0 else 0.0
        sector_wp[sector] = wp_s
        sector_wb[sector] = wb_s
        sector_rp[sector] = rp_s
        sector_rb[sector] = rb_s

    benchmark_total_return = sum(sector_wb[s] * sector_rb[s] for s in sectors)

    out: dict[str, dict[str, float]] = {}
    for sector in sectors:
        wp_s, wb_s = sector_wp[sector], sector_wb[sector]
        rp_s, rb_s = sector_rp[sector], sector_rb[sector]
        allocation = (wp_s - wb_s) * (rb_s - benchmark_total_return)
        selection = wb_s * (rp_s - rb_s)
        interaction = (wp_s - wb_s) * (rp_s - rb_s)
        out[sector] = {
            "allocation": allocation,
            "selection": selection,
            "interaction": interaction,
            "total": allocation + selection + interaction,
            "portfolio_weight": wp_s,
            "benchmark_weight": wb_s,
            "portfolio_return": rp_s,
            "benchmark_return": rb_s,
        }
    return out


def brinson_fachler_over_time(
    weights_history: pd.DataFrame,
    benchmark_weights_history: pd.DataFrame,
    returns_frame: pd.DataFrame,
    sector_map: dict[str, str],
) -> dict[str, dict[str, float]]:
    """Sums each rebalance period's arithmetic Brinson-Fachler effects into one per-sector
    total over the whole window. v1 simplification, documented: this is a simple arithmetic
    sum of single-period effects, not geometrically linked (Menchero/Frongello-style linking,
    which correctly compounds multi-period attribution so it foots exactly to the geometric
    total active return) -- for the short-to-medium backtest windows this terminal is built for
    today, the difference from geometric linking is second-order, and it keeps this function
    trivially testable/auditable per period rather than introducing a smoothing algorithm.
    Upgrade path noted, same as the `breadth()` -> `effective_breadth()` precedent in
    `fundamental_law.py`."""
    common_days = weights_history.index.intersection(benchmark_weights_history.index).intersection(
        returns_frame.index
    )
    totals: dict[str, dict[str, float]] = {}
    for day in common_days:
        period = brinson_fachler(
            weights_history.loc[day].dropna(),
            benchmark_weights_history.loc[day].dropna(),
            returns_frame.loc[day].dropna(),
            sector_map,
        )
        for sector, effects in period.items():
            bucket = totals.setdefault(
                sector, {"allocation": 0.0, "selection": 0.0, "interaction": 0.0, "total": 0.0}
            )
            bucket["allocation"] += effects["allocation"]
            bucket["selection"] += effects["selection"]
            bucket["interaction"] += effects["interaction"]
            bucket["total"] += effects["total"]
    return totals
