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

# Below this, a sector's weight is treated as zero rather than divided into -- a near-zero (but
# not exactly zero) weight sliver otherwise blows up rp_s/rb_s to absurd magnitudes (observed:
# ~2.6e15) since the numerator isn't correspondingly near-zero. See ENGINE_ISSUES.md.
_MIN_SECTOR_WEIGHT = 1e-8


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
        rp_s = (
            float((wp.loc[members] * r.loc[members]).sum() / wp_s) if abs(wp_s) > _MIN_SECTOR_WEIGHT else 0.0
        )
        rb_s = (
            float((wb.loc[members] * r.loc[members]).sum() / wb_s) if abs(wb_s) > _MIN_SECTOR_WEIGHT else 0.0
        )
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
    `fundamental_law.py`.

    Vectorized across days rather than looping `brinson_fachler` per day: the per-day version
    did `common_days x sectors x 4` separate `.loc[members]` fancy-index calls (~216 days x 10
    sectors x 4 = ~8,640 calls on a real S&P 500 run, measured at ~2.8s, pure CPU overhead
    unaffected by cache state -- see ENGINE_ISSUES.md). Reindexing all three frames to the same
    full symbol set once and grouping columns by sector (a `groupby` on the transposed frame)
    computes every day's per-sector weights/returns in a handful of matrix operations instead.
    Extra zero-weight/zero-return columns added by the reindex don't change any sector's summed
    weight or return, so this produces numerically identical totals to summing the per-day
    `brinson_fachler` calls (see test_attribution.py)."""
    common_days = weights_history.index.intersection(benchmark_weights_history.index).intersection(
        returns_frame.index
    )
    if len(common_days) == 0:
        return {}

    all_symbols = weights_history.columns.union(benchmark_weights_history.columns).union(
        returns_frame.columns
    )
    wp = weights_history.loc[common_days].reindex(columns=all_symbols).fillna(0.0)
    wb = benchmark_weights_history.loc[common_days].reindex(columns=all_symbols).fillna(0.0)
    r = returns_frame.loc[common_days].reindex(columns=all_symbols).fillna(0.0)

    sector_of = pd.Index([_sector_of(s, sector_map) for s in all_symbols], name="sector")

    wp_sector = wp.T.groupby(sector_of).sum().T
    wb_sector = wb.T.groupby(sector_of).sum().T
    rp_num_sector = (wp * r).T.groupby(sector_of).sum().T
    rb_num_sector = (wb * r).T.groupby(sector_of).sum().T

    # 0/0 -> NaN when a sector holds no weight on a given day, and a near-zero (but not exactly
    # zero) sector weight would otherwise blow the ratio up to absurd magnitudes since the
    # numerator isn't correspondingly near-zero -- `.where` floors both cases to 0 instead of
    # dividing, matching `brinson_fachler`'s explicit `abs(wp_s) > _MIN_SECTOR_WEIGHT` guard.
    rp_sector = rp_num_sector.divide(wp_sector).where(wp_sector.abs() > _MIN_SECTOR_WEIGHT, 0.0)
    rb_sector = rb_num_sector.divide(wb_sector).where(wb_sector.abs() > _MIN_SECTOR_WEIGHT, 0.0)

    benchmark_total_return = (wb_sector * rb_sector).sum(axis=1)

    allocation = wp_sector.sub(wb_sector).mul(rb_sector.sub(benchmark_total_return, axis=0))
    selection = wb_sector.mul(rp_sector.sub(rb_sector))
    interaction = wp_sector.sub(wb_sector).mul(rp_sector.sub(rb_sector))
    total = allocation + selection + interaction

    return {
        sector: {
            "allocation": float(allocation[sector].sum()),
            "selection": float(selection[sector].sum()),
            "interaction": float(interaction[sector].sum()),
            "total": float(total[sector].sum()),
        }
        for sector in wp_sector.columns
    }


def sector_exposure_over_time(
    weights_history: pd.DataFrame, sector_map: dict[str, str]
) -> dict[str, dict[str, float]]:
    """Portfolio sector weight per rebalance day -- a time series, not the single
    end-of-window snapshot `brinson_fachler`'s allocation/selection/interaction split
    reports. Answers "is this book's sector mix holding steady or drifting away from what it
    started as," the standard institutional style-drift check (see docs/FUTURE_IDEAS.md #12).

    Returns `{date_iso: {sector: weight}}`, one entry per day in `weights_history`'s index.
    Reuses the same `groupby(sector_of)` vectorization `brinson_fachler_over_time` uses instead
    of a per-day Python loop for the sector aggregation itself -- cheap even over a long window.
    The final reshape into nested dicts uses `to_dict(orient="index")` rather than `iterrows()`
    -- `iterrows()` builds a full (label-indexed) `Series` object per row just to immediately
    discard it, which measured as the dominant cost of this function at 40-year scale (~300ms of
    an otherwise ~15ms operation); `to_dict` does the same reshape as one bulk call."""
    if weights_history.empty:
        return {}
    sector_of = pd.Index(
        [_sector_of(s, sector_map) for s in weights_history.columns], name="sector"
    )
    by_sector = weights_history.T.groupby(sector_of).sum().T
    return {
        str(day.date()): {sector: float(v) for sector, v in row.items()}
        for day, row in by_sector.to_dict(orient="index").items()
    }
