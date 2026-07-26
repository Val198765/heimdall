"""Core backtest loop.

Timing model: a strategy computes target weights using data up to and including the close of
day N (`snapshot.as_of == N`). Execution happens at the close/MOC auction of day N+1 — the
position resulting from a day-N signal is therefore only "live" starting day N+1's close, and
its first realized return is the move from day N+1's close to day N+2's close. This two-day
gap (decide on N, trade on N+1, earn return starting N+1->N+2) is a property of EOD-only data,
enforced here so no strategy can accidentally trade on the same bar it just saw.

Cost model: when a `CostModel` is supplied, the engine walks NAV forward day by day, charging
turnover-based trading costs (commission + slippage), financing interest on any gross exposure
beyond 1.0x NAV (collateralized at `collateral_haircut`, drawn from a modeled revolver), and a
daily-accrued management fee (MER). `cost_model=None` (the default) reproduces the exact
pre-cost-model behavior — see `app/analytics/costs.py` for the model itself and the research
behind its defaults.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd

from app.analytics.costs import CostModel
from app.core.risk_free_rates import effective_risk_free_rate
from app.data.feed import DataFeed, get_constituents_frame, get_eod_bars_bulk
from app.engine.share_accounting import run_share_based
from app.engine.strategy import LazyBars, MarketSnapshot, Strategy, precompute_slice_positions


@dataclass
class Fill:
    trade_date: date
    symbol: str
    weight: float
    price: float


@dataclass
class BacktestResult:
    weights_history: pd.DataFrame  # index: signal date, columns: symbols
    portfolio_returns: pd.Series  # gross daily returns of the strategy (alpha layer)
    benchmark_returns: pd.Series  # daily returns of the beta layer
    fills: list[Fill] = field(default_factory=list)
    # Populated only when a CostModel is supplied; otherwise empty/NaN placeholders.
    net_returns: pd.Series = field(default_factory=pd.Series)
    nav: pd.Series = field(default_factory=pd.Series)
    leverage_ratio: pd.Series = field(default_factory=pd.Series)  # long + short gross, as before
    long_exposure: pd.Series = field(default_factory=pd.Series)  # sum of positive weights only
    short_exposure: pd.Series = field(default_factory=pd.Series)  # sum of |negative weights| only
    revolver_draw: pd.Series = field(default_factory=pd.Series)
    turnover: pd.Series = field(default_factory=pd.Series)
    cost_totals: dict | None = None
    # Diagnostics -- see RunDiagnostics in engine/runner.py for the same fields on the
    # code-string entry point (run_strategy_code). Surfaced so a slow or partially-empty run
    # (common with a full-universe daily-rebalance signal like 12-1 momentum) is visible and
    # explainable instead of a silent long wait or a confusing thin result.
    elapsed_seconds: float = 0.0
    empty_weight_days: int = 0
    effective_lookback_days: int = 0


def _members_on(membership_frame: pd.DataFrame, as_of: pd.Timestamp) -> list[str]:
    """Point-in-time constituents from a pre-loaded date x symbol membership matrix (see
    `get_constituents_frame`) — avoids re-hitting the feed once per trading day."""
    if as_of not in membership_frame.index:
        return []
    row = membership_frame.loc[as_of]
    return [symbol for symbol, is_member in row.items() if is_member == 1]


def _rebalance_signal_days(signal_days: list[pd.Timestamp], frequency: str) -> set[pd.Timestamp]:
    """Which of `signal_days` the strategy is actually asked for new weights on -- the rest
    hold the prior rebalance's target weights unchanged (zero turnover, no new cost) rather
    than re-querying the strategy every single trading day regardless of `frequency`. Picks the
    first trading day of each new week/month as the decision day (signal on day N, execute N+1
    per the engine's two-day timing model -- see `BacktestEngine.run`'s docstring)."""
    if frequency == "daily" or not signal_days:
        return set(signal_days)
    if frequency == "weekly":
        period = lambda d: (d.isocalendar()[0], d.isocalendar()[1])
    elif frequency == "monthly":
        period = lambda d: (d.year, d.month)
    else:
        raise ValueError(f"Unknown rebalance_frequency: {frequency!r}")

    rebalance_days = {signal_days[0]}
    for prev_day, day in zip(signal_days, signal_days[1:]):
        if period(day) != period(prev_day):
            rebalance_days.add(day)
    return rebalance_days


class BacktestEngine:
    def __init__(self, feed: DataFeed) -> None:
        self.feed = feed

    def run(
        self,
        strategy: Strategy,
        universe: list[str] | None = None,
        benchmark_symbol: str = "",
        start: date | None = None,
        end: date | None = None,
        *,
        universe_index: str | None = None,
        cost_model: CostModel | None = None,
        whole_shares: bool = False,
        min_cash_pct: float = 0.0,
        max_gross_leverage: float = 1.0,
        rebalance_frequency: str = "daily",
        lookback_days: int = 0,
    ) -> BacktestResult:
        """Runs `strategy` over [start, end], asking it for new weights on each rebalance day
        per `rebalance_frequency` ("daily" | "weekly" | "monthly" -- see
        `_rebalance_signal_days`); on other trading days the prior rebalance's weights carry
        forward unchanged (zero turnover that day).

        Provide exactly one of `universe` (a fixed symbol list) or `universe_index` (a Norgate
        watchlist/index name — the engine loads the full historical roster once, then restricts
        each day's snapshot to that day's actual point-in-time constituents, so the strategy
        never sees a survivorship-biased "today's constituents" list).

        `lookback_days` (calendar days) pre-rolls price data fetched *before* `start` so a
        strategy needing history to compute a signal (e.g. 273 calendar days for a 12-1
        momentum signal) has real bars to read on its very first rebalance day, instead of
        silently seeing an empty/short history. It only widens what `snapshot.bars` can see —
        the actual signal/execution window (`trading_days`, from `benchmark_bars`) and the
        returned `weights_history`/`portfolio_returns` are still exactly [start, end].

        For each rebalance day N (except the last two trading days, which have no N+2 to
        realize a return on):
          1. Build a MarketSnapshot from data up to and including close of N.
          2. Ask the strategy for target weights.
          3. Those weights are treated as executed at the close of N+1, so they earn the
             return from N+1's close to N+2's close, and continue to earn it on every
             subsequent trading day until the next rebalance day.

        `whole_shares=True` switches the return calculation from the default continuous-weight
        multiplier to `share_accounting.run_share_based` — real integer share positions, splits
        adjusting share counts, and dividends collected as cash and redeployed at the *next*
        rebalance rather than reinvested the instant they're paid. `min_cash_pct` (floor
        fraction of NAV held as cash) and `max_gross_leverage` (cap on gross dollar exposure as
        a multiple of NAV, funded by negative/borrowed cash beyond that) only apply in this
        mode — the default mode has no cash account to hold a floor or draw margin against.
        """
        if (universe is None) == (universe_index is None):
            raise ValueError("Provide exactly one of `universe` or `universe_index`.")

        run_start_time = time.perf_counter()

        if universe_index is not None:
            roster = self.feed.get_universe_symbols(universe_index)
        else:
            roster = universe
        # Bulk fetch: one call across the whole roster when the feed supports it (DuckDBFeed —
        # one SQL scan) instead of one `get_eod_bars` call (one file open/IPC round-trip) per
        # symbol. See ROADMAP.md section D.
        fetch_start = start - timedelta(days=lookback_days) if lookback_days > 0 else start
        bars_by_symbol = get_eod_bars_bulk(self.feed, roster, fetch_start, end)
        benchmark_bars = self.feed.get_eod_bars(benchmark_symbol, start, end)

        trading_days = sorted(benchmark_bars.index)
        if len(trading_days) < 3:
            raise ValueError("Not enough trading days in range to run a backtest.")

        # Precompute a wide close-price frame once, so the day-return accrual below is a
        # vectorized pandas op per day instead of a Python-level scalar `.loc` lookup per
        # symbol per day (O(days x symbols) Python -> O(days) pandas).
        close_df = pd.DataFrame(
            {s: df["close"] for s, df in bars_by_symbol.items() if df is not None and not df.empty}
        ).reindex(trading_days)
        dividend_df = pd.DataFrame(
            {
                s: (df["dividend"] if "dividend" in df.columns else pd.Series(0.0, index=df.index))
                for s, df in bars_by_symbol.items()
                if df is not None and not df.empty
            }
        ).reindex(trading_days).fillna(0.0)
        # `close` is CAPITAL-adjusted (splits folded in, dividends NOT reinvested into it — see
        # app/data/norgate_feed.py) so a plain pct_change would silently drop dividend income.
        # Total return per day = (price change + any cash dividend paid that day) / prior close.
        period_returns = (close_df.diff() + dividend_df) / close_df.shift(1)

        # Load the full point-in-time membership matrix once (when the feed supports it —
        # DuckDBFeed/CachedFeed) instead of hitting the feed once per trading day, which used
        # to mean re-reading the membership Parquet file from disk on every single signal day.
        membership_frame = (
            get_constituents_frame(self.feed, universe_index) if universe_index is not None else None
        )

        # One vectorized searchsorted per symbol instead of one `.loc[:day]` label lookup per
        # symbol per day -- see `precompute_slice_positions` for why this matters at scale.
        slice_positions = precompute_slice_positions(bars_by_symbol, trading_days)

        rebalance_days = _rebalance_signal_days(trading_days[:-2], rebalance_frequency)

        weights_rows: dict[pd.Timestamp, dict[str, float]] = {}
        gross_returns: dict[pd.Timestamp, float] = {}
        turnover_by_day: dict[pd.Timestamp, float] = {}
        leverage_by_day: dict[pd.Timestamp, float] = {}
        long_exposure_by_day: dict[pd.Timestamp, float] = {}
        short_exposure_by_day: dict[pd.Timestamp, float] = {}

        prev_weights: dict[str, float] = {}
        for i, signal_day in enumerate(trading_days[:-2]):
            # realize_day's row in `period_returns` (a pct_change over the sequential
            # `trading_days` index) is already the execute_day -> realize_day return —
            # trading_days[i + 1] (execute_day) is realize_day's immediate predecessor.
            realize_day = trading_days[i + 2]

            if signal_day in rebalance_days:
                if universe_index is not None:
                    if membership_frame is not None:
                        active_symbols = _members_on(membership_frame, signal_day)
                    else:
                        active_symbols = self.feed.get_index_constituents(universe_index, signal_day.date())
                    active_symbols = [s for s in active_symbols if s in bars_by_symbol]
                else:
                    active_symbols = list(bars_by_symbol)
                snapshot_bars = LazyBars(active_symbols, bars_by_symbol, slice_positions, i)

                snapshot = MarketSnapshot(as_of=signal_day.date(), bars=snapshot_bars)
                weights = strategy.on_rebalance(snapshot)
                weights_rows[signal_day] = weights
            else:
                weights = prev_weights  # hold the prior rebalance's target weights unchanged

            all_symbols = set(weights) | set(prev_weights)
            turnover_by_day[realize_day] = sum(
                abs(weights.get(s, 0.0) - prev_weights.get(s, 0.0)) for s in all_symbols
            )
            leverage_by_day[realize_day] = sum(abs(w) for w in weights.values())
            long_exposure_by_day[realize_day] = sum(w for w in weights.values() if w > 0)
            short_exposure_by_day[realize_day] = sum(-w for w in weights.values() if w < 0)
            prev_weights = weights

            if weights and realize_day in period_returns.index:
                weight_series = pd.Series(weights, dtype=float)
                symbol_returns = period_returns.loc[realize_day].reindex(weight_series.index)
                day_return = float((weight_series * symbol_returns).fillna(0.0).sum())
            else:
                day_return = 0.0

            gross_returns[realize_day] = day_return

        empty_weight_days = sum(1 for w in weights_rows.values() if not w)
        if weights_rows and empty_weight_days == len(weights_rows):
            raise ValueError(
                "Strategy returned empty weights on every rebalance day. This usually means "
                "the strategy needs more history than is available at the start of the "
                "backtest window (e.g. a 12-month momentum signal run over a 3-month window) — "
                "try a `lookback_days` buffer, a later `start` date, or declare "
                "`WARMUP_DAYS = <int>` in the strategy code itself so this is pre-rolled "
                "automatically next time."
            )

        weights_df = pd.DataFrame(weights_rows).T

        if whole_shares:
            execute_day_of = {
                trading_days[i]: trading_days[i + 1] for i in range(len(trading_days) - 2)
            }
            share_aum = cost_model.aum if cost_model is not None else CostModel().aum
            gross_series, turnover_series, leverage_series = run_share_based(
                weights_df,
                bars_by_symbol,
                trading_days,
                execute_day_of,
                aum=share_aum,
                min_cash_pct=min_cash_pct,
                max_gross_leverage=max_gross_leverage,
            )
            # `run_share_based` doesn't yet track long/short exposure separately (real
            # short-share mechanics -- borrowed share counts, buy-to-cover -- are a bigger lift
            # than this pass covers) -- treat all exposure as long, same as before this feature
            # existed, rather than silently mis-costing short collateral in whole-share mode.
            long_exposure_series = leverage_series
            short_exposure_series = pd.Series(0.0, index=leverage_series.index)
        else:
            gross_series = pd.Series(gross_returns).sort_index()
            turnover_series = pd.Series(turnover_by_day).sort_index()
            leverage_series = pd.Series(leverage_by_day).sort_index()
            long_exposure_series = pd.Series(long_exposure_by_day).sort_index()
            short_exposure_series = pd.Series(short_exposure_by_day).sort_index()

        benchmark_dividend = (
            benchmark_bars["dividend"] if "dividend" in benchmark_bars.columns else 0.0
        )
        benchmark_returns = (
            ((benchmark_bars["close"].diff() + benchmark_dividend) / benchmark_bars["close"].shift(1))
            .reindex(gross_series.index)
            .sort_index()
        )

        diagnostics_kwargs = dict(
            elapsed_seconds=time.perf_counter() - run_start_time,
            empty_weight_days=empty_weight_days,
            effective_lookback_days=lookback_days,
        )

        if cost_model is None:
            return BacktestResult(
                weights_history=weights_df,
                portfolio_returns=gross_series,
                benchmark_returns=benchmark_returns,
                turnover=turnover_series,
                leverage_ratio=leverage_series,
                long_exposure=long_exposure_series,
                short_exposure=short_exposure_series,
                **diagnostics_kwargs,
            )

        net_returns, nav, revolver_draw, cost_totals = apply_cost_model(
            gross_series, turnover_series, leverage_series, cost_model,
            long_exposure=long_exposure_series, short_exposure=short_exposure_series,
        )

        return BacktestResult(
            weights_history=weights_df,
            portfolio_returns=gross_series,
            benchmark_returns=benchmark_returns,
            net_returns=net_returns,
            nav=nav,
            leverage_ratio=leverage_series,
            long_exposure=long_exposure_series,
            short_exposure=short_exposure_series,
            revolver_draw=revolver_draw,
            turnover=turnover_series,
            cost_totals=cost_totals,
            **diagnostics_kwargs,
        )


def apply_cost_model(
    gross_returns: pd.Series,
    turnover: pd.Series,
    leverage: pd.Series,
    cm: CostModel,
    *,
    long_exposure: pd.Series | None = None,
    short_exposure: pd.Series | None = None,
) -> tuple[pd.Series, pd.Series, pd.Series, dict]:
    """Walks NAV forward day by day, charging trading costs, financing interest on any
    long exposure bought on margin beyond 1.0x, short-sale collateral financing, a stock-borrow
    fee on short exposure, and a daily MER accrual.

    Public (not engine-private) because the portfolio-blend and optimizer endpoints apply
    this same NAV walk to a *blended* multi-sleeve return/turnover/leverage series, not just
    a single BacktestEngine.run() result — see app/engine/sleeves.py.

    `long_exposure`/`short_exposure` (gross weight sums, not dollars) split what `leverage`
    used to lump together as one blended gross number. When omitted (back-compat for a caller
    that hasn't been updated, or the whole-share accounting path which doesn't track short
    exposure separately yet), all of `leverage` is treated as long and short is zero —
    identical to this function's behavior before short-sale collateral existed.

    Short-sale collateral mechanics (see the CostModel module docstring for the full research
    citations): a short position requires posting `collateral_haircut` x its market value as
    collateral. That's funded first from this fund's own *unencumbered* long exposure (the
    portion actually owned outright, i.e. up to 1.0x NAV — long exposure bought on margin can't
    also serve as someone else's collateral), itself discounted by the same haircut
    symmetrically, and only the residual shortfall draws the revolver at the same financing
    rate as long-side margin — so running short without enough collateral on hand costs exactly
    as much as running long on margin without enough cash. A separate stock-borrow fee
    (`short_borrow_bps`) accrues on short exposure regardless of collateral adequacy — that's
    the lender's fee for the loan of the shares themselves, not a financing cost.

    The financing base rate uses the historical daily FRED series (TB3MS/DFF, see
    `app/core/risk_free_rates.py`) when it's been synced, reindexed/forward-filled onto
    `gross_returns.index` exactly like the Sharpe/Sortino risk-free rate — so leverage drawn
    in, say, 2008's near-zero-rate regime isn't charged the same financing rate as leverage
    drawn in 2023's 5%+ regime. Falls back to the flat `cm.financing_base_rate` when unsynced."""

    dates = gross_returns.index
    if long_exposure is None:
        long_exposure = leverage
    if short_exposure is None:
        short_exposure = pd.Series(0.0, index=dates)

    net_returns = pd.Series(index=dates, dtype=float)
    nav = pd.Series(index=dates, dtype=float)
    revolver_draw = pd.Series(index=dates, dtype=float)
    commission = pd.Series(index=dates, dtype=float)
    slippage = pd.Series(index=dates, dtype=float)
    financing = pd.Series(index=dates, dtype=float)
    short_borrow = pd.Series(index=dates, dtype=float)
    mer = pd.Series(index=dates, dtype=float)

    if cm.use_historical_financing_rate:
        base_rate = effective_risk_free_rate(cm.financing_base_rate)
    else:
        base_rate = cm.financing_base_rate
    if isinstance(base_rate, pd.Series):
        base_rate_daily = base_rate.reindex(dates, method="ffill").fillna(cm.financing_base_rate)
    else:
        base_rate_daily = pd.Series(base_rate, index=dates)

    prev_nav = cm.aum
    for d in dates:
        turnover_t = turnover.loc[d]
        long_t = long_exposure.loc[d]
        short_t = short_exposure.loc[d]

        long_excess_t = max(0.0, long_t - 1.0)  # long exposure bought on margin, beyond 1.0x NAV
        short_required_t = short_t * cm.collateral_haircut  # what the lender requires as collateral
        owned_long_t = min(long_t, 1.0)  # unencumbered long exposure -- not itself on margin
        available_collateral_t = owned_long_t / cm.collateral_haircut  # symmetric haircut, posted collateral is worth less than face value
        short_shortfall_t = max(0.0, short_required_t - available_collateral_t)

        commission_d = turnover_t * prev_nav * (cm.commission_bps / 10_000)
        slippage_d = turnover_t * prev_nav * (cm.slippage_bps / 10_000)
        draw_d = (long_excess_t * cm.collateral_haircut + short_shortfall_t) * prev_nav
        financing_rate_t = base_rate_daily.loc[d] + cm.financing_spread
        financing_d = draw_d * financing_rate_t / 252
        short_borrow_d = short_t * prev_nav * (cm.short_borrow_bps / 10_000) / 252
        mer_d = prev_nav * cm.mer_annual / 252

        total_cost = commission_d + slippage_d + financing_d + short_borrow_d + mer_d
        net_r = gross_returns.loc[d] - total_cost / prev_nav
        new_nav = prev_nav * (1 + net_r)

        net_returns.loc[d] = net_r
        nav.loc[d] = new_nav
        revolver_draw.loc[d] = draw_d
        commission.loc[d] = commission_d
        slippage.loc[d] = slippage_d
        financing.loc[d] = financing_d
        short_borrow.loc[d] = short_borrow_d
        mer.loc[d] = mer_d

        prev_nav = new_nav

    n_years = max(len(dates) / 252, 1e-9)
    avg_nav = nav.mean() if len(nav) else cm.aum

    total_commission = float(commission.sum())
    total_slippage = float(slippage.sum())
    total_financing = float(financing.sum())
    total_short_borrow = float(short_borrow.sum())
    total_mer = float(mer.sum())

    trading_expense_ratio = (total_commission + total_slippage) / avg_nav / n_years
    financing_expense_ratio = total_financing / avg_nav / n_years
    short_borrow_expense_ratio = total_short_borrow / avg_nav / n_years
    mer_realized_annualized = total_mer / avg_nav / n_years

    cost_totals = {
        "total_commission": total_commission,
        "total_slippage": total_slippage,
        "total_financing": total_financing,
        "total_short_borrow": total_short_borrow,
        "total_mer": total_mer,
        "trading_expense_ratio_annualized": trading_expense_ratio,
        "financing_expense_ratio_annualized": financing_expense_ratio,
        "short_borrow_expense_ratio_annualized": short_borrow_expense_ratio,
        "mer_realized_annualized": mer_realized_annualized,
        "total_expense_ratio_annualized": (
            trading_expense_ratio
            + financing_expense_ratio
            + short_borrow_expense_ratio
            + mer_realized_annualized
        ),
    }

    return net_returns, nav, revolver_draw, cost_totals
