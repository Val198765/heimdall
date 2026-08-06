"""Bounds-constrained mean-variance optimizer: given a set of alpha sleeves and a risk
profile, solve for the allocation that would have been mean-variance efficient historically,
subject to per-sleeve weight bounds and a gross leverage cap. The optimizer works on gross
sleeve returns (asset-level return characteristics); the cost model is applied afterward to
the resulting blended portfolio, same as Portfolio Builder — one MER/financing line for the
whole fund, not per sleeve."""

from collections.abc import Callable
from datetime import date

import pandas as pd
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from app.analytics.costs import CostModel, effective_short_borrow_bps
from app.analytics.crowding import DEFAULT_FACTOR_PROXIES
from app.analytics.ex_ante import forecast_tracking_error, forecast_var, shrinkage_covariance
from app.analytics.ex_post import compute_metrics, net_exposure_scaled_benchmark_return
from app.analytics.factor_model import fit_pca_factors, pca_factor_covariance
from app.analytics.fundamental_law import (
    breadth,
    effective_breadth,
    fundamental_law_ir,
    information_coefficient,
    transfer_coefficient,
)
from app.analytics.optimizer import (
    efficient_frontier,
    portfolio_stats,
    resampled_frontier,
)
from app.analytics.stress_testing import run_stress_tests
from app.analytics.taxes import TaxModel, compute_tax_summary
from app.engine.tax_lots import apply_fund_level_wash_sales
from app.analytics.treynor_black import MARKET_FACTOR_NAME, core_allocation, factor_adjusted_alpha
from app.analytics.walk_forward import walk_forward_optimize
from app.api.schemas import (
    BenchmarkComparison,
    CostTotals,
    LeveragePoint,
    MarginLedgerPoint,
    Metrics,
    SleeveRunMixin,
    build_leverage_series,
    build_margin_ledger_series,
    compute_benchmark_comparisons,
    fills_to_dicts,
)
from app.core.jobs import create_job, get_job, run_in_background
from app.core.risk_free_rates import effective_risk_free_rate
from app.core.safe_errors import safe_error_message
from app.core.settings_store import default_cost_model, default_tax_model, load_settings
from app.data.default_feed import default_feed
from app.data.feed import get_eod_bars_bulk
from app.engine.backtest import BacktestResult, apply_cost_model
from app.engine.exposure import scale_to_investable_fraction
from app.engine.runner import StrategyRunError
from app.engine.sleeves import (
    SleeveSpec,
    apply_pooled_costs_to_blended_ledger,
    blend_sleeve_margin_ledgers,
    blend_sleeves,
    blended_weights_history,
    compute_sleeve_returns,
    merged_bars_by_symbol,
    sleeve_returns_frame,
)
from app.engine.weighting import VALID_OPTIMIZE_MODES, solve_sleeve_weights
from app.reporting.tear_sheet import TearSheetData, build_run_params, render_excel, render_pdf, report_filename

router = APIRouter(prefix="/risk", tags=["risk"])


class SleeveBoundsInput(SleeveRunMixin):
    name: str
    min_weight: float = 0.0
    max_weight: float = 1.0
    # Purely informational for every mode except "treynor_black" (matches the same tag on
    # SavedPortfolioSleeve, see core/portfolio_store.py) -- under treynor_black, a sleeve tagged
    # "beta" is excluded from the active-alpha solve and its weight is set from the
    # beta-neutralizing core allocation instead of the (meaningless, for a benchmark-identical
    # sleeve) active-weight solve. See engine/weighting.py::solve_sleeve_weights.
    layer_type: str = "alpha"
    # Sleeve-level opt-in for the fund's revolver -- only takes effect when the optimizer's
    # `cost_model.allow_revolver` is also True; a fund-level `False` always overrides this
    # regardless of what any sleeve sets. Only matters in `margin_mode="reg_t"` -- see
    # `engine/sleeves.py::blend_sleeve_margin_ledgers`.
    allow_revolver: bool = True


class OptimizeRequest(BaseModel):
    sleeves: list[SleeveBoundsInput]
    benchmark_symbol: str
    start: date
    end: date
    max_gross_leverage: float = 1.0
    # Which objective decides sleeve weights:
    #  - "risk_aversion": maximize mu.w - risk_aversion * w'Sigma w (mean_variance_weights).
    #  - "risk_budget": maximize expected return subject to forecasted (ex-ante,
    #    shrinkage-covariance) tracking error <= target_tracking_error.
    #  - "volatility_target": maximize expected return subject to the portfolio's own
    #    (sample-covariance) annualized volatility <= target_volatility -- same mechanics as
    #    risk_budget, just against the raw sample covariance and framed as an absolute risk
    #    dial rather than a shrinkage-model active-risk budget.
    #  - "min_variance": ignore expected return entirely, solve for the smallest-variance point
    #    fully invested to max_gross_leverage (min_variance_weights).
    #  - "custom": run a user-supplied `weighting_code` script (see engine/weighting.py) --
    #    the escape hatch for anything the four presets above can't express.
    #  - "treynor_black": regress each sleeve's returns on a factor basket (the benchmark as the
    #    market factor, plus `factor_proxies` below), solve active weights that maximize the
    #    resulting factor-adjusted alpha subject to a residual tracking-error budget
    #    (`target_tracking_error`), and report a beta-neutralizing core-allocation diagnostic --
    #    see analytics/treynor_black.py. Replaces Black-Litterman.
    optimize_mode: str = "risk_aversion"
    risk_aversion: float = 3.0
    target_tracking_error: float | None = None
    target_volatility: float | None = None
    # Only used when optimize_mode == "custom": Python source defining
    # `compute_weights(mu, cov, sleeve_returns, bounds, max_gross_leverage) -> dict[str, float]`,
    # run in the same sandboxed-code mechanism as strategy `on_rebalance` code.
    weighting_code: str | None = None
    cost_model: CostModel | None = None
    compare_benchmark_symbols: list[str] = []
    # Only used when optimize_mode == "treynor_black": {symbol: factor_name} style-proxy basket
    # to regress sleeve returns against, alongside the benchmark as the market factor. Defaults
    # to the same liquid factor-ETF basket the crowding check uses (analytics/crowding.py).
    factor_proxies: dict[str, str] | None = None
    # Michaud resampling: bootstrap-resample the sleeve return history and re-solve the
    # mean-variance objective many times, averaging the resulting weights -- a robustness check
    # against how much the point-estimate allocation above is estimation noise vs. signal. Off
    # by default since it's meaningfully more compute (n_resamples re-solves) than everything
    # else this endpoint does.
    run_resampling: bool = False
    n_resamples: int = 300
    # Off by default -- see `engine/sleeves.py::compute_sleeve_returns`'s `parallel` docstring
    # for the measurements behind this (threading: no real speedup; multiprocessing: ~2x on a
    # real 5-sleeve blend, at the cost of every worker re-fetching its own price data). Only
    # actually parallelizes when there's more than one sleeve.
    parallel_sleeves: bool = False
    # Ex-ante risk model used for TE/VaR/CVaR and (in "risk_budget" mode) the optimizer itself:
    #  - "shrinkage" (default): Ledoit-Wolf shrinkage covariance (see analytics/ex_ante.py) --
    #    an undifferentiated N x N estimate, well-conditioned but with no notion of "how much of
    #    this risk is one common factor vs. independent per-sleeve risk."
    #  - "pca_factor": PCA statistical factor model (analytics/factor_model.py) -- decomposes
    #    variance into `n_factors` systematic components plus per-sleeve idiosyncratic
    #    variance. Needs `n_factors < min(observations, sleeves)` to be meaningful; with the
    #    small sleeve counts this terminal typically runs with, there may not be room for a
    #    useful factor count -- falls back to shrinkage (reported via `covariance_model_used`)
    #    rather than erroring when that's the case.
    covariance_model: str = "shrinkage"
    n_factors: int | None = None
    # Cash floor applied to the *chosen* allocation after solving, regardless of optimize_mode --
    # closes two real gaps found auditing cash/collateral handling (2026-08-01): built-in modes
    # (risk_aversion/risk_budget/volatility_target/min_variance/treynor_black) already respect
    # `max_gross_leverage` as a hard constraint of their own solve, but had no cash-floor concept
    # at all; `optimize_mode="custom"` receives `max_gross_leverage` as an input its own script
    # can choose to ignore, with nothing enforcing it afterward. `min_cash_pct=0.0` (the default)
    # is a no-op -- see `engine/exposure.py::scale_to_investable_fraction`, applied uniformly to
    # the final `weights` right after they're solved, whichever mode produced them.
    min_cash_pct: float = 0.0
    # US federal tax-lot estimation, applied identically to every sleeve then aggregated at the
    # blend level -- same scoping/semantics as `api/portfolio.py::BlendRequest.tax_model` (only
    # takes effect when `tax_model.enabled`, requires `whole_shares=True`). `None` (the default)
    # reproduces exactly today's behavior: no tax modeling at all.
    whole_shares: bool = False
    tax_model: TaxModel | None = None


class OptimizeSeriesPoint(BaseModel):
    date: str
    blended_gross_cum_return: float
    blended_net_cum_return: float
    benchmark_cum_return: float


class FrontierPoint(BaseModel):
    risk_aversion: float
    expected_return_annualized: float
    volatility_annualized: float


class SleeveFundamentalLaw(BaseModel):
    """Grinold-Kahn diagnostics for one sleeve's own stock-picking (IC, breadth) -- see
    analytics/fundamental_law.py. `implied_information_ratio` uses transfer_coefficient=1.0
    (this is the sleeve's *own* skill, before any constraint drag from the cross-sleeve
    allocation decision -- see the top-level `transfer_coefficient` for that)."""

    information_coefficient: float | None = None
    breadth: float | None = None
    effective_breadth: float | None = None
    implied_information_ratio: float | None = None


class StressTestResult(BaseModel):
    scenario: str
    kind: str
    magnitude: float
    projected_loss_pct: float
    detail: str


class ResampledWeight(BaseModel):
    sleeve: str
    point_estimate: float
    resampled_mean: float
    resampled_std: float


class TreynorBlackSleeveResult(BaseModel):
    """Only populated when `optimize_mode == "treynor_black"` -- see analytics/treynor_black.py.
    `alpha_annualized` is what's left of each sleeve's return after both market beta and style
    exposure are regressed out; `market_beta` is its loading on the benchmark specifically (the
    coefficient `core_weight` neutralizes against)."""

    sleeve: str
    alpha_annualized: float
    market_beta: float
    active_weight: float


class OptimizeResponse(BaseModel):
    ok: bool
    mode: str = "mean_variance"
    weights: dict[str, float] = {}
    expected_return_annualized: float = 0.0
    volatility_annualized: float = 0.0
    ex_ante_tracking_error_annualized: float | None = None
    ex_ante_var_95: float | None = None
    covariance_model_used: str = "shrinkage"
    pca_explained_variance_ratio: float | None = None
    # Net-of-cost metrics against the benchmark scaled by the chosen allocation's own day-by-day
    # net (long-minus-short) exposure -- see analytics/ex_post.py::net_exposure_scaled_benchmark_return.
    exposure_scaled_net_metrics: Metrics | None = None
    transfer_coefficient: float | None = None
    sleeve_fundamental_law: dict[str, SleeveFundamentalLaw] = {}
    series: list[OptimizeSeriesPoint] = []
    gross_metrics: Metrics | None = None
    net_metrics: Metrics | None = None
    cost_totals: CostTotals | None = None
    leverage_series: list[LeveragePoint] = []
    margin_ledger_series: list[MarginLedgerPoint] = []
    frontier: list[FrontierPoint] = []
    additional_benchmarks: list[BenchmarkComparison] = []
    stress_tests: list[StressTestResult] = []
    resampled_weights: list[ResampledWeight] = []
    treynor_black: list[TreynorBlackSleeveResult] = []
    treynor_black_core_weight: float | None = None
    # Aggregated across every sleeve's own tax-lot tracking -- see `_optimize_portfolio_internal`.
    # Populated only when `request.tax_model.enabled` was set (requires `whole_shares=True`).
    tax_summary: dict | None = None
    realized_gains: list[dict] = []
    # Aggregated across every sleeve's own trade blotter -- only populated in whole_shares=True
    # mode, same scoping as realized_gains above.
    fills: list[dict] = []
    error: str | None = None


def _sleeve_forward_returns(
    weights_history: pd.DataFrame, start: date, end: date
) -> pd.DataFrame:
    """Next-period return per symbol, aligned to `weights_history`'s signal-day index -- a
    diagnostic-level forward return for the information-coefficient calculation. Deliberately
    simpler than the engine's own N -> N+1 -> N+2 execution lag (this is scoring a signal's
    skill, not accruing P&L), documented rather than silently approximated."""
    symbols = list(weights_history.columns)
    if not symbols:
        return pd.DataFrame(index=weights_history.index)
    bars = get_eod_bars_bulk(default_feed, symbols, start, end)
    close_df = pd.DataFrame(
        {s: df["close"] for s, df in bars.items() if df is not None and not df.empty}
    )
    if close_df.empty:
        return pd.DataFrame(index=weights_history.index)
    forward = close_df.pct_change(fill_method=None).shift(-1)
    return forward.reindex(weights_history.index)


def _sleeve_fundamental_law(
    sleeve_results: dict[str, BacktestResult], start: date, end: date
) -> dict[str, SleeveFundamentalLaw]:
    out: dict[str, SleeveFundamentalLaw] = {}
    for name, result in sleeve_results.items():
        forward_returns = _sleeve_forward_returns(result.weights_history, start, end)
        ic = information_coefficient(result.weights_history, forward_returns)
        br = breadth(result.weights_history)
        out[name] = SleeveFundamentalLaw(
            information_coefficient=ic,
            breadth=br,
            effective_breadth=effective_breadth(result.weights_history),
            implied_information_ratio=fundamental_law_ir(ic, br, tc=1.0),
        )
    return out


def _factor_returns_frame(
    benchmark_returns: pd.Series, proxies: dict[str, str], index: pd.Index
) -> pd.DataFrame:
    """Builds the date x factor DataFrame `treynor_black.factor_adjusted_alpha` regresses sleeve
    returns against: `benchmark_returns` as the `MARKET_FACTOR_NAME` column (the market factor),
    plus one column per `proxies` symbol (its factor name, e.g. "Momentum"), all reindexed to
    `index` and missing days filled with 0 -- same convention `sleeve_returns_frame` uses.
    Silently skips a proxy with no overlapping price data, same convention
    `compute_benchmark_comparisons`/`crowding.factor_correlations` use for a bad extra symbol."""
    columns: dict[str, pd.Series] = {MARKET_FACTOR_NAME: benchmark_returns.reindex(index).fillna(0.0)}
    symbols = list(proxies.keys())
    bars = get_eod_bars_bulk(default_feed, symbols, index.min().date(), index.max().date())
    for symbol, factor_name in proxies.items():
        df = bars.get(symbol)
        if df is None or df.empty or "close" not in df.columns:
            continue
        dividend = df["dividend"] if "dividend" in df.columns else 0.0
        proxy_returns = ((df["close"].diff() + dividend) / df["close"].shift(1)).reindex(index)
        columns[factor_name] = proxy_returns.fillna(0.0)
    return pd.DataFrame(columns, index=index)


def _optimize_portfolio(
    request: OptimizeRequest, progress_cb: Callable[[int, int], None] | None = None
) -> OptimizeResponse:
    response, _sleeve_results, _weights, _data_cache, _margin = _optimize_portfolio_internal(request, progress_cb)
    return response


def _optimize_portfolio_internal(
    request: OptimizeRequest, progress_cb: Callable[[int, int], None] | None = None
) -> tuple[OptimizeResponse, dict | None, pd.Series | None, dict | None, dict]:
    """Same computation `_optimize_portfolio` does, but also hands back the per-sleeve
    `BacktestResult`s, the solved weights, the `data_cache`, and (in `margin_mode="reg_t"`) the
    margin ledger -- the report endpoints need `weights_history`/price bars/the ledger beyond
    what the JSON response carries."""
    if not request.sleeves:
        return OptimizeResponse(ok=False, error="Add at least one sleeve."), None, None, None, {"ledger": None, "events": []}

    settings = load_settings()
    data_cache: dict = {}

    tax_model = request.tax_model
    if tax_model is None and request.whole_shares:
        tax_model = default_tax_model(settings)

    # The optimizer solves each sleeve's weight *after* the sleeve runs, so per-sleeve whole-
    # share tax dollars can't be anchored up front (sleeves default to CostModel().aum) -- the
    # tax aggregation below rescales them to each sleeve's solved capital slice via
    # `result.share_aum_used` instead.
    fund_aum = (request.cost_model or default_cost_model(settings)).aum

    try:
        sleeve_results, benchmark_returns = compute_sleeve_returns(
            [
                SleeveSpec(
                    s.name, s.code, s.symbols, s.universe_index, s.lookback_days,
                    s.enforce_membership_eligibility, s.allow_revolver,
                )
                for s in request.sleeves
            ],
            request.benchmark_symbol,
            request.start,
            request.end,
            default_feed,
            rebalance_frequency=settings.rebalance_frequency,
            progress_cb=progress_cb,
            data_cache=data_cache,
            parallel=request.parallel_sleeves,
            whole_shares=request.whole_shares,
            tax_model=tax_model,
        )
    except StrategyRunError as exc:
        return OptimizeResponse(ok=False, error=safe_error_message(exc, "risk optimize/walk-forward")), None, None, None, {"ledger": None, "events": []}
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return OptimizeResponse(ok=False, error=safe_error_message(exc, "risk optimize/walk-forward")), None, None, None, {"ledger": None, "events": []}

    returns_frame = sleeve_returns_frame(sleeve_results)
    mu = returns_frame.mean()
    sample_cov = returns_frame.cov()
    bounds = {s.name: (s.min_weight, s.max_weight) for s in request.sleeves}

    if request.covariance_model not in ("shrinkage", "pca_factor"):
        return (
            OptimizeResponse(
                ok=False, error=f"Unknown covariance_model: {request.covariance_model!r}"
            ),
            None, None, None, {"ledger": None, "events": []},
        )

    # Ex-ante risk model used for the risk-budgeted mode and for the ex-ante TE/VaR reported
    # below, as distinct from the raw sample covariance mean-variance mode still uses (see
    # analytics/ex_ante.py). Default is Ledoit-Wolf shrinkage; "pca_factor" swaps in the PCA
    # statistical factor model (analytics/factor_model.py) when there's enough (observations,
    # sleeves) room for the requested factor count to mean anything.
    covariance_model_used = "shrinkage"
    pca_explained_variance_ratio: float | None = None
    if len(returns_frame) < 2:
        ex_ante_cov = sample_cov
    elif request.covariance_model == "pca_factor":
        t, n = returns_frame.shape
        n_factors = request.n_factors if request.n_factors is not None else max(1, min(n - 1, 3))
        if n_factors < min(t, n):
            pca_model = fit_pca_factors(returns_frame, n_factors=n_factors)
            ex_ante_cov = pca_factor_covariance(pca_model)
            covariance_model_used = "pca_factor"
            pca_explained_variance_ratio = float(pca_model.explained_variance_ratio.sum())
        else:
            # Not enough room for even one factor below both dimensions (e.g. 2 sleeves, or
            # fewer observations than sleeves) -- fall back rather than error, since this is a
            # small-universe limitation of the model, not a user mistake.
            ex_ante_cov = shrinkage_covariance(returns_frame)
    else:
        ex_ante_cov = shrinkage_covariance(returns_frame)

    mode = request.optimize_mode
    if mode not in VALID_OPTIMIZE_MODES:
        return OptimizeResponse(ok=False, error=f"Unknown optimize_mode: {mode!r}"), None, None, None, {"ledger": None, "events": []}
    if mode == "custom" and not request.weighting_code:
        return (
            OptimizeResponse(ok=False, error="optimize_mode 'custom' requires `weighting_code`."),
            None, None, None, {"ledger": None, "events": []},
        )

    # Treynor-Black: regress sleeve returns on the benchmark (market factor) plus a style-proxy
    # basket, then swap the sample-mean return estimate for the resulting factor-adjusted alpha
    # -- what's left of each sleeve's return once known beta/style exposure is stripped out --
    # before the active-weight solve runs (see analytics/treynor_black.py). `mu` is replaced the
    # same way Black-Litterman used to replace it, so downstream `portfolio_stats`/
    # `efficient_frontier` stay coherent with whichever weights get chosen.
    treynor_black_diagnostics: list[TreynorBlackSleeveResult] = []
    treynor_black_core_weight: float | None = None
    factor_returns: pd.DataFrame | None = None
    beta_sleeve_names = frozenset(s.name for s in request.sleeves if s.layer_type == "beta")
    if mode == "treynor_black":
        if len(beta_sleeve_names) > 1:
            return (
                OptimizeResponse(
                    ok=False,
                    error=(
                        f"Treynor-Black supports at most one beta-layer sleeve; got "
                        f"{len(beta_sleeve_names)} ({', '.join(sorted(beta_sleeve_names))})."
                    ),
                ),
                None, None, None, {"ledger": None, "events": []},
            )
        proxies = request.factor_proxies if request.factor_proxies is not None else DEFAULT_FACTOR_PROXIES
        factor_returns = _factor_returns_frame(benchmark_returns, proxies, returns_frame.index)
        alpha, betas, _residuals = factor_adjusted_alpha(returns_frame, factor_returns)
        mu = alpha
        market_betas = betas[MARKET_FACTOR_NAME]

    try:
        weights = solve_sleeve_weights(
            mode, mu, sample_cov, ex_ante_cov, returns_frame, bounds, request.max_gross_leverage,
            risk_aversion=request.risk_aversion,
            target_tracking_error=request.target_tracking_error or 0.10,
            target_volatility=request.target_volatility or 0.10,
            weighting_code=request.weighting_code,
            factor_returns=factor_returns,
            beta_sleeve_names=beta_sleeve_names,
        )
    except StrategyRunError as exc:
        return OptimizeResponse(ok=False, error=safe_error_message(exc, "risk optimize/walk-forward")), None, None, None, {"ledger": None, "events": []}

    if mode == "treynor_black":
        # Must match what `solve_sleeve_weights` used internally to set the beta sleeve's own
        # weight (see engine/weighting.py) -- computed from *active* (non-beta) sleeves only.
        # Including the beta sleeve's own just-assigned weight here would be circular: it would
        # be neutralizing the beta sleeve's beta against itself instead of neutralizing the
        # active sleeves' aggregate beta against the passive core.
        active_names = [n for n in bounds if n not in beta_sleeve_names]
        treynor_black_core_weight = core_allocation(
            weights.reindex(active_names), market_betas.reindex(active_names)
        )
        treynor_black_diagnostics = [
            TreynorBlackSleeveResult(
                sleeve=name,
                alpha_annualized=float(mu.get(name, 0.0)) * 252,
                market_beta=float(market_betas.get(name, 0.0)),
                active_weight=float(weights.get(name, 0.0)),
            )
            for name in bounds
        ]

    # Cash-floor / leverage-cap enforcement on the *final* allocation, regardless of which mode
    # produced it -- see OptimizeRequest.min_cash_pct's docstring. A no-op for built-in modes
    # under default settings (they already respect max_gross_leverage internally), but this is
    # the only enforcement `optimize_mode="custom"` gets, and the only place min_cash_pct is
    # respected at all. Applied after the treynor_black diagnostics above (computed from the
    # unscaled solve) rather than before, and to `treynor_black_core_weight`/each diagnostic's
    # `active_weight` too, so every reported number reflects the same final, consistent,
    # capped allocation instead of the core weight silently drifting out of sync with `weights`.
    leverage_scale = scale_to_investable_fraction(
        weights.to_dict(), request.min_cash_pct, request.max_gross_leverage
    )
    weights = weights * leverage_scale
    if treynor_black_core_weight is not None:
        treynor_black_core_weight *= leverage_scale
    treynor_black_diagnostics = [
        TreynorBlackSleeveResult(
            sleeve=d.sleeve,
            alpha_annualized=d.alpha_annualized,
            market_beta=d.market_beta,
            active_weight=d.active_weight * leverage_scale,
        )
        for d in treynor_black_diagnostics
    ]

    expected_return, volatility = portfolio_stats(weights, mu, sample_cov)

    # Constraint-drag diagnostic: solve the same objective with per-sleeve bounds/leverage
    # relaxed (not the risk budget/aversion itself -- that's a preference, not an operator
    # constraint) and compare to what was actually chosen. 1.0 means the bounds/leverage cap
    # cost nothing; lower means real constraint drag.
    #
    # min_variance's full-investment target is an equality (see min_variance_weights), not a
    # slack cap -- relax the *per-sleeve* bounds only, holding the same total leverage, to
    # isolate how much the per-sleeve min/max bounds (not the leverage level) are costing. Every
    # other mode relaxes both bounds and leverage.
    wide_bounds = {name: (-10.0, 10.0) for name in bounds}
    wide_leverage = request.max_gross_leverage if mode == "min_variance" else 1000.0
    try:
        unconstrained_weights = solve_sleeve_weights(
            mode, mu, sample_cov, ex_ante_cov, returns_frame, wide_bounds, wide_leverage,
            risk_aversion=request.risk_aversion,
            target_tracking_error=request.target_tracking_error or 0.10,
            target_volatility=request.target_volatility or 0.10,
            weighting_code=request.weighting_code,
            factor_returns=factor_returns,
            beta_sleeve_names=beta_sleeve_names,
        )
    except StrategyRunError:
        # Best-effort for "custom": if the script errors under relaxed inputs, there's no
        # meaningful unconstrained comparison to make -- fall back to the constrained solution
        # (transfer_coefficient == 1.0).
        unconstrained_weights = weights
    tc = transfer_coefficient(unconstrained_weights, weights)

    ex_ante_te = forecast_tracking_error(weights, ex_ante_cov)
    ex_ante_var95 = forecast_var(weights, ex_ante_cov, confidence=0.95)
    sleeve_fundamental_law = _sleeve_fundamental_law(sleeve_results, request.start, request.end)

    blended_gross, blended_turnover, blended_leverage, blended_long, blended_short = blend_sleeves(
        sleeve_results, weights
    )
    benchmark_returns = benchmark_returns.reindex(blended_gross.index).fillna(0)

    # Stress testing: parametric shocks against the allocation actually chosen above, using the
    # same shrinkage covariance as the ex-ante TE/VaR figures and the book's most recent realized
    # gross leverage as the "current" financing exposure (see analytics/stress_testing.py).
    current_gross_leverage = (
        float(blended_leverage.iloc[-1]) if len(blended_leverage) else request.max_gross_leverage
    )
    stress_tests = run_stress_tests(weights, ex_ante_cov, gross_leverage=current_gross_leverage)

    # Michaud resampling: off by default (meaningfully more compute than everything else this
    # endpoint does) -- bootstrap the sleeve return history and re-solve mean-variance many
    # times at the same risk_aversion, regardless of which mode (risk_aversion/risk_budget) was
    # actually used to produce `weights` above, since this is specifically a robustness check on
    # the mean-variance objective's estimation-error sensitivity (see analytics/optimizer.py).
    resampled_weights: list[ResampledWeight] = []
    if request.run_resampling:
        resampled_mean, resampled_std = resampled_frontier(
            returns_frame, bounds, request.max_gross_leverage, request.risk_aversion,
            n_resamples=request.n_resamples,
        )
        resampled_weights = [
            ResampledWeight(
                sleeve=name,
                point_estimate=float(weights.get(name, 0.0)),
                resampled_mean=float(resampled_mean.get(name, 0.0)),
                resampled_std=float(resampled_std.get(name, 0.0)),
            )
            for name in bounds
        ]

    cost_model = request.cost_model or default_cost_model(settings)
    margin_ledger_df = None
    margin_events: list[dict] = []
    short_borrow_bps_series = (
        effective_short_borrow_bps(blended_weights_history(sleeve_results, weights), cost_model)
        if cost_model.short_borrow_bps_overrides
        else pd.Series(dtype=float)
    )
    if cost_model.margin_mode == "reg_t":
        # Per-sleeve revolver eligibility (fund-level `allow_revolver=False` always overrides a
        # sleeve's own opt-in) means financing/liquidation has to be resolved per sleeve, before
        # the blend -- see `blend_sleeve_margin_ledgers`. Calling `apply_cost_model` directly on
        # the blended totals here would re-dispatch into the reg_t ledger a second time against
        # already-liquidated exposure, so the pooled trading-cost tail is applied separately via
        # `apply_pooled_costs_to_blended_ledger` instead -- same pattern as Portfolio Builder.
        sleeve_allow_revolver = {s.name: s.allow_revolver for s in request.sleeves}
        blended_gross, blended_long, blended_short, margin_ledger_df, margin_events = (
            blend_sleeve_margin_ledgers(
                sleeve_results, weights, sleeve_allow_revolver, cost_model, request.min_cash_pct
            )
        )
        net_returns, nav, cost_totals = apply_pooled_costs_to_blended_ledger(
            blended_gross, blended_turnover, blended_long, blended_short,
            margin_ledger_df, margin_events, cost_model, short_borrow_bps_series,
        )
        revolver_draw = margin_ledger_df["margin_debit_balance"] + margin_ledger_df["revolver_balance"]
        blended_leverage = blended_long + blended_short
    else:
        net_returns, nav, revolver_draw, cost_totals, _ledger_extra = apply_cost_model(
            blended_gross, blended_turnover, blended_leverage, cost_model,
            long_exposure=blended_long, short_exposure=blended_short,
            short_borrow_bps_series=short_borrow_bps_series,
        )

    # Aggregate each sleeve's own tax-lot tracking into one fund-level summary -- same approach
    # as `api/portfolio.py::_run_portfolio_backtest_internal` (concatenate lots, sum dividend
    # income, recompute netting once across the combined lots rather than summing already-netted
    # per-sleeve tax_owed).
    combined_fills = fills_to_dicts([f for result in sleeve_results.values() for f in result.fills])

    tax_summary = None
    combined_realized_gains: list[dict] = []
    if tax_model is not None and tax_model.enabled:
        combined_dividend_income = 0.0
        for name, result in sleeve_results.items():
            if result.realized_gains:
                # Each sleeve ran its whole-share walk at its own default AUM (the optimizer
                # only solves weights after the runs) -- rescale its realized-gain dollars to
                # the capital slice the solve actually gave it, so the fund-level summary is
                # anchored to real capital, not a $10M-per-sleeve fiction.
                share_aum = result.share_aum_used or fund_aum
                scale = abs(weights.get(name, 0.0)) * fund_aum / share_aum
                for rg in result.realized_gains:
                    scaled = dict(rg)
                    for key in ("gain", "proceeds", "cost_basis", "disallowed_amount"):
                        if scaled.get(key) is not None:
                            scaled[key] = scaled[key] * scale
                    combined_realized_gains.append(scaled)
            if result.tax_summary:
                share_aum = result.share_aum_used or fund_aum
                scale = abs(weights.get(name, 0.0)) * fund_aum / share_aum
                combined_dividend_income += result.tax_summary.get("dividend_income", 0.0) * scale
        if combined_realized_gains:
            from types import SimpleNamespace

            rg_objs = [SimpleNamespace(**rg) for rg in combined_realized_gains]
            # Cross-sleeve wash sales: wash rules are taxpayer-level, so a loss realized in one
            # sleeve with a same-symbol repurchase in another sleeve within 30 days is a wash
            # too -- re-run detection over the combined fund-level purchase stream (per-sleeve
            # trackers can't see across sleeves).
            combined_purchases = [
                p for result in sleeve_results.values() for p in result.tax_purchases
            ]
            if combined_purchases:
                apply_fund_level_wash_sales(rg_objs, combined_purchases)
            final_nav = float(nav.iloc[-1]) if len(nav) else cost_model.aum
            tax_summary = compute_tax_summary(
                rg_objs, combined_dividend_income, tax_model, cost_model.aum, final_nav
            )

    gross_cum = (1 + blended_gross).cumprod() - 1
    net_cum = (1 + net_returns).cumprod() - 1
    benchmark_cum = (1 + benchmark_returns).cumprod() - 1

    # Zip pre-aligned arrays instead of per-day `.loc[d]` label lookups -- same anti-pattern
    # already fixed in api/backtest.py, see ENGINE_ISSUES.md.
    series = [
        OptimizeSeriesPoint(
            date=str(d.date()),
            blended_gross_cum_return=float(g),
            blended_net_cum_return=float(n),
            benchmark_cum_return=float(b),
        )
        for d, g, n, b in zip(
            gross_cum.index, gross_cum.to_numpy(), net_cum.to_numpy(), benchmark_cum.to_numpy()
        )
    ]

    risk_free = effective_risk_free_rate(settings.risk_free_rate)
    gross_metrics = Metrics(**compute_metrics(blended_gross, benchmark_returns, risk_free))
    net_metrics = Metrics(**compute_metrics(net_returns, benchmark_returns, risk_free))
    blended_net_exposure = blended_long.sub(blended_short, fill_value=0.0)
    exposure_scaled_benchmark = net_exposure_scaled_benchmark_return(blended_net_exposure, benchmark_returns)
    exposure_scaled_net_metrics = Metrics(
        **compute_metrics(net_returns, exposure_scaled_benchmark, risk_free)
    )
    frontier = efficient_frontier(mu, sample_cov, bounds, request.max_gross_leverage, n_points=12)
    additional_benchmarks = compute_benchmark_comparisons(
        default_feed, request.compare_benchmark_symbols, net_returns, risk_free
    )

    response = OptimizeResponse(
        ok=True,
        mode=mode,
        weights=weights.to_dict(),
        expected_return_annualized=expected_return * 252,
        volatility_annualized=volatility * (252**0.5),
        ex_ante_tracking_error_annualized=ex_ante_te,
        ex_ante_var_95=ex_ante_var95,
        covariance_model_used=covariance_model_used,
        pca_explained_variance_ratio=pca_explained_variance_ratio,
        exposure_scaled_net_metrics=exposure_scaled_net_metrics,
        transfer_coefficient=tc,
        sleeve_fundamental_law=sleeve_fundamental_law,
        series=series,
        gross_metrics=gross_metrics,
        net_metrics=net_metrics,
        cost_totals=CostTotals(**cost_totals),
        leverage_series=build_leverage_series(nav, blended_leverage, revolver_draw),
        margin_ledger_series=build_margin_ledger_series(margin_ledger_df),
        frontier=[
            FrontierPoint(
                risk_aversion=p["risk_aversion"],
                expected_return_annualized=p["expected_return_annualized"],
                volatility_annualized=p["volatility_annualized"],
            )
            for p in frontier
        ],
        additional_benchmarks=additional_benchmarks,
        stress_tests=[StressTestResult(**s) for s in stress_tests],
        resampled_weights=resampled_weights,
        treynor_black=treynor_black_diagnostics,
        treynor_black_core_weight=treynor_black_core_weight,
        tax_summary=tax_summary,
        realized_gains=combined_realized_gains,
        fills=combined_fills,
    )
    return response, sleeve_results, weights, data_cache, {"ledger": margin_ledger_df, "events": margin_events}


@router.post("/optimize", response_model=OptimizeResponse)
def optimize_portfolio(request: OptimizeRequest) -> OptimizeResponse:
    return _optimize_portfolio(request)


class StartOptimizeResponse(BaseModel):
    job_id: str


class OptimizeJobStatus(BaseModel):
    status: str  # running | done | error
    completed: int = 0
    total: int = 0
    result: OptimizeResponse | None = None
    error: str | None = None


@router.post("/optimize/start", response_model=StartOptimizeResponse)
def start_optimize_portfolio(request: OptimizeRequest) -> StartOptimizeResponse:
    """Kicks off the sleeve-return computation + optimization on a background thread and returns
    immediately with a job id. Progress is per-sleeve ("sleeve i of N") for the same reason as
    `/portfolio/backtest/start` -- sleeve return computation (via `compute_sleeve_returns`) is
    the dominant, sequential cost here too; the optimizer solve, stress tests, and (if enabled)
    Michaud resampling that follow it are a tail after the bar hits 100%, same as
    `/backtest/run/start`'s post-100% attribution tail -- see ENGINE_ISSUES.md."""
    job = create_job()
    run_in_background(job, lambda progress_cb: _optimize_portfolio(request, progress_cb))
    return StartOptimizeResponse(job_id=job.id)


@router.get("/optimize/{job_id}", response_model=OptimizeJobStatus)
def get_optimize_status(job_id: str) -> OptimizeJobStatus:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found (it may have expired).")
    return OptimizeJobStatus(
        status=job.status,
        completed=job.completed,
        total=job.total,
        result=job.result,
        error=job.error,
    )


def _build_tear_sheet_data(
    request: OptimizeRequest, response: OptimizeResponse, sleeve_results: dict, weights: pd.Series, data_cache: dict,
    margin: dict | None = None,
) -> TearSheetData:
    blended_gross, _turnover, _leverage, _long, _short = blend_sleeves(sleeve_results, weights)
    benchmark_returns = next(iter(sleeve_results.values())).benchmark_returns.reindex(blended_gross.index).fillna(0)
    # Reconstruct net daily returns from the response's net cumulative series (the internal
    # per-day net-return series isn't itself returned by `_optimize_portfolio_internal`, only
    # its cumulative form) -- a simple pct_change of (1 + cumulative) recovers it exactly.
    net_cum = pd.Series({pd.Timestamp(p.date): p.blended_net_cum_return for p in response.series}).sort_index()
    net_returns = (1 + net_cum).pct_change()
    if len(net_cum) > 0:
        net_returns.iloc[0] = net_cum.iloc[0]

    margin = margin or {}
    cost_model = request.cost_model or default_cost_model(load_settings())
    return TearSheetData(
        name=f"Optimized Portfolio ({response.mode})",
        benchmark_label=request.benchmark_symbol,
        start=request.start,
        end=request.end,
        gross_returns=blended_gross,
        net_returns=net_returns,
        benchmark_returns=benchmark_returns,
        gross_metrics=response.gross_metrics.model_dump() if response.gross_metrics else {},
        net_metrics=response.net_metrics.model_dump() if response.net_metrics else {},
        cost_totals=response.cost_totals.model_dump() if response.cost_totals else None,
        weights_history=blended_weights_history(sleeve_results, weights),
        bars_by_symbol=merged_bars_by_symbol(data_cache),
        margin_ledger=margin.get("ledger"),
        margin_events=margin.get("events") or [],
        run_params=build_run_params(cost_model, request.min_cash_pct, request.max_gross_leverage),
        tax_summary=response.tax_summary,
        realized_gains=response.realized_gains,
        fills=response.fills,
    )


@router.post("/optimize/report/pdf")
def export_optimize_report_pdf(request: OptimizeRequest) -> Response:
    response, sleeve_results, weights, data_cache, margin = _optimize_portfolio_internal(request)
    if not response.ok or sleeve_results is None:
        raise HTTPException(status_code=400, detail=response.error or "Optimization failed.")
    tear_sheet_data = _build_tear_sheet_data(request, response, sleeve_results, weights, data_cache, margin)
    pdf_bytes = render_pdf(tear_sheet_data)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={report_filename(tear_sheet_data.name, 'pdf')}"},
    )


@router.post("/optimize/report/excel")
def export_optimize_report_excel(request: OptimizeRequest) -> Response:
    response, sleeve_results, weights, data_cache, margin = _optimize_portfolio_internal(request)
    if not response.ok or sleeve_results is None:
        raise HTTPException(status_code=400, detail=response.error or "Optimization failed.")
    tear_sheet_data = _build_tear_sheet_data(request, response, sleeve_results, weights, data_cache, margin)
    xlsx_bytes = render_excel(tear_sheet_data)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={report_filename(tear_sheet_data.name, 'xlsx')}"},
    )


class WalkForwardRequest(BaseModel):
    sleeves: list[SleeveBoundsInput]
    benchmark_symbol: str
    start: date
    end: date
    max_gross_leverage: float = 1.0
    optimize_mode: str = "risk_aversion"
    risk_aversion: float = 3.0
    target_tracking_error: float | None = None
    target_volatility: float | None = None
    weighting_code: str | None = None
    # Trading days used to fit weights on each step, and trading days those fixed weights are
    # then held out-of-sample before the window rolls forward and re-fits. Defaults: ~6 months
    # train / ~1 month test, a common walk-forward cadence for daily sleeve-level data.
    train_window_days: int = 126
    test_window_days: int = 21
    # Off by default -- see `engine/sleeves.py::compute_sleeve_returns`'s `parallel` docstring.
    parallel_sleeves: bool = False


class WalkForwardSegmentResult(BaseModel):
    train_start: str
    train_end: str
    test_start: str
    test_end: str
    weights: dict[str, float]
    sharpe: float | None
    active_return_annualized: float | None


class WalkForwardSeriesPoint(BaseModel):
    date: str
    out_of_sample_cum_return: float
    benchmark_cum_return: float


class WalkForwardResponse(BaseModel):
    ok: bool
    segments: list[WalkForwardSegmentResult] = []
    series: list[WalkForwardSeriesPoint] = []
    out_of_sample_metrics: Metrics | None = None
    error: str | None = None


@router.post("/walk-forward", response_model=WalkForwardResponse)
def walk_forward(request: WalkForwardRequest) -> WalkForwardResponse:
    """Rolls a training window forward over the sleeves' return history, re-solving weights on
    each window and scoring the immediately following window out-of-sample (never seen at fit
    time) -- see `analytics/walk_forward.py` for the full mechanics. `segments` lets you see
    whether the weighting logic is trending better or worse as it re-fits over time; the last
    segment is, by construction, the most recent genuine out-of-sample test of it."""
    if not request.sleeves:
        return WalkForwardResponse(ok=False, error="Add at least one sleeve.")
    if request.optimize_mode not in VALID_OPTIMIZE_MODES:
        return WalkForwardResponse(ok=False, error=f"Unknown optimize_mode: {request.optimize_mode!r}")
    if request.optimize_mode == "custom" and not request.weighting_code:
        return WalkForwardResponse(ok=False, error="optimize_mode 'custom' requires `weighting_code`.")
    if request.optimize_mode == "treynor_black":
        return WalkForwardResponse(
            ok=False, error="optimize_mode 'treynor_black' is not supported for walk-forward."
        )
    if request.train_window_days <= 1 or request.test_window_days <= 0:
        return WalkForwardResponse(ok=False, error="train_window_days and test_window_days must be positive.")

    settings = load_settings()

    try:
        sleeve_results, benchmark_returns = compute_sleeve_returns(
            [
                SleeveSpec(
                    s.name, s.code, s.symbols, s.universe_index, s.lookback_days,
                    s.enforce_membership_eligibility,
                )
                for s in request.sleeves
            ],
            request.benchmark_symbol,
            request.start,
            request.end,
            default_feed,
            rebalance_frequency=settings.rebalance_frequency,
            parallel=request.parallel_sleeves,
        )
    except StrategyRunError as exc:
        return WalkForwardResponse(ok=False, error=safe_error_message(exc, "risk optimize/walk-forward"))
    except Exception as exc:  # noqa: BLE001 - surface engine/data errors to the caller
        return WalkForwardResponse(ok=False, error=safe_error_message(exc, "risk optimize/walk-forward"))

    returns_frame = sleeve_returns_frame(sleeve_results)
    bounds = {s.name: (s.min_weight, s.max_weight) for s in request.sleeves}
    risk_free = effective_risk_free_rate(settings.risk_free_rate)

    if len(returns_frame) <= request.train_window_days:
        return WalkForwardResponse(
            ok=False,
            error=(
                f"Not enough history ({len(returns_frame)} trading days) for a "
                f"{request.train_window_days}-day training window plus any test window -- "
                "widen the date range or shorten train_window_days."
            ),
        )

    try:
        result = walk_forward_optimize(
            returns_frame, benchmark_returns, request.optimize_mode, bounds, request.max_gross_leverage,
            request.train_window_days, request.test_window_days,
            risk_aversion=request.risk_aversion,
            target_tracking_error=request.target_tracking_error or 0.10,
            target_volatility=request.target_volatility or 0.10,
            weighting_code=request.weighting_code,
            risk_free=risk_free if isinstance(risk_free, float) else 0.0,
        )
    except StrategyRunError as exc:
        return WalkForwardResponse(ok=False, error=safe_error_message(exc, "risk optimize/walk-forward"))

    if result.out_of_sample_returns.empty:
        return WalkForwardResponse(
            ok=False,
            error="No full train+test window fit in the requested date range -- widen it or shorten the windows.",
        )

    oos_benchmark = benchmark_returns.reindex(result.out_of_sample_returns.index).fillna(0.0)
    oos_cum = (1 + result.out_of_sample_returns).cumprod() - 1
    benchmark_cum = (1 + oos_benchmark).cumprod() - 1

    # Zip pre-aligned arrays instead of per-day `.loc[d]` label lookups -- same anti-pattern
    # already fixed in api/backtest.py, see ENGINE_ISSUES.md.
    series = [
        WalkForwardSeriesPoint(
            date=str(d.date()), out_of_sample_cum_return=float(o), benchmark_cum_return=float(b)
        )
        for d, o, b in zip(oos_cum.index, oos_cum.to_numpy(), benchmark_cum.to_numpy())
    ]

    out_of_sample_metrics = Metrics(**compute_metrics(result.out_of_sample_returns, oos_benchmark, risk_free))

    return WalkForwardResponse(
        ok=True,
        segments=[
            WalkForwardSegmentResult(
                train_start=str(seg.train_start),
                train_end=str(seg.train_end),
                test_start=str(seg.test_start),
                test_end=str(seg.test_end),
                weights=seg.weights,
                sharpe=seg.sharpe,
                active_return_annualized=seg.active_return_annualized,
            )
            for seg in result.segments
        ],
        series=series,
        out_of_sample_metrics=out_of_sample_metrics,
    )
