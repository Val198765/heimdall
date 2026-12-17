"""Response shapes shared by /backtest, /portfolio, and /risk — kept in one place so the
three endpoints report gross/net metrics and cost breakdowns identically."""

from __future__ import annotations

import pandas as pd
from pydantic import BaseModel, model_validator

from app.analytics.attribution import brinson_fachler_over_time, sector_exposure_over_time
from app.analytics.crowding import DEFAULT_FACTOR_PROXIES, factor_correlations
from app.analytics.ex_post import compute_metrics
from app.analytics.liquidity import DEFAULT_ADV_WINDOW_DAYS, DEFAULT_PARTICIPATION_RATE, days_to_liquidate
from app.data.feed import DataFeed, get_constituents_frame, get_eod_bars_bulk


def fills_to_dicts(fills: list) -> list[dict]:
    """`engine/backtest.py::Fill` objects -> JSON-safe dicts for the `fills` response field /
    Excel Trade_Blotter sheet -- shared by all three report endpoints (backtest/portfolio/risk),
    same pattern as each endpoint's own realized-gains dict conversion."""
    return [
        {
            "date": str(f.trade_date),
            "symbol": f.symbol,
            "side": f.side,
            "reason": f.reason,
            "quantity": f.quantity,
            "price": f.price,
            "trade_value": f.trade_value,
            "commission": f.commission,
            "slippage": f.slippage,
        }
        for f in fills
    ]


class SleeveRunMixin(BaseModel):
    """Shared shape for "one strategy-code run scoped to a universe": `RunStrategyRequest`,
    `RunBacktestRequest`, `SleeveInput` (Portfolio Builder), and `SleeveBoundsInput` (Risk &
    Optimization) all used to redeclare these same four fields plus an identical validator --
    consolidated here since a change to this shape (e.g. a new universe-source kind) previously
    had to be made in four places in sync, with nothing enforcing that."""

    symbols: list[str] | None = None
    universe_index: str | None = None
    code: str
    lookback_days: int = 0
    # Only meaningful with `universe_index` -- see BacktestEngine.run's docstring. Off by
    # default (today's behavior: a departed name simply disappears from view the day it leaves).
    enforce_membership_eligibility: bool = False

    @model_validator(mode="after")
    def _exactly_one_universe_source(self) -> "SleeveRunMixin":
        if bool(self.symbols) == bool(self.universe_index):
            raise ValueError("Provide exactly one of `symbols` or `universe_index`.")
        return self


class Metrics(BaseModel):
    information_ratio: float | None
    tracking_error: float | None
    active_return_annualized: float | None
    hit_rate: float | None
    max_drawdown: float | None
    max_drawdown_duration_days: int | None = None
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
    treynor_ratio: float | None = None
    m2_absolute: float | None = None
    m2_alpha: float | None = None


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
    # Reg T / FINRA 4210 diagnostics -- only populated when margin_mode="reg_t" (all 0 in
    # "institutional" mode, which has no regulatory ceiling to violate). Previously computed by
    # the engine but silently dropped before reaching the API response since this model didn't
    # carry them -- see engine/margin_ledger.py.
    total_interest_accrued: float = 0.0
    reg_t_initial_violation_days: int = 0
    reg_t_maintenance_call_days: int = 0
    margin_call_days: int = 0
    forced_liquidation_days: int = 0
    total_liquidated_value: float = 0.0
    revolver_draw_events: int = 0
    revolver_paydown_events: int = 0
    ending_revolver_balance: float = 0.0
    ending_margin_debit_balance: float = 0.0


class LeveragePoint(BaseModel):
    date: str
    nav: float
    leverage_ratio: float
    revolver_draw: float


def build_leverage_series(
    nav: pd.Series, leverage_ratio: pd.Series, revolver_draw: pd.Series
) -> list[LeveragePoint]:
    # zip over `.to_numpy()` instead of three `.loc[d]` label lookups per day (the codebase's
    # own documented anti-pattern -- see ENGINE_ISSUES.md) -- the series share `nav.index`, so
    # positional alignment is exact and the label-engine overhead is paid once per series.
    return [
        LeveragePoint(
            date=str(d.date()),
            nav=float(n),
            leverage_ratio=float(lev),
            revolver_draw=float(r),
        )
        for d, n, lev, r in zip(
            nav.index, nav.to_numpy(), leverage_ratio.to_numpy(), revolver_draw.to_numpy()
        )
    ]


class MarginLedgerPoint(BaseModel):
    """One day of the Reg T margin ledger -- see engine/margin_ledger.py. Only populated when
    a run used margin_mode="reg_t"; empty list otherwise (institutional mode has no ledger)."""

    date: str
    long_mv: float
    short_mv: float
    short_collateral: float
    margin_debit_balance: float
    revolver_balance: float
    free_cash: float
    interest_accrued: float
    # Dollar-denominated compliance fields, additive on top of the balances above -- see
    # engine/margin_ledger.py's per-day loop for the exact formulas. `escrowed_short_proceeds`
    # is the 100% of short market value the broker already holds (self-funding, not
    # redeployable); `initial_margin_required`/`maintenance_margin_required` are the dollar
    # versions of the Reg T/FINRA 4210 checks that drive `reg_t_initial_violation_days`/
    # `reg_t_maintenance_call_days` in `CostTotals`; `buying_power` is NAV net of the financed
    # margin debit balance.
    escrowed_short_proceeds: float
    initial_margin_required: float
    maintenance_margin_required: float
    buying_power: float
    nav: float


def build_margin_ledger_series(ledger: pd.DataFrame | None) -> list[MarginLedgerPoint]:
    """`ledger` is the date-indexed DataFrame `engine/margin_ledger.py::compute_margin_ledger`
    (or the sleeve-blended equivalent) produces -- `None`/empty (institutional mode, or before
    any run) returns `[]` so every caller can use this unconditionally, same as
    `build_leverage_series`."""
    if ledger is None or ledger.empty:
        return []
    # Positional zip over `.to_numpy()` columns instead of `iterrows()` (which constructs a
    # full Series object per row) -- the column order is fixed by `margin_ledger.py`, so this
    # is exact and avoids O(days) pandas row-object churn.
    cols = ["long_mv", "short_mv", "short_collateral", "margin_debit_balance", "revolver_balance",
            "free_cash", "interest_accrued", "escrowed_short_proceeds",
            "initial_margin_required", "maintenance_margin_required", "buying_power", "nav"]
    arrays = [ledger[c].to_numpy() for c in cols]
    return [
        MarginLedgerPoint(
            date=str(d.date()),
            long_mv=float(long_mv),
            short_mv=float(short_mv),
            short_collateral=float(short_collateral),
            margin_debit_balance=float(margin_debit_balance),
            revolver_balance=float(revolver_balance),
            free_cash=float(free_cash),
            interest_accrued=float(interest_accrued),
            escrowed_short_proceeds=float(escrowed_short_proceeds),
            initial_margin_required=float(initial_margin_required),
            maintenance_margin_required=float(maintenance_margin_required),
            buying_power=float(buying_power),
            nav=float(nav),
        )
        for d, long_mv, short_mv, short_collateral, margin_debit_balance, revolver_balance, \
            free_cash, interest_accrued, escrowed_short_proceeds, initial_margin_required, \
            maintenance_margin_required, buying_power, nav in zip(
                ledger.index, *arrays
            )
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
    sector_getter = getattr(feed, "get_sector_map", None)
    if sector_getter is None:
        return {}
    sector_map = sector_getter(list(weights_history.columns))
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


def compute_sector_exposure_over_time(
    weights_history: pd.DataFrame,
    feed: DataFeed | None = None,
) -> dict[str, dict[str, float]]:
    """Portfolio sector weight per rebalance day, for style-drift monitoring -- see
    `analytics/attribution.py::sector_exposure_over_time`. Fetches GICS sectors live from
    Norgate (in-memory only); returns `{}` when the feed cannot provide classifications."""
    if weights_history.empty or feed is None:
        return {}
    getter = getattr(feed, "get_sector_map", None)
    if getter is None:
        return {}
    sector_map = getter(list(weights_history.columns))
    if not sector_map:
        return {}
    return sector_exposure_over_time(weights_history, sector_map)


class LiquidityPoint(BaseModel):
    symbol: str
    weight: float
    days_to_liquidate: float | None


def compute_liquidity(
    weights_history: pd.DataFrame,
    nav: float,
    bars_by_symbol: dict[str, pd.DataFrame],
    participation_rate: float = DEFAULT_PARTICIPATION_RATE,
    adv_window: int = DEFAULT_ADV_WINDOW_DAYS,
) -> list[LiquidityPoint]:
    """Days-to-liquidate for the portfolio's *final* (most recent) weights -- "if I needed to
    exit this book today, how long would it take" is inherently an as-of-now question, not a
    time series like sector exposure. See `analytics/liquidity.py`."""
    if weights_history.empty or nav <= 0:
        return []
    final_weights = weights_history.iloc[-1].to_dict()
    dtl = days_to_liquidate(final_weights, nav, bars_by_symbol, participation_rate, adv_window)
    return [
        LiquidityPoint(symbol=symbol, weight=weight, days_to_liquidate=dtl.get(symbol))
        for symbol, weight in final_weights.items()
        if weight != 0
    ]


class FactorCorrelationPoint(BaseModel):
    date: str
    value: float


class FactorCorrelation(BaseModel):
    symbol: str
    factor_name: str
    correlation: float | None
    rolling_correlation: list[FactorCorrelationPoint]


def compute_factor_correlations(
    feed: DataFeed, net_returns: pd.Series, proxies: dict[str, str] | None = None
) -> list[FactorCorrelation]:
    """Crowding check: correlation of the strategy's realized net returns against a basket of
    factor/style proxy ETFs. See `analytics/crowding.py`."""
    proxies = proxies if proxies is not None else DEFAULT_FACTOR_PROXIES
    results = factor_correlations(feed, net_returns, proxies)
    return [
        FactorCorrelation(
            symbol=r["symbol"],
            factor_name=r["factor_name"],
            correlation=r["correlation"],
            rolling_correlation=[FactorCorrelationPoint(**p) for p in r["rolling_correlation"]],
        )
        for r in results
    ]
