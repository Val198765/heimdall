"""Response shapes shared by /backtest, /portfolio, and /risk — kept in one place so the
three endpoints report gross/net metrics and cost breakdowns identically."""

from __future__ import annotations

import pandas as pd
from pydantic import BaseModel

from app.analytics.attribution import brinson_fachler_over_time
from app.analytics.ex_post import compute_metrics
from app.data.cache_feed import read_sector_map
from app.data.feed import DataFeed, get_constituents_frame, get_eod_bars_bulk


class Metrics(BaseModel):
    information_ratio: float | None
    tracking_error: float | None
    active_return_annualized: float | None
    hit_rate: float | None
    max_drawdown: float | None
    ulcer_index: float | None = None
    sharpe: float | None
    benchmark_sharpe: float | None
    sortino: float | None = None
    calmar: float | None = None
    omega: float | None = None
    skewness: float | None = None
    kurtosis: float | None = None
    historical_var_95: float | None = None
    historical_cvar_95: float | None = None
    jensens_alpha: float | None = None
    beta: float | None = None
    up_capture: float | None = None
    down_capture: float | None = None
    appraisal_ratio: float | None = None
    correlation: float | None = None
    r_squared: float | None = None


class CostTotals(BaseModel):
    total_commission: float
    total_slippage: float
    total_financing: float
    total_short_borrow: float = 0.0
    total_mer: float
    trading_expense_ratio_annualized: float
    financing_expense_ratio_annualized: float
    short_borrow_expense_ratio_annualized: float = 0.0
    mer_realized_annualized: float
    total_expense_ratio_annualized: float


class LeveragePoint(BaseModel):
    date: str
    nav: float
    leverage_ratio: float
    revolver_draw: float


def build_leverage_series(
    nav: pd.Series, leverage_ratio: pd.Series, revolver_draw: pd.Series
) -> list[LeveragePoint]:
    return [
        LeveragePoint(
            date=str(d.date()),
            nav=float(nav.loc[d]),
            leverage_ratio=float(leverage_ratio.loc[d]),
            revolver_draw=float(revolver_draw.loc[d]),
        )
        for d in nav.index
    ]


class BenchmarkComparisonPoint(BaseModel):
    date: str
    cum_return: float


class BenchmarkComparison(BaseModel):
    symbol: str
    series: list[BenchmarkComparisonPoint]
    metrics: Metrics


def compute_benchmark_comparisons(
    feed: DataFeed,
    symbols: list[str],
    net_returns: pd.Series,
    risk_free: float | pd.Series,
) -> list[BenchmarkComparison]:
    """Compares the fund's realized net returns against each of `symbols` — additional
    benchmarks beyond the single required `benchmark_symbol` every endpoint's beta layer is
    defined against (that one stays the alpha-vs-beta anchor everywhere else), purely for
    side-by-side reporting: cumulative return plus the same ex-post metrics package computed
    against each one. Silently skips a symbol with no overlapping price data rather than
    failing the whole request over one bad comparison symbol."""
    if not symbols or net_returns.empty:
        return []
    start = net_returns.index.min().date()
    end = net_returns.index.max().date()
    comparisons: list[BenchmarkComparison] = []
    for symbol in symbols:
        bars = feed.get_eod_bars(symbol, start, end)
        if bars is None or bars.empty:
            continue
        dividend = bars["dividend"] if "dividend" in bars.columns else 0.0
        returns = ((bars["close"].diff() + dividend) / bars["close"].shift(1)).reindex(net_returns.index)
        if returns.dropna().empty:
            continue
        returns = returns.fillna(0.0)
        cum = (1 + returns).cumprod() - 1
        comparisons.append(
            BenchmarkComparison(
                symbol=symbol,
                series=[
                    BenchmarkComparisonPoint(date=str(d.date()), cum_return=float(cum.loc[d]))
                    for d in cum.index
                ],
                metrics=Metrics(**compute_metrics(net_returns, returns, risk_free)),
            )
        )
    return comparisons


class SectorAttribution(BaseModel):
    allocation: float
    selection: float
    interaction: float
    total: float


def compute_sector_attribution(
    feed: DataFeed,
    universe_index: str | None,
    weights_history: pd.DataFrame,
    start,
    end,
    bars_by_symbol: dict[str, pd.DataFrame] | None = None,
) -> dict[str, SectorAttribution]:
    """Brinson-Fachler sector attribution for a dynamic-universe sleeve/portfolio — only
    possible when `universe_index` is set (a fixed symbol list has no natural benchmark basket
    to compare sector weights against) and `scripts/sync_norgate_cache.py --sync-classifications`
    has been run at least once (see `app/data/cache_feed.py::read_sector_map`). Returns `{}`
    rather than erroring in either unmet case, same as the risk-free-rate/data-coverage
    "not synced yet" fallback pattern elsewhere in this codebase.

    Benchmark weights are an equal weight across the index's point-in-time constituents (the
    real weight disclosure Norgate's membership data license doesn't include) -- see
    `app/analytics/attribution.py`'s module docstring for why.

    `bars_by_symbol` (optional): the caller's already-fetched bulk price data (e.g. what
    `BacktestEngine.run` fetched via a shared `data_cache`), reused here instead of a second
    full-universe bulk fetch of the same symbols -- see ENGINE_ISSUES.md for how much this used
    to cost on a full S&P 500 run. Falls back to fetching it directly (today's behavior) when
    not supplied, so this stays usable standalone."""
    if not universe_index or weights_history.empty:
        return {}
    sector_map = read_sector_map()
    if not sector_map:
        return {}

    membership_frame = get_constituents_frame(feed, universe_index)
    if membership_frame is None or membership_frame.empty:
        return {}
    benchmark_weights_history = membership_frame.reindex(weights_history.index).fillna(0)
    row_sums = benchmark_weights_history.sum(axis=1).replace(0, pd.NA)
    benchmark_weights_history = benchmark_weights_history.div(row_sums, axis=0).fillna(0.0)

    symbols = list(weights_history.columns)
    if bars_by_symbol is not None:
        bars = {s: bars_by_symbol[s] for s in symbols if s in bars_by_symbol}
    else:
        bars = get_eod_bars_bulk(feed, symbols, start, end)
    close_df = pd.DataFrame(
        {s: df["close"] for s, df in bars.items() if df is not None and not df.empty}
    )
    if close_df.empty:
        return {}
    # Next-period return aligned to the signal-day index -- same diagnostic-level simplification
    # `_sleeve_forward_returns` in api/risk.py already uses for the information-coefficient
    # calculation (scoring what the weights *implied*, not the engine's own N->N+1->N+2 lag).
    forward_returns = close_df.pct_change(fill_method=None).shift(-1).reindex(weights_history.index)

    totals = brinson_fachler_over_time(
        weights_history, benchmark_weights_history, forward_returns, sector_map
    )
    return {sector: SectorAttribution(**effects) for sector, effects in totals.items()}
