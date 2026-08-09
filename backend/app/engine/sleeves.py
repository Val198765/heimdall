"""Shared helper: run each of several strategy "sleeves" through the backtest engine and
collect their full results. Used by both the portfolio blend endpoint and the optimizer, so a
sleeve's returns/turnover/leverage are computed identically in both places."""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date

import pandas as pd

from app.analytics.taxes import TaxModel
from app.data.feed import DataFeed
from app.engine.backtest import BacktestEngine, BacktestResult, universe_data_key
from app.engine.runner import CodeStrategy, StrategyRunError, compile_on_rebalance


class SleeveSpec:
    """Exactly one of `symbols`/`universe_index` should be set — a fixed symbol list, or a
    dynamic point-in-time index universe (see BacktestEngine.run)."""

    def __init__(
        self,
        name: str,
        code: str,
        symbols: list[str] | None = None,
        universe_index: str | None = None,
        lookback_days: int = 0,
        enforce_membership_eligibility: bool = False,
        allow_revolver: bool = True,
    ) -> None:
        self.name = name
        self.code = code
        self.symbols = symbols
        self.universe_index = universe_index
        self.lookback_days = lookback_days
        self.enforce_membership_eligibility = enforce_membership_eligibility
        # Sleeve-level opt-in for the fund's revolver -- only takes effect when the fund-level
        # `CostModel.allow_revolver` is also True; a fund-level `False` always overrides this
        # regardless of what any sleeve sets. See `blend_sleeve_margin_ledgers`.
        self.allow_revolver = allow_revolver


def _run_one_sleeve_in_process(
    args: tuple[str, str, list[str] | None, str | None, int, bool, str, date, date, str, bool, TaxModel | None, float | None],
) -> tuple[str, BacktestResult, pd.Series, object, object, tuple, tuple]:
    """Top-level (picklable-by-reference) worker for the parallel path below. Runs in a fresh
    process, so it imports its own `default_feed` rather than receiving the caller's `feed`
    object -- a live `DuckDBFeed` holds an unpicklable `duckdb` connection, which is exactly why
    this only ever runs against the well-known `default_feed` singleton (see
    `compute_sleeve_returns`'s `parallel` docstring), never an arbitrary injected feed."""
    (
        name, code, symbols, universe_index, lookback_days, enforce_membership_eligibility,
        benchmark_symbol, start, end, rebalance_frequency, whole_shares, tax_model, share_aum,
    ) = args
    from app.data.default_feed import default_feed  # fresh DuckDB connection for this process

    on_rebalance, code_warmup_days, code_rebalance_frequency, _param_grid, _code_margin_mode = (
        compile_on_rebalance(code)
    )
    strategy = CodeStrategy(on_rebalance)
    engine = BacktestEngine(default_feed)
    effective_lookback = max(lookback_days, code_warmup_days)
    local_cache: dict = {}
    result = engine.run(
        strategy,
        universe=symbols,
        benchmark_symbol=benchmark_symbol,
        start=start,
        end=end,
        universe_index=universe_index,
        rebalance_frequency=code_rebalance_frequency or rebalance_frequency,
        lookback_days=effective_lookback,
        data_cache=local_cache,
        enforce_membership_eligibility=enforce_membership_eligibility,
        whole_shares=whole_shares,
        tax_model=tax_model,
        share_aum=share_aum,
    )
    data_key = universe_data_key(symbols, universe_index, start, end, effective_lookback)
    bench_key = ("benchmark", benchmark_symbol, start, end)
    return (
        name, result, result.benchmark_returns,
        local_cache.get(data_key), local_cache.get(bench_key), data_key, bench_key,
    )


def _compute_sleeve_returns_parallel(
    sleeves: list[SleeveSpec],
    benchmark_symbol: str,
    start: date,
    end: date,
    rebalance_frequency: str,
    progress_cb: Callable[[int, int], None] | None,
    data_cache: dict,
    whole_shares: bool = False,
    tax_model: TaxModel | None = None,
    sleeve_aums: dict[str, float] | None = None,
) -> tuple[dict[str, BacktestResult], pd.Series]:
    args_list = [
        (
            s.name, s.code, s.symbols, s.universe_index, s.lookback_days,
            s.enforce_membership_eligibility, benchmark_symbol, start, end, rebalance_frequency,
            whole_shares, tax_model,
            sleeve_aums.get(s.name) if sleeve_aums else None,
        )
        for s in sleeves
    ]
    raw_results: dict[str, BacktestResult] = {}
    benchmark_returns: pd.Series | None = None
    total = len(sleeves)
    completed = 0
    max_workers = min(len(sleeves), os.cpu_count() or len(sleeves))

    with ProcessPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(_run_one_sleeve_in_process, args): args[0] for args in args_list}
        for future in as_completed(futures):
            name = futures[future]
            try:
                sleeve_name, result, bench_returns, bars_entry, bench_entry, data_key, bench_key = (
                    future.result()
                )
            except StrategyRunError as exc:
                raise StrategyRunError(f"[{name}] {exc}") from exc
            except Exception as exc:
                raise StrategyRunError(f"[{name}] {exc}") from exc

            raw_results[sleeve_name] = result
            if benchmark_returns is None:
                benchmark_returns = bench_returns
            if bars_entry is not None:
                data_cache.setdefault(data_key, bars_entry)
            if bench_entry is not None:
                data_cache.setdefault(bench_key, bench_entry)
            completed += 1
            if progress_cb is not None:
                progress_cb(completed, total)

    assert benchmark_returns is not None
    # Preserve the caller's sleeve order rather than completion order, for readability/diffing.
    sleeve_results = {s.name: raw_results[s.name] for s in sleeves}
    return sleeve_results, benchmark_returns


def compute_sleeve_returns(
    sleeves: list[SleeveSpec],
    benchmark_symbol: str,
    start: date,
    end: date,
    feed: DataFeed,
    rebalance_frequency: str = "daily",
    progress_cb: Callable[[int, int], None] | None = None,
    data_cache: dict | None = None,
    parallel: bool = False,
    whole_shares: bool = False,
    tax_model: TaxModel | None = None,
    sleeve_aums: dict[str, float] | None = None,
    allow_parallel: bool = True,
) -> tuple[dict[str, BacktestResult], pd.Series]:
    """Returns ({sleeve_name: BacktestResult}, benchmark_daily_returns), all aligned to the
    same date index. Each sleeve is run gross of costs — the caller applies the cost model
    once at the blended portfolio level (a fund has one MER and one financing line, not one
    per sleeve). Raises StrategyRunError (with the offending sleeve's name prefixed) on a bad
    strategy or missing data.

    `whole_shares`/`tax_model` (both default off, same as `BacktestEngine.run` itself): applied
    identically to every sleeve so the fund-level caller can aggregate each sleeve's own
    `result.realized_gains`/`result.tax_summary` afterward -- see
    `api/portfolio.py`/`api/risk.py`'s tax-summary aggregation.

    `sleeve_aums` (optional): `{sleeve_name: capital}` -- each sleeve's whole-share walk then
    runs at its own allocated capital instead of every sleeve defaulting to `CostModel().aum`
    ($10M). Without it (or for a sleeve missing from the dict), the engine's default applies.
    The fund-level caller computes these as `abs(sleeve_weight) * fund_aum` -- the same capital
    slice `blend_sleeve_margin_ledgers` already uses -- so whole-share tax dollar figures are
    anchored to the capital each sleeve actually trades.

    `progress_cb(completed, total)`, when supplied, is called once per sleeve as it finishes --
    coarser granularity than the per-day progress the engine itself reports during a single
    backtest.

    `data_cache` (optional): pass a dict in to have every sleeve's bulk price fetch/membership
    matrix recorded into it (same shape `BacktestEngine.run` itself uses) and left there after
    this returns -- lets a caller that needs the raw price/dividend bars afterward (e.g. the
    report/export endpoints, which need `weights_history` and per-symbol dividends beyond what
    the sleeve returns alone carry) read them back out without a second fetch. `None` (the
    default) uses a private dict scoped to this call, same as before this parameter existed.

    Every multi-sleeve blend against the real feed runs each sleeve in its own OS process via
    `ProcessPoolExecutor` (unconditionally -- the `parallel` argument is accepted for backward
    compatibility but no longer changes this) instead of the sequential loop below -- see
    ENGINE_ISSUES.md §3/§8/§11 for the measurements behind this. Threading gave no real speedup
    (the per-day strategy loop is GIL-bound Python, and losing the shared `data_cache` outweighed
    whatever numpy-release speedup threading did offer); multiprocessing genuinely parallelizes
    that CPU-bound loop and measured ~2x wall-clock on a real 5-sleeve S&P 100 blend, at the cost
    of every worker re-fetching its own bulk price data (no cross-process `data_cache` sharing)
    and the fixed cost of spawning a process per sleeve -- worth it unconditionally in practice,
    since even a 2-sleeve blend's spawn cost is small next to a real backtest's own runtime.

    Only takes effect when `feed is app.data.default_feed.default_feed` -- a worker process
    cannot receive an arbitrary caller-supplied feed (a live `DuckDBFeed` holds an unpicklable
    `duckdb` connection), so it always reconstructs the real default feed itself in-process
    instead; any other feed (e.g. tests' `FakeFeed`) silently falls back to the sequential path
    below rather than raising, so callers don't need to special-case tests.

    `allow_parallel=False` is a hard override past all of the above -- for a caller running
    inside a process that also holds a live `ib_async.IB()` connection (`app/live/`), which
    keeps its own asyncio event loop and open socket alive in the background. `ProcessPoolExecutor`
    forks on Linux, and forking a process while that connection/event loop is live is a known-
    dangerous combination (the child inherits a half-copied, unusable version of it) -- confirmed
    the hard way: `/api/live/portfolios/{id}/preview` raised `SystemExit` from inside a worker
    process the one time this wasn't set, for a portfolio with 2+ sleeves. `app/live/
    target_weights.py::compute_live_target_weights` sets this; no other caller should need to."""
    from app.data.default_feed import default_feed as _default_feed

    if data_cache is None:
        data_cache = {}

    if allow_parallel and len(sleeves) > 1 and feed is _default_feed:
        return _compute_sleeve_returns_parallel(
            sleeves, benchmark_symbol, start, end, rebalance_frequency, progress_cb, data_cache,
            whole_shares=whole_shares, tax_model=tax_model, sleeve_aums=sleeve_aums,
        )

    engine = BacktestEngine(feed)
    sleeve_results: dict[str, BacktestResult] = {}
    benchmark_returns: pd.Series | None = None
    # Shared across every sleeve in this call -- sleeves on the same universe/benchmark/window
    # (common: several signals over the same index) reuse one bulk price fetch and membership
    # matrix instead of each sleeve independently refetching and rebuilding them.
    total = len(sleeves)
    for i, sleeve in enumerate(sleeves):
        try:
            on_rebalance, code_warmup_days, code_rebalance_frequency, _param_grid, _code_margin_mode = (
                compile_on_rebalance(sleeve.code)
            )
            strategy = CodeStrategy(on_rebalance)
            result = engine.run(
                strategy,
                universe=sleeve.symbols,
                benchmark_symbol=benchmark_symbol,
                start=start,
                end=end,
                universe_index=sleeve.universe_index,
                # Each sleeve's own `REBALANCE_FREQUENCY` declaration (if any) wins over the
                # caller's default -- lets sleeves with different natural cadences (e.g. a
                # monthly 12-1 momentum sleeve blended with a daily reversal sleeve) each run at
                # their own pace within one blend, see `compile_on_rebalance`.
                rebalance_frequency=code_rebalance_frequency or rebalance_frequency,
                lookback_days=max(sleeve.lookback_days, code_warmup_days),
                data_cache=data_cache,
                enforce_membership_eligibility=sleeve.enforce_membership_eligibility,
                whole_shares=whole_shares,
                tax_model=tax_model,
                share_aum=(sleeve_aums.get(sleeve.name) if sleeve_aums else None),
            )
        except StrategyRunError as exc:
            raise StrategyRunError(f"[{sleeve.name}] {exc}") from exc
        except Exception as exc:
            raise StrategyRunError(f"[{sleeve.name}] {exc}") from exc

        sleeve_results[sleeve.name] = result
        if benchmark_returns is None:
            benchmark_returns = result.benchmark_returns
        if progress_cb is not None:
            progress_cb(i + 1, total)

    assert benchmark_returns is not None
    return sleeve_results, benchmark_returns


def sleeve_returns_frame(sleeve_results: dict[str, BacktestResult]) -> pd.DataFrame:
    """Gross daily returns per sleeve, aligned into one DataFrame (missing days -> 0)."""
    return pd.DataFrame({name: r.portfolio_returns for name, r in sleeve_results.items()}).fillna(0)


def merged_bars_by_symbol(data_cache: dict) -> dict[str, pd.DataFrame]:
    """Flattens every sleeve's bulk-fetched `bars_by_symbol` (see `universe_data_key`) out of a
    `data_cache` populated by `compute_sleeve_returns` into one combined `{symbol: bars}` dict --
    used by the report/export endpoints, which need per-symbol price/dividend data across every
    sleeve in the blend, not just one. A symbol fetched by more than one sleeve (e.g. two
    sleeves over overlapping universes) has identical bars either way, so last-write-wins is
    fine."""
    combined: dict[str, pd.DataFrame] = {}
    for key, value in data_cache.items():
        if key[0] == "universe_data":
            bars_by_symbol, _membership_frame = value
            combined.update(bars_by_symbol)
    return combined


def blended_weights_history(
    sleeve_results: dict[str, BacktestResult], weights: pd.Series
) -> pd.DataFrame:
    """Per-symbol portfolio weight over time for the *blend* -- each sleeve's own
    `weights_history` scaled by its capital weight, summed across sleeves (a symbol held by more
    than one sleeve gets its exposures added together, same as the fund's real net position
    would be). Used for the report/export endpoints' holdings/contribution/liquidity tables,
    which need one combined weights table rather than N separate per-sleeve ones."""
    scaled_frames = []
    for name, result in sleeve_results.items():
        w = float(weights.get(name, 0.0))
        if w == 0.0 or result.weights_history.empty:
            continue
        scaled_frames.append(result.weights_history.fillna(0.0) * w)
    if not scaled_frames:
        return pd.DataFrame()
    combined_index = sorted(set().union(*(f.index for f in scaled_frames)))
    combined_columns = sorted(set().union(*(f.columns for f in scaled_frames)))
    total = pd.DataFrame(0.0, index=combined_index, columns=combined_columns)
    for frame in scaled_frames:
        total = total.add(frame.reindex(index=combined_index, columns=combined_columns, fill_value=0.0), fill_value=0.0)
    return total


def blend_sleeves(
    sleeve_results: dict[str, BacktestResult], weights: pd.Series
) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series, pd.Series]:
    """Combines each sleeve's gross returns, turnover, leverage, and long/short exposure into
    one blended series, weighted by capital allocation. Turnover/leverage use `abs(weight)` —
    a short allocation to a sleeve still consumes capital and trades, so it still contributes
    to the fund's overall turnover and gross exposure.

    Long/short exposure needs the *sign* of the sleeve weight, not just its magnitude: a
    negative weight (shorting an entire sleeve) flips that sleeve's own longs into fund-level
    shorts and vice versa -- e.g. weight -0.2 on a sleeve that's 100% long AAPL contributes a
    0.2x *short* AAPL position to the fund, not a long one. Returns
    `(returns, turnover, leverage, long_exposure, short_exposure)`; the last two are what
    `apply_cost_model` needs for short-sale collateral financing (see its docstring).

    The blended series are what the cost model (MER, financing, short borrow, trading costs)
    is applied to — once, at the fund level, not per sleeve."""

    returns_frame = sleeve_returns_frame(sleeve_results)
    turnover_frame = pd.DataFrame({name: r.turnover for name, r in sleeve_results.items()}).fillna(0)
    leverage_frame = pd.DataFrame({name: r.leverage_ratio for name, r in sleeve_results.items()}).fillna(0)
    long_frame = pd.DataFrame({name: r.long_exposure for name, r in sleeve_results.items()}).fillna(0)
    short_frame = pd.DataFrame({name: r.short_exposure for name, r in sleeve_results.items()}).fillna(0)

    w = weights.reindex(returns_frame.columns).fillna(0)
    blended_returns = (returns_frame * w).sum(axis=1)
    blended_turnover = (turnover_frame * w.abs()).sum(axis=1)
    blended_leverage = (leverage_frame * w.abs()).sum(axis=1)

    pos_w = w.clip(lower=0)
    neg_w = (-w).clip(lower=0)
    blended_long = (long_frame * pos_w).sum(axis=1) + (short_frame * neg_w).sum(axis=1)
    blended_short = (short_frame * pos_w).sum(axis=1) + (long_frame * neg_w).sum(axis=1)

    return blended_returns, blended_turnover, blended_leverage, blended_long, blended_short


def blend_sleeve_margin_ledgers(
    sleeve_results: dict[str, "BacktestResult"],
    weights: pd.Series,
    sleeve_allow_revolver: dict[str, bool],
    cost_model,
    min_cash_pct: float = 0.0,
) -> tuple[pd.Series, pd.Series, pd.Series, pd.DataFrame, list[dict]]:
    """`margin_mode="reg_t"`'s per-sleeve equivalent of `blend_sleeves`: each sleeve is walked
    through its own margin ledger (`engine/margin_ledger.py`) using its own capital slice
    (`abs(weight) * cost_model.aum`) and its own effective revolver eligibility
    (`cost_model.allow_revolver AND sleeve_allow_revolver[name]` -- fund-level `False` always
    wins), *before* being summed into one blended book -- so a sleeve that isn't allowed to use
    the revolver gets liquidated on its own overage even if other sleeves in the blend have
    revolver headroom.

    This is deliberately a "separately-margined sub-account per sleeve" model (common in real
    multi-strategy funds with per-PM books), not a single pooled-collateral solve across every
    sleeve at once -- the latter would need to arbitrate whose exposure gets cut first when only
    part of the book is revolver-eligible, a policy choice this doesn't make.

    Returns `(blended_effective_gross_returns, blended_effective_long, blended_effective_short,
    ledger, events)`. `blended_effective_gross_returns` is pre-cost (liquidation-scaled gross
    return only) -- the caller still applies `apply_cost_model`'s ordinary "institutional"-style
    commission/slippage/MER/short-borrow tail once at the fund level on top of these, exactly as
    `blend_sleeves` + `apply_cost_model` already do; only the financing/revolver/liquidation
    piece is computed per sleeve here. `ledger` and `events` are already summed/pooled across
    sleeves."""
    from app.engine.margin_ledger import compute_margin_ledger

    index = sleeve_returns_frame(sleeve_results).index
    blended_returns = pd.Series(0.0, index=index)
    blended_long = pd.Series(0.0, index=index)
    blended_short = pd.Series(0.0, index=index)
    ledger_columns = [
        "long_mv", "short_mv", "short_collateral", "margin_debit_balance",
        "revolver_balance", "free_cash", "interest_accrued",
        "escrowed_short_proceeds", "initial_margin_required",
        "maintenance_margin_required", "buying_power", "nav",
    ]
    ledger_total = pd.DataFrame(0.0, index=index, columns=ledger_columns)
    events: list[dict] = []

    for name, result in sleeve_results.items():
        w = float(weights.get(name, 0.0))
        sleeve_aum = abs(w) * cost_model.aum
        if sleeve_aum <= 0:
            continue
        effective_allow_revolver = cost_model.allow_revolver and sleeve_allow_revolver.get(name, True)
        ledger_result = compute_margin_ledger(
            result.portfolio_returns.reindex(index).fillna(0.0),
            pd.Series(0.0, index=index),  # trading costs (commission/slippage) stay pooled at fund level
            result.long_exposure.reindex(index).fillna(0.0),
            result.short_exposure.reindex(index).fillna(0.0),
            cost_model, allow_revolver=effective_allow_revolver, min_cash_pct=min_cash_pct,
            aum=sleeve_aum,
        )
        sign_positive = w >= 0
        eff_long = ledger_result.effective_long_exposure
        eff_short = ledger_result.effective_short_exposure
        # A negative sleeve weight flips this sleeve's own longs into fund-level shorts and vice
        # versa -- same sign convention `blend_sleeves` uses.
        contrib_long = eff_long if sign_positive else eff_short
        contrib_short = eff_short if sign_positive else eff_long
        blended_long = blended_long.add(contrib_long * abs(w), fill_value=0.0)
        blended_short = blended_short.add(contrib_short * abs(w), fill_value=0.0)
        blended_returns = blended_returns.add(
            ledger_result.effective_gross_returns * w, fill_value=0.0
        )

        for col in ledger_columns:
            ledger_total[col] = ledger_total[col].add(ledger_result.ledger[col], fill_value=0.0)
        for event in ledger_result.events:
            events.append({**event, "sleeve": name})

    return blended_returns, blended_long, blended_short, ledger_total, events


def apply_pooled_costs_to_blended_ledger(
    blended_gross: pd.Series,
    blended_turnover: pd.Series,
    blended_long: pd.Series,
    blended_short: pd.Series,
    margin_ledger_df: pd.DataFrame,
    margin_events: list[dict],
    cost_model,
    short_borrow_bps_series: pd.Series | None = None,
) -> tuple[pd.Series, pd.Series, dict]:
    """Finishes a `margin_mode="reg_t"` sleeve blend after `blend_sleeve_margin_ledgers`: applies
    the fund's pooled commission/slippage/MER/short-borrow costs once (same tail
    `apply_cost_model`'s "institutional" path always has), using the real summed interest cost
    already computed per sleeve rather than recomputing financing from the blended exposure --
    doing that instead would either double-charge financing or (worse) re-run the liquidation
    logic a second time at the fund level against exposure that's already been through it once
    per sleeve. Returns `(net_returns, nav, cost_totals)`."""
    from app.engine.backtest import apply_cost_model

    trading_only_cm = cost_model.model_copy(update={
        "margin_mode": "institutional",
        "financing_base_rate": 0.0,
        "financing_spread": 0.0,
        "use_historical_financing_rate": False,
    })
    _net, trading_nav, _draw, trading_cost_totals, _ = apply_cost_model(
        blended_gross, blended_turnover, blended_long + blended_short, trading_only_cm,
        long_exposure=blended_long, short_exposure=blended_short,
        short_borrow_bps_series=short_borrow_bps_series,
    )
    trading_prev_nav = trading_nav.shift(1).fillna(cost_model.aum)
    interest = margin_ledger_df["interest_accrued"].reindex(trading_nav.index).fillna(0.0)
    interest_frac = (interest / trading_prev_nav).replace([float("inf"), float("-inf")], 0.0).fillna(0.0)
    net_returns = (trading_nav / trading_prev_nav - 1.0) - interest_frac
    nav = cost_model.aum * (1.0 + net_returns).cumprod()

    n_years = max(len(nav.index) / 252, 1e-9)
    avg_nav = nav.mean() if len(nav) else cost_model.aum
    total_interest = float(interest.sum())
    total_commission = trading_cost_totals["total_commission"]
    total_slippage = trading_cost_totals["total_slippage"]
    total_short_borrow = trading_cost_totals["total_short_borrow"]
    total_mer = trading_cost_totals["total_mer"]
    trading_expense_ratio = (total_commission + total_slippage) / avg_nav / n_years if avg_nav else 0.0
    financing_expense_ratio = total_interest / avg_nav / n_years if avg_nav else 0.0
    short_borrow_expense_ratio = total_short_borrow / avg_nav / n_years if avg_nav else 0.0
    mer_realized_annualized = total_mer / avg_nav / n_years if avg_nav else 0.0

    margin_call_dates = {e["date"] for e in margin_events if e["type"] == "margin_call"}
    liquidation_events = [e for e in margin_events if e["type"] == "forced_liquidation"]
    liquidation_dates = {e["date"] for e in liquidation_events}

    cost_totals = {
        "total_commission": total_commission,
        "total_slippage": total_slippage,
        "total_financing": total_interest,
        "total_short_borrow": total_short_borrow,
        "total_mer": total_mer,
        "trading_expense_ratio_annualized": trading_expense_ratio,
        "financing_expense_ratio_annualized": financing_expense_ratio,
        "short_borrow_expense_ratio_annualized": short_borrow_expense_ratio,
        "mer_realized_annualized": mer_realized_annualized,
        "total_expense_ratio_annualized": (
            trading_expense_ratio + financing_expense_ratio + short_borrow_expense_ratio + mer_realized_annualized
        ),
        "total_interest_accrued": total_interest,
        # Reg T initial-margin violations are only tracked at per-sleeve granularity inside
        # `compute_margin_ledger` and aren't rolled up across a blend -- 0 here, not "compliant".
        "reg_t_initial_violation_days": 0,
        "reg_t_maintenance_call_days": len(margin_call_dates),
        "margin_call_days": len(margin_call_dates),
        "forced_liquidation_days": len(liquidation_dates),
        "total_liquidated_value": float(sum(e.get("liquidated_dollars", 0.0) for e in liquidation_events)),
        "revolver_draw_events": sum(1 for e in margin_events if e["type"] == "revolver_draw"),
        "revolver_paydown_events": sum(1 for e in margin_events if e["type"] == "revolver_paydown"),
        "ending_revolver_balance": float(margin_ledger_df["revolver_balance"].iloc[-1]) if len(margin_ledger_df) else 0.0,
        "ending_margin_debit_balance": float(margin_ledger_df["margin_debit_balance"].iloc[-1]) if len(margin_ledger_df) else 0.0,
    }
    return net_returns, nav, cost_totals
