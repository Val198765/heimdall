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
from collections.abc import Callable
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
    # Set only when the leading run of rebalance days at the start of [start, end] came back
    # empty (a warmup/lookback shortfall right at the window's start) and was trimmed off -- see
    # `BacktestEngine.run`'s "trim leading warmup" step. `None` means the series starts exactly
    # at the requested `start`, same as before this existed.
    first_active_date: date | None = None


def _members_on(membership_frame: pd.DataFrame, as_of: pd.Timestamp) -> list[str]:
    """Point-in-time constituents from a pre-loaded date x symbol membership matrix (see
    `get_constituents_frame`) — avoids re-hitting the feed once per trading day."""
    if as_of not in membership_frame.index:
        return []
    row = membership_frame.loc[as_of]
    return [symbol for symbol, is_member in row.items() if is_member == 1]


def universe_data_key(
    universe: list[str] | None, universe_index: str | None, start: date, end: date, lookback_days: int
) -> tuple:
    """The `data_cache` key `BacktestEngine.run` stores its bulk price fetch under for a given
    universe/window -- factored out so a caller that shares a `data_cache` with `run()` (e.g.
    `api/backtest.py` building sector attribution from the same universe right after) can look
    up the already-fetched `bars_by_symbol` itself instead of re-fetching, without having to
    know/duplicate the key format inline (see `ENGINE_ISSUES.md` -- this used to be a real
    redundant full-universe re-fetch)."""
    fetch_start = start - timedelta(days=lookback_days) if lookback_days > 0 else start
    universe_key = universe_index if universe_index is not None else tuple(sorted(universe))
    return ("universe_data", universe_key, fetch_start, end)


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
        data_cache: dict | None = None,
        enforce_membership_eligibility: bool = False,
        progress_cb: Callable[[int, int], None] | None = None,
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

        `data_cache` (optional): a dict the caller owns across multiple `run()` calls that share
        the same universe/benchmark (e.g. several sleeves of the same index — see
        `engine/sleeves.py`). When supplied, the bulk price fetch, membership matrix, and
        benchmark bars are memoized in it keyed by (universe, fetch window), so N sleeves over
        the same universe pay that I/O/reconstruction cost once instead of N times. `None`
        (the default) reproduces exactly today's per-call-fetch behavior.

        `enforce_membership_eligibility=True` (only meaningful with `universe_index`; ignored
        for a fixed `universe`) adds two rules on top of the point-in-time membership filtering
        `universe_index` already does:
          1. A symbol can only be *newly entered* (an existing weight of 0 becoming nonzero, or
             a position flipping sign) while it's an actual current constituent -- it can't be
             bought (or shorted) once it's dropped out of the index.
          2. A symbol that has *already* dropped out of the index but is still held from a prior
             rebalance stays visible in `snapshot.bars` (so the strategy has real data to decide
             what to do with it) and can still be traded, but only in the sell/cover direction --
             its weight is clamped so it can shrink toward 0 but never grow past what was already
             held, and never cross through 0 to the opposite side.
        This models a real index fund's constraint after a reconstitution: you can unwind a
        deleted name at your own pace, you just can't add to it or newly buy it once it's out.
        Default `False` reproduces exactly today's behavior (a departed name simply vanishes
        from the snapshot the same day it leaves, with no such buy/sell asymmetry)."""
        if (universe is None) == (universe_index is None):
            raise ValueError("Provide exactly one of `universe` or `universe_index`.")

        run_start_time = time.perf_counter()

        fetch_start = start - timedelta(days=lookback_days) if lookback_days > 0 else start
        data_key = universe_data_key(universe, universe_index, start, end, lookback_days)
        bench_key = ("benchmark", benchmark_symbol, start, end)

        if data_cache is not None and data_key in data_cache:
            bars_by_symbol, membership_frame = data_cache[data_key]
        else:
            if universe_index is not None:
                roster = self.feed.get_universe_symbols(universe_index)
            else:
                roster = universe
            # Bulk fetch: one call across the whole roster when the feed supports it
            # (DuckDBFeed — one SQL scan) instead of one `get_eod_bars` call (one file
            # open/IPC round-trip) per symbol. See ROADMAP.md section D.
            bars_by_symbol = get_eod_bars_bulk(self.feed, roster, fetch_start, end)
            # Load the full point-in-time membership matrix once (when the feed supports it —
            # DuckDBFeed/CachedFeed) instead of hitting the feed once per trading day, which
            # used to mean re-reading the membership Parquet file from disk on every signal day.
            membership_frame = (
                get_constituents_frame(self.feed, universe_index) if universe_index is not None else None
            )
            if data_cache is not None:
                data_cache[data_key] = (bars_by_symbol, membership_frame)

        if data_cache is not None and bench_key in data_cache:
            benchmark_bars = data_cache[bench_key]
        else:
            benchmark_bars = self.feed.get_eod_bars(benchmark_symbol, start, end)
            if data_cache is not None:
                data_cache[bench_key] = benchmark_bars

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

        # One vectorized searchsorted per symbol instead of one `.loc[:day]` label lookup per
        # symbol per day -- see `precompute_slice_positions` for why this matters at scale.
        slice_positions = precompute_slice_positions(bars_by_symbol, trading_days)

        rebalance_days = _rebalance_signal_days(trading_days[:-2], rebalance_frequency)

        weights_rows: dict[pd.Timestamp, dict[str, float]] = {}
        # Only tracked when eligibility enforcement is on -- the last rebalance's *post-clamp*
        # weights, needed to know how much of a departed name is still held (so its weight can
        # shrink toward 0 but not grow) and to know a symbol was never held at all (so it can't
        # be newly entered once it's out of the index). Left unused (and costing nothing) on the
        # default path, same as every other trading day in between rebalances.
        prev_weights: dict[str, float] = {}

        # Only the strategy call itself is sequential (its signal logic may depend on the
        # unfolding history) -- weights are recorded per rebalance day and every downstream
        # calculation (turnover, leverage, exposure, gross returns) is done afterward as
        # vectorized pandas ops over the full weights matrix, instead of a Python dict-diff
        # and dot-product per trading day (see below).
        total_signal_days = len(trading_days) - 2
        for i, signal_day in enumerate(trading_days[:-2]):
            if progress_cb is not None:
                progress_cb(i, total_signal_days)
            if signal_day in rebalance_days:
                if universe_index is not None:
                    if membership_frame is not None:
                        current_members = _members_on(membership_frame, signal_day)
                    else:
                        current_members = self.feed.get_index_constituents(universe_index, signal_day.date())
                    current_members = [s for s in current_members if s in bars_by_symbol]
                else:
                    current_members = list(bars_by_symbol)

                if enforce_membership_eligibility and universe_index is not None:
                    # Still show the strategy any name it's currently holding, even after that
                    # name has dropped out of the index -- otherwise it has no data to decide
                    # how to unwind a position it can no longer see.
                    held = {s for s, w in prev_weights.items() if w != 0.0}
                    active_symbols = [s for s in dict.fromkeys([*current_members, *held]) if s in bars_by_symbol]
                else:
                    active_symbols = current_members
                snapshot_bars = LazyBars(active_symbols, bars_by_symbol, slice_positions, i)

                snapshot = MarketSnapshot(as_of=signal_day.date(), bars=snapshot_bars)
                weights = strategy.on_rebalance(snapshot)

                if enforce_membership_eligibility and universe_index is not None:
                    current_members_set = set(current_members)
                    clamped = dict(weights)
                    for s, w in weights.items():
                        if s in current_members_set:
                            continue  # current constituents can be freely bought or sold
                        prior = prev_weights.get(s, 0.0)
                        if prior == 0.0:
                            clamped[s] = 0.0  # never held, no longer eligible -> can't newly enter
                        elif prior > 0:
                            clamped[s] = min(max(w, 0.0), prior)  # long-only unwind toward 0
                        else:
                            clamped[s] = max(min(w, 0.0), prior)  # short-only cover toward 0
                    weights = clamped
                    prev_weights = weights

                weights_rows[signal_day] = weights

        if progress_cb is not None:
            progress_cb(total_signal_days, total_signal_days)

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

        # realize_day's row in `period_returns` (a pct_change over the sequential `trading_days`
        # index) is already the execute_day -> realize_day return -- trading_days[i + 1]
        # (execute_day) is realize_day's immediate predecessor, so signal_days[i] pairs with
        # realize_days[i] = trading_days[i + 2] positionally.
        signal_days = trading_days[:-2]
        realize_days = trading_days[2:]

        # Trim the leading run of rebalance days where the strategy returned no real weights at
        # all (a warmup/lookback shortfall right at the start of the window -- e.g. a momentum
        # signal that needs more history than `lookback_days` pre-rolled). Left untrimmed, that
        # stretch shows up as a flat, no-position prefix baked into `portfolio_returns`/`series`
        # and every ex-post metric derived from it (Sharpe etc. diluted by days that were never
        # really "trading"), instead of the series honestly starting when the strategy actually
        # went live. Only the *leading* run is trimmed -- an empty dict returned mid-backtest is
        # a deliberate "go flat" signal (see the fillna(0.0) comment below) and is left as-is.
        first_active_date: date | None = None
        trading_days_for_run = trading_days
        if weights_rows:
            first_active_signal_day = next((d for d, w in weights_rows.items() if w), None)
            if first_active_signal_day is not None and first_active_signal_day != signal_days[0]:
                first_active_date = first_active_signal_day.date()
                trim_idx = signal_days.index(first_active_signal_day)
                signal_days = signal_days[trim_idx:]
                realize_days = realize_days[trim_idx:]
                weights_df = weights_df.loc[weights_df.index >= first_active_signal_day]
                # `run_share_based` (whole_shares mode) walks `trading_days` itself day by day --
                # trim it the same way so its NAV walk starts at the same day, not a flat prefix
                # of `aum` sitting entirely in cash before the first real rebalance.
                trading_days_for_run = trading_days[trim_idx:]

        if not weights_df.empty:
            # A rebalance day's dict is a *complete* specification -- a symbol it omits is an
            # explicit 0 weight that day, not "same as last time" -- so missing columns must be
            # filled with 0 *before* the forward-fill that carries a rebalance's weights forward
            # over the non-rebalance days in between (`weights = prev_weights` in the old loop).
            weights_full = weights_df.fillna(0.0).reindex(signal_days).ffill().fillna(0.0)
        else:
            weights_full = pd.DataFrame(0.0, index=signal_days, columns=[])

        prior_weights = weights_full.shift(1).fillna(0.0)
        turnover_vals = (weights_full - prior_weights).abs().sum(axis=1)
        leverage_vals = weights_full.abs().sum(axis=1)
        long_exposure_vals = weights_full.clip(lower=0.0).sum(axis=1)
        short_exposure_vals = (-weights_full.clip(upper=0.0)).sum(axis=1)

        turnover_by_day = pd.Series(turnover_vals.to_numpy(), index=realize_days)
        leverage_by_day = pd.Series(leverage_vals.to_numpy(), index=realize_days)
        long_exposure_by_day = pd.Series(long_exposure_vals.to_numpy(), index=realize_days)
        short_exposure_by_day = pd.Series(short_exposure_vals.to_numpy(), index=realize_days)

        aligned_returns = period_returns.reindex(index=realize_days, columns=weights_full.columns).fillna(0.0)
        gross_vals = (weights_full.to_numpy() * aligned_returns.to_numpy()).sum(axis=1)
        gross_returns = pd.Series(gross_vals, index=realize_days)

        if whole_shares:
            execute_day_of = {
                trading_days_for_run[i]: trading_days_for_run[i + 1]
                for i in range(len(trading_days_for_run) - 2)
            }
            share_aum = cost_model.aum if cost_model is not None else CostModel().aum
            gross_series, turnover_series, leverage_series = run_share_based(
                weights_df,
                bars_by_symbol,
                trading_days_for_run,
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
            first_active_date=first_active_date,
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

    turnover = turnover.reindex(dates).fillna(0.0)
    long_exposure = long_exposure.reindex(dates).fillna(0.0)
    short_exposure = short_exposure.reindex(dates).fillna(0.0)

    if cm.use_historical_financing_rate:
        base_rate = effective_risk_free_rate(cm.financing_base_rate)
    else:
        base_rate = cm.financing_base_rate
    if isinstance(base_rate, pd.Series):
        base_rate_daily = base_rate.reindex(dates, method="ffill").fillna(cm.financing_base_rate)
    else:
        base_rate_daily = pd.Series(base_rate, index=dates)

    # Every cost term below is proportional to `prev_nav` (turnover/leverage are expressed as
    # fractions of NAV), and `net_r = gross_r - total_cost/prev_nav` divides that `prev_nav`
    # back out -- so the day-by-day NAV recurrence this used to walk in a Python loop is
    # actually not a recurrence at all for `net_returns` itself: every "cost fraction of NAV"
    # term is computable as a single vectorized pandas op with no dependency on the prior day's
    # NAV. Only the *dollar* series (revolver_draw, commission, ...) need `prev_nav`, and those
    # are recovered afterward from `nav.shift(1)` once `nav` itself is known via `cumprod`.
    long_excess = (long_exposure - 1.0).clip(lower=0.0)  # long exposure bought on margin, beyond 1.0x NAV
    short_required = short_exposure * cm.collateral_haircut  # what the lender requires as collateral
    owned_long = long_exposure.clip(upper=1.0)  # unencumbered long exposure -- not itself on margin
    available_collateral = owned_long / cm.collateral_haircut  # symmetric haircut, posted collateral is worth less than face value
    short_shortfall = (short_required - available_collateral).clip(lower=0.0)

    draw_frac = long_excess * cm.collateral_haircut + short_shortfall  # revolver draw / prev_nav
    financing_rate = base_rate_daily + cm.financing_spread

    commission_frac = turnover * (cm.commission_bps / 10_000)
    slippage_frac = turnover * (cm.slippage_bps / 10_000)
    financing_frac = draw_frac * financing_rate / 252
    short_borrow_frac = short_exposure * (cm.short_borrow_bps / 10_000) / 252
    mer_frac = pd.Series(cm.mer_annual / 252, index=dates)

    total_cost_frac = commission_frac + slippage_frac + financing_frac + short_borrow_frac + mer_frac
    net_returns = gross_returns - total_cost_frac

    nav = cm.aum * (1.0 + net_returns).cumprod()
    prev_nav = nav.shift(1).fillna(cm.aum)

    revolver_draw = draw_frac * prev_nav
    commission = commission_frac * prev_nav
    slippage = slippage_frac * prev_nav
    financing = financing_frac * prev_nav
    short_borrow = short_borrow_frac * prev_nav
    mer = mer_frac * prev_nav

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
