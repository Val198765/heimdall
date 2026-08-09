"""Ex post (realized, after-the-fact) performance analytics.

All functions here compare a strategy's realized returns against its beta benchmark's
realized returns over the same period — alpha is only ever measured relative to beta.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats


def active_return(portfolio_returns: pd.Series, benchmark_returns: pd.Series) -> pd.Series:
    return portfolio_returns - benchmark_returns


def tracking_error(portfolio_returns: pd.Series, benchmark_returns: pd.Series, periods_per_year: int = 252) -> float:
    return active_return(portfolio_returns, benchmark_returns).std() * np.sqrt(periods_per_year)


def information_ratio(portfolio_returns: pd.Series, benchmark_returns: pd.Series, periods_per_year: int = 252) -> float:
    active = active_return(portfolio_returns, benchmark_returns)
    te = active.std()
    if te == 0:
        return float("nan")
    return (active.mean() / te) * np.sqrt(periods_per_year)


def hit_rate(portfolio_returns: pd.Series, benchmark_returns: pd.Series) -> float:
    active = active_return(portfolio_returns, benchmark_returns)
    return float((active > 0).mean())


def net_exposure_scaled_benchmark_return(
    net_exposure: pd.Series, benchmark_returns: pd.Series
) -> pd.Series:
    """Day-by-day benchmark return scaled by the portfolio's own net (long-minus-short) exposure
    that day -- the natural benchmark for a strategy whose market exposure isn't a fixed 1.0x
    (a dollar-neutral L/S sleeve chief among them), instead of comparing against either the full
    benchmark (overstates what a low-net-exposure book is actually exposed to) or a flat 0% cash
    benchmark (ignores that net exposure is rarely *exactly* zero -- collateral requirements and
    ordinary rebalance-to-rebalance drift mean it's usually a small, non-zero number, long or
    short, not literally cash).

    This is a time-varying-beta approximation: each dollar of net exposure is assumed to move
    1-for-1 with the benchmark (beta = 1 per unit of net exposure), which is simpler than
    `treynor_black.py`'s regression-estimated beta (no minimum return history needed to fit
    anything) and reflects the fund's own actual, observable daily exposure rather than one
    number averaged over the whole backtest window. Feeding the result into `compute_metrics` in
    place of the raw benchmark returns gives alpha/beta/active-return figures net of exactly the
    exposure the book actually carried each day -- a beta close to 1.0 there is a sanity check
    that the scaling itself is doing what it claims.

    `net_exposure` is expected to be `long_exposure - short_exposure` (both already tracked per
    day on `BacktestResult`/`blend_sleeves`), reindexed here onto `benchmark_returns`' date
    index. Note this reflects whatever the engine's own exposure series already models -- in the
    default continuous-weight engine that's the rebalance-day target held constant until the
    next rebalance (no organic price drift in between, by that engine's own convention); only
    `whole_shares=True` accounting captures real intra-period drift in net exposure.

    Caution when net exposure stays persistently small: the resulting series then has very low
    variance, and any *regression*-based metric fed this series (`jensens_alpha_beta`,
    `capture_ratios`, `appraisal_ratio`, `treynor_ratio`, `m2_measure`, `correlation_to_benchmark`,
    `r_squared`) divides by that variance somewhere -- a small denominator can amplify an
    otherwise-modest relationship into an extreme-looking coefficient (a beta far outside any
    plausible range) without anything being wrong with the underlying strategy. This is a real,
    expected property of regressing against a low-variance series, not a bug -- confirmed against
    a real dollar-neutral L/S sleeve during development (beta ~110, alpha ~440% annualized on an
    otherwise unremarkable book). `active_return`/`tracking_error`/`information_ratio`/`hit_rate`
    are plain differences, not regressions, and stay well-behaved at any exposure level including
    exactly zero -- prefer those four when net exposure is small."""
    aligned_net_exposure = net_exposure.reindex(benchmark_returns.index).fillna(0.0)
    return aligned_net_exposure * benchmark_returns


def max_drawdown(returns: pd.Series) -> float:
    cumulative = (1 + returns).cumprod()
    running_max = cumulative.cummax()
    drawdown = cumulative / running_max - 1
    return float(drawdown.min())


def sharpe_ratio(
    returns: pd.Series, risk_free: float | pd.Series = 0.0, periods_per_year: int = 252
) -> float:
    """`risk_free` is an *annual decimal* rate (0.03 = 3%) — either a flat scalar (the whole
    period uses one rate, e.g. `EngineSettings.risk_free_rate`) or a date-indexed daily Series
    (each day uses the rate actually prevailing on that date — see
    `core/risk_free_rates.py::load_daily_risk_free_rate`), reindexed/forward-filled onto
    `returns`' own dates so gaps (a date the rate series doesn't have) don't drop return
    observations."""
    if isinstance(risk_free, pd.Series):
        daily_rate = risk_free.reindex(returns.index, method="ffill") / periods_per_year
        if daily_rate.isna().any():
            # Same leading-window-before-the-rate-series fallback as `_daily_risk_free` -- a
            # window that predates the synced rates (e.g. this account's cache begins
            # 2024-07-25) would otherwise get all-NaN excess returns and a silently undefined
            # Sharpe instead of the closest real rate.
            daily_rate = daily_rate.fillna(float(risk_free.iloc[0]))
    else:
        daily_rate = risk_free / periods_per_year
    excess = returns - daily_rate
    if excess.std() == 0:
        return float("nan")
    return (excess.mean() / excess.std()) * np.sqrt(periods_per_year)


def _daily_risk_free(returns: pd.Series, risk_free: float | pd.Series, periods_per_year: int) -> float | pd.Series:
    if isinstance(risk_free, pd.Series):
        daily = risk_free.reindex(returns.index, method="ffill")
        if daily.isna().any():
            # The window starts before the synced rate series does (e.g. this account's cache
            # begins 2024-07-25 -- see DATA.md -- and the backtest is earlier). `ffill` alone
            # leaves those leading days NaN (and when the whole window precedes the series,
            # `bfill` can't help either -- there's no later value inside the reindexed range),
            # and an all-NaN excess series makes every regression-based metric silently
            # undefined (linregress on NaNs -> NaN beta/alpha) with no signal about why. Fall
            # back to the earliest available rate for those leading days -- same "graceful
            # fallback, never silently poison the math" convention the engine's
            # financing-rate path uses (`base_rate.reindex(...).fillna(cm.financing_base_rate)`
            # in engine/backtest.py), just proxied by the closest real rate rather than a flat
            # model default. `ffill` still handles trailing/gap days past the last rate date.
            daily = daily.fillna(float(risk_free.iloc[0]))
        return daily / periods_per_year
    return risk_free / periods_per_year


def _is_constant(x: pd.Series) -> bool:
    """`x.std() == 0` is not a reliable "is this array constant" check: variance is computed via
    a sum of squared deviations from the mean, and floating-point rounding in that computation
    can leave a nonzero-but-tiny result (e.g. ~1e-18) even when every value is bit-for-bit
    identical -- which happens in practice whenever a short window's daily risk-free rate is
    flat (real rate series only update periodically, so a short walk-forward test segment can
    land entirely between two rate changes). `scipy.stats.linregress` does its own *exact*
    equality check on its x input and raises `ValueError` in that situation, so this uses the
    same exact check (`ptp` == 0, i.e. max == min) up front instead of a tolerance-sensitive
    variance comparison."""
    return len(x) == 0 or bool(np.ptp(x.to_numpy()) == 0)


def sortino_ratio(
    returns: pd.Series, risk_free: float | pd.Series = 0.0, periods_per_year: int = 252
) -> float:
    """Like `sharpe_ratio` but only penalizes downside variance — deviation below the
    risk-free rate (the minimum acceptable return), not full-distribution volatility."""
    daily_rate = _daily_risk_free(returns, risk_free, periods_per_year)
    excess = returns - daily_rate
    downside = excess[excess < 0]
    downside_deviation = np.sqrt((downside**2).mean()) if len(downside) > 0 else 0.0
    if downside_deviation == 0:
        return float("nan")
    return (excess.mean() / downside_deviation) * np.sqrt(periods_per_year)


def ulcer_index(returns: pd.Series) -> float:
    """RMS of the drawdown path (Martin, 1987) -- unlike `max_drawdown` (worst single point),
    this penalizes drawdowns that are both deep *and* long-lasting, since every day spent below
    the running peak contributes to the average, not just the trough. Same fractional scale as
    `max_drawdown` (e.g. 0.05 = a drawdown path whose RMS depth is 5%), always >= 0."""
    cumulative = (1 + returns).cumprod()
    running_max = cumulative.cummax()
    drawdown = cumulative / running_max - 1
    return float(np.sqrt((drawdown**2).mean()))


def calmar_ratio(returns: pd.Series, periods_per_year: int = 252) -> float:
    """Annualized return / |max drawdown| — a common client-facing "return per unit of pain"
    summary."""
    dd = max_drawdown(returns)
    if dd == 0:
        return float("nan")
    annualized_return = (1 + returns).prod() ** (periods_per_year / len(returns)) - 1
    return annualized_return / abs(dd)


def omega_ratio(returns: pd.Series, threshold: float = 0.0) -> float:
    """Probability-weighted ratio of gains above `threshold` to losses below it — captures the
    whole return distribution's shape, not just its first two moments the way Sharpe does."""
    excess = returns - threshold
    gains = excess[excess > 0].sum()
    losses = -excess[excess < 0].sum()
    if losses == 0:
        return float("nan")
    return float(gains / losses)


def skewness(returns: pd.Series) -> float:
    return float(stats.skew(returns.dropna()))


def kurtosis(returns: pd.Series) -> float:
    """Excess kurtosis (normal = 0), matching `scipy.stats.kurtosis`'s default Fisher convention."""
    return float(stats.kurtosis(returns.dropna()))


def historical_var(returns: pd.Series, confidence: float = 0.95) -> float:
    """Empirical VaR — the loss at the `confidence` percentile of the realized return
    distribution, not the parametric-normal version in `ex_ante.py`. A negative number is a
    loss."""
    return float(np.percentile(returns.dropna(), (1 - confidence) * 100))


def historical_cvar(returns: pd.Series, confidence: float = 0.95) -> float:
    """Empirical CVaR (expected shortfall) — the average return in the tail beyond the VaR
    cutoff."""
    var = historical_var(returns, confidence)
    tail = returns[returns <= var]
    if len(tail) == 0:
        return var
    return float(tail.mean())


def jensens_alpha_beta(
    portfolio_returns: pd.Series,
    benchmark_returns: pd.Series,
    risk_free: float | pd.Series = 0.0,
    periods_per_year: int = 252,
) -> tuple[float, float]:
    """CAPM regression of portfolio excess returns on benchmark excess returns:
    `(r_p - r_f) = alpha + beta * (r_b - r_f) + epsilon`. Alpha is annualized; beta is not
    (it's already a unitless ratio)."""
    daily_rate = _daily_risk_free(portfolio_returns, risk_free, periods_per_year)
    portfolio_excess = portfolio_returns - daily_rate
    benchmark_excess = benchmark_returns - daily_rate
    if _is_constant(benchmark_excess):
        return float("nan"), float("nan")
    beta, daily_alpha, _, _, _ = stats.linregress(benchmark_excess, portfolio_excess)
    return daily_alpha * periods_per_year, float(beta)


def capture_ratios(portfolio_returns: pd.Series, benchmark_returns: pd.Series) -> tuple[float, float]:
    """Up-capture: avg portfolio return in benchmark-up periods / avg benchmark return in those
    same periods. Down-capture: same, restricted to benchmark-down periods. A common
    client-facing summary of "does this protect on the downside" — down-capture < 1 is good."""
    up_mask = benchmark_returns > 0
    down_mask = benchmark_returns < 0
    up_capture = (
        portfolio_returns[up_mask].mean() / benchmark_returns[up_mask].mean()
        if up_mask.any() and benchmark_returns[up_mask].mean() != 0
        else float("nan")
    )
    down_capture = (
        portfolio_returns[down_mask].mean() / benchmark_returns[down_mask].mean()
        if down_mask.any() and benchmark_returns[down_mask].mean() != 0
        else float("nan")
    )
    return float(up_capture), float(down_capture)


def appraisal_ratio(
    portfolio_returns: pd.Series,
    benchmark_returns: pd.Series,
    risk_free: float | pd.Series = 0.0,
    periods_per_year: int = 252,
) -> float:
    """Alpha / residual risk — the direct empirical input a Treynor-Black active/passive
    combination needs, and the natural complement to the Fundamental Law's IR ~= IC*sqrt(BR)*TC
    decomposition."""
    daily_rate = _daily_risk_free(portfolio_returns, risk_free, periods_per_year)
    portfolio_excess = portfolio_returns - daily_rate
    benchmark_excess = benchmark_returns - daily_rate
    if _is_constant(benchmark_excess):
        return float("nan")
    beta, daily_alpha, _, _, _ = stats.linregress(benchmark_excess, portfolio_excess)
    residuals = portfolio_excess - (daily_alpha + beta * benchmark_excess)
    residual_risk = residuals.std() * np.sqrt(periods_per_year)
    if residual_risk == 0:
        return float("nan")
    return (daily_alpha * periods_per_year) / residual_risk


def correlation_to_benchmark(portfolio_returns: pd.Series, benchmark_returns: pd.Series) -> float:
    """Pearson correlation of daily returns -- 1.0 moves in lockstep with the benchmark, 0.0
    unrelated, -1.0 perfectly inverse. The direct empirical answer to "is this coupled to the
    market" -- e.g. a market-neutral long/short book should show this near 0, not near 1."""
    aligned = pd.concat([portfolio_returns, benchmark_returns], axis=1).dropna()
    if len(aligned) < 3:
        return float("nan")
    a, b = aligned.iloc[:, 0], aligned.iloc[:, 1]
    if a.std() == 0 or b.std() == 0:
        return float("nan")
    return float(a.corr(b))


def r_squared(portfolio_returns: pd.Series, benchmark_returns: pd.Series) -> float:
    """R² of the one-factor CAPM regression (portfolio ~ benchmark) -- the fraction of the
    portfolio's return variance explained by benchmark (market) moves. 1.0 means fully
    explained by the benchmark (pure beta exposure, no idiosyncratic behavior); near 0 means
    benchmark moves explain almost none of it (either genuine idiosyncratic alpha, or just
    noise -- R² alone doesn't distinguish the two, `appraisal_ratio` does). Equal to
    `correlation_to_benchmark(...) ** 2` for a single-factor regression."""
    corr = correlation_to_benchmark(portfolio_returns, benchmark_returns)
    if corr != corr:  # NaN
        return float("nan")
    return corr**2


def treynor_ratio(
    returns: pd.Series,
    benchmark_returns: pd.Series,
    risk_free: float | pd.Series = 0.0,
    periods_per_year: int = 252,
) -> float:
    """(annualized return - risk-free) / beta -- the CAPM-era sibling of the Sharpe ratio,
    normalizing excess return by systematic (market) risk alone rather than total volatility.
    Meaningless (and returns NaN) for a ~market-neutral book whose beta is ~0, same failure mode
    Sharpe has when volatility is ~0."""
    _, beta = jensens_alpha_beta(returns, benchmark_returns, risk_free, periods_per_year)
    if beta != beta or beta == 0:  # NaN or exactly zero
        return float("nan")
    daily_rate = _daily_risk_free(returns, risk_free, periods_per_year)
    rf_annualized = (daily_rate.mean() if isinstance(daily_rate, pd.Series) else daily_rate) * periods_per_year
    ann_return = returns.mean() * periods_per_year
    return (ann_return - rf_annualized) / beta


def m2_measure(
    returns: pd.Series,
    benchmark_returns: pd.Series,
    risk_free: float | pd.Series = 0.0,
    periods_per_year: int = 252,
) -> tuple[float, float]:
    """Modigliani-Modigliani (M²): rescales the strategy's Sharpe ratio into a return figure
    directly comparable to the benchmark's own return, by asking "what return would this
    strategy have earned if leveraged/delevered to the benchmark's own volatility?" Returns
    `(m2_absolute, m2_alpha)` -- the rescaled return itself, and that return minus the
    benchmark's actual annualized return (a risk-adjusted excess-return figure, same spirit as
    Jensen's alpha but derived from Sharpe instead of a CAPM regression)."""
    daily_rate = _daily_risk_free(returns, risk_free, periods_per_year)
    rf_annualized = (daily_rate.mean() if isinstance(daily_rate, pd.Series) else daily_rate) * periods_per_year
    sharpe = sharpe_ratio(returns, risk_free, periods_per_year)
    benchmark_vol = benchmark_returns.std() * np.sqrt(periods_per_year)
    m2_absolute = rf_annualized + sharpe * benchmark_vol
    benchmark_ann_return = benchmark_returns.mean() * periods_per_year
    return float(m2_absolute), float(m2_absolute - benchmark_ann_return)


def max_drawdown_duration_days(returns: pd.Series) -> int:
    """Longest stretch (in trading days) spent below a prior equity peak before fully
    recovering -- a different question from `max_drawdown`'s worst single-point depth: a
    shallow-but-long drawdown can be more painful to sit through than a deep-but-brief one."""
    if returns.empty:
        return 0
    cumulative = (1 + returns).cumprod()
    running_max = cumulative.cummax()
    drawdown = cumulative / running_max - 1
    at_new_peak = drawdown == 0
    recovery_period_id = at_new_peak.cumsum()
    duration_within_period = drawdown.groupby(recovery_period_id).cumcount()
    return int(duration_within_period.max())


def safe_float(value: float) -> float | None:
    """NaN doesn't survive JSON — collapse it to None so API responses stay valid JSON."""
    return None if value != value else float(value)  # NaN != NaN


def compute_metrics(
    portfolio_returns: pd.Series,
    benchmark_returns: pd.Series,
    risk_free: float | pd.Series = 0.0,
) -> dict[str, float | None]:
    """`risk_free` is an annual decimal rate — a flat scalar from Settings
    (`EngineSettings.risk_free_rate`), or the historical daily series from
    `core/risk_free_rates.py::load_daily_risk_free_rate` when available (see `sharpe_ratio`)."""
    alpha, beta = jensens_alpha_beta(portfolio_returns, benchmark_returns, risk_free)
    up_capture, down_capture = capture_ratios(portfolio_returns, benchmark_returns)
    m2_absolute, m2_alpha = m2_measure(portfolio_returns, benchmark_returns, risk_free)
    return {
        "information_ratio": safe_float(information_ratio(portfolio_returns, benchmark_returns)),
        "tracking_error": safe_float(tracking_error(portfolio_returns, benchmark_returns)),
        "active_return_annualized": safe_float(
            active_return(portfolio_returns, benchmark_returns).mean() * 252
        ),
        "hit_rate": safe_float(hit_rate(portfolio_returns, benchmark_returns)),
        "max_drawdown": safe_float(max_drawdown(portfolio_returns)),
        "max_drawdown_duration_days": max_drawdown_duration_days(portfolio_returns),
        "ulcer_index": safe_float(ulcer_index(portfolio_returns)),
        "sharpe": safe_float(sharpe_ratio(portfolio_returns, risk_free)),
        "benchmark_sharpe": safe_float(sharpe_ratio(benchmark_returns, risk_free)),
        "sortino": safe_float(sortino_ratio(portfolio_returns, risk_free)),
        "calmar": safe_float(calmar_ratio(portfolio_returns)),
        "omega": safe_float(omega_ratio(portfolio_returns)),
        "skewness": safe_float(skewness(portfolio_returns)),
        "kurtosis": safe_float(kurtosis(portfolio_returns)),
        "historical_var_95": safe_float(historical_var(portfolio_returns)),
        "historical_cvar_95": safe_float(historical_cvar(portfolio_returns)),
        "jensens_alpha": safe_float(alpha),
        "beta": safe_float(beta),
        "up_capture": safe_float(up_capture),
        "down_capture": safe_float(down_capture),
        "appraisal_ratio": safe_float(appraisal_ratio(portfolio_returns, benchmark_returns, risk_free)),
        "correlation": safe_float(correlation_to_benchmark(portfolio_returns, benchmark_returns)),
        "r_squared": safe_float(r_squared(portfolio_returns, benchmark_returns)),
        "treynor_ratio": safe_float(treynor_ratio(portfolio_returns, benchmark_returns, risk_free)),
        "m2_absolute": safe_float(m2_absolute),
        "m2_alpha": safe_float(m2_alpha),
    }
