# Future ideas: a plan for each part

A prioritized list of what would make this terminal more institutional-grade next, beyond what's
already in [ROADMAP.md](ROADMAP.md)'s "Next up" section. Compiled from auditing the current
codebase plus web research on what comparable institutional platforms (Bloomberg PORT, BlackRock
Aladdin, MSCI BarraOne) and current (2025-2026) quant-research practice actually do. Each entry
has what it is, why it matters, and a concrete plan — not just a name-drop.

---

## 1. Stress testing & scenario analysis

**What**: Apply a defined shock — historical (2008 GFC, 2020 COVID crash, a 2022-style rate
shock) or hypothetical (rates +100bp, -30% equity gap) — to the *current* portfolio's actual
weights/factor exposures and project the resulting loss/drawdown, instead of only ever looking
backward at what already happened in the exact backtest window.

**Why**: Every institutional risk platform has this (Bloomberg PORT, BarraOne, Aladdin) — it's
the standard answer to "what happens to this book in a crisis," and it's a fundamentally
different question from a backtest's realized P&L: a backtest tells you what *did* happen over
a chosen window; a stress test tells you what *would* happen to today's book under a scenario
that may not appear in that window at all.

**Concrete constraint worth flagging now, not after building this**: this account's cached
Norgate history only goes back to ~2024-07-25 (see [DATA.md](DATA.md)) — we cannot literally
replay 2008 or 2020 price paths from our own cache today. Two ways around that:
1. Scale/shock the portfolio's current risk factors parametrically (e.g. "apply a 3-standard-
   deviation move using the current shrinkage covariance," "apply a flat -30% to equity beta
   exposure") rather than replaying an exact historical path — works with any data window.
2. If/when a deeper-history Norgate plan or a supplementary historical price source is
   available, add literal historical-scenario replay as a second mode.

**Plan**: `analytics/stress_testing.py` with a `StressScenario` (name, per-factor or flat shock)
and `apply_scenario(weights, covariance, scenario) -> projected_loss`; a small library of
built-in scenarios (rate +100bp, equity -20%/-30%, vol spike to 40%) to start, parametric-only
until real historical depth is available. Surface as a new panel in Risk & Optimization: pick a
scenario, see the projected P&L impact on the currently optimized allocation.

## 2. Black-Litterman view-based allocation

**What**: Instead of the optimizer only ever inferring expected returns from historical sleeve
performance (`mu = returns_frame.mean()`), let a PM express *views* ("I think Tech will
outperform by 3%, with this much confidence") and blend them with the market-implied
equilibrium return via Black-Litterman's Bayesian combination — the standard way institutional
managers (per research, notably at firms like Goldman Sachs and BlackRock) fold discretionary
conviction into a systematic optimizer without letting pure historical noise dominate.

**Why it fits here specifically**: this terminal already separates alpha sleeves from a beta
benchmark architecturally — Black-Litterman's "equilibrium return implied by market-cap weights"
concept maps naturally onto "the beta benchmark's implied return," with sleeve-level views as
the active tilts.

**Plan**: `analytics/black_litterman.py`: `equilibrium_returns(benchmark_cov, market_weights,
risk_aversion) -> pd.Series`, `blend_views(equilibrium, views, view_uncertainty, cov) ->
pd.Series` (the standard BL posterior mean formula). Wire as a third mode in `/risk/optimize`
alongside `risk_aversion` and `target_tracking_error`, where a sleeve's "view" is an optional
expected-return override with a confidence the PM sets, rather than trusting the sample mean
blindly.

## 3. Michaud resampled efficient frontier

**What**: Michaud & Michaud's resampling technique — bootstrap-resample the return history many
times, re-solve the efficient frontier each time, and average the resulting weights — as a
robustness check against the current single-point-estimate frontier, which is well known to be
highly sensitive to estimation error in `mu` and `Sigma` (small input changes can swing
optimal weights wildly).

**Why**: directly addresses a real, well-documented weakness of the mean-variance optimizer
already in this codebase — the current `efficient_frontier` traces one point estimate's
frontier; a resampled version shows how much of that frontier is estimation noise vs. genuine
signal.

**Plan**: `analytics/optimizer.py::resampled_frontier(returns_frame, bounds, max_gross_leverage,
n_resamples=500) -> list[dict]` — bootstrap the return rows, re-run `mean_variance_weights` (or
`risk_budgeted_weights`) per resample, average. Moderate compute cost (500x re-solves) but
entirely offline/deterministic once the return history is in hand; a good candidate for a
background job rather than a synchronous API call, given it doesn't need to be interactive.

## 4. Sector/factor data + Brinson-Fachler attribution

**What**: Sync GICS sector/industry classification (`norgatedata.classification` — confirmed
available, not yet synced anywhere in this codebase) and use it for Brinson-Fachler attribution:
decompose active return into allocation effect (over/underweighting a sector vs. the benchmark),
selection effect (picking better names within a sector), and interaction — the standard way a
PM explains *why* a portfolio beat or missed its benchmark, not just *that* it did.

**Why**: this is the most commonly requested "explain the number" feature in every institutional
platform surveyed — an IR of 0.8 means little to a client without allocation-vs-selection
attribution behind it.

**Plan**: extend `sync_norgate_cache.py` with a `--sync-classifications` mode writing
`backend/data/cache/classifications/<symbol>.json` (sector/industry per symbol, refreshed
rarely since GICS classifications change infrequently). New `analytics/attribution.py`:
`brinson_fachler(portfolio_weights, benchmark_weights, sector_returns) -> dict[str, dict]`
(allocation/selection/interaction per sector). Surface in a new Overview/Risk panel.

## 5. A real factor risk model (beyond shrinkage covariance)

**What**: The Ledoit-Wolf shrinkage covariance just shipped is a legitimate, standard starting
point, but a statistical (PCA) or fundamental (sector/style) factor model is the natural next
step for ex-ante risk on larger universes — it decomposes risk into systematic (factor) and
idiosyncratic components, which is both more interpretable (which factor is actually driving my
tracking error?) and more stable out-of-sample for large N, small T situations than a raw
covariance estimate, shrunk or not.

**Plan**: start with a PCA statistical factor model (`analytics/factor_model.py`:
`fit_pca_factors(returns_frame, n_factors) -> (factor_returns, factor_loadings,
idiosyncratic_variance)`), since it needs no external classification data and is a
well-understood, mechanical next step from the shrinkage covariance already in place. A GICS
fundamental factor model (using #4's sector data) is a natural v2.

## 6. Effective breadth (Clarke/de Silva/Thorley)

**What**: the Fundamental Law's `breadth()` currently counts non-zero positions per rebalance
and annualizes by trading days — already documented in the code as overstating breadth under
daily rebalancing of the same names (yesterday's bet on AAPL and today's aren't independent
bets the way covering 50 distinct names would be). The Clarke-de Silva-Thorley effective-breadth
estimator adjusts for this autocorrelation.

**Plan**: `analytics/fundamental_law.py::effective_breadth(weights_history) -> float`, using
the autocorrelation of each position's weight series to discount serially-correlated bets. Do
this once the simple version has been validated against a few real strategies' realized IR (i.e.
check whether the simple v1's implied IR is systematically too optimistic vs. realized before
adding the more complex estimator).

## 7. Deeper ex-post metrics

`ex_post.py` has 7 metrics (IR, tracking error, active return, hit rate, max drawdown, Sharpe,
benchmark Sharpe). Standard additions, all mechanical given the daily return series already in
hand:
- **Sortino ratio** (downside deviation instead of full volatility in the denominator)
- **Calmar ratio** (annualized return / max drawdown)
- **Omega ratio** (probability-weighted ratio of gains to losses above/below a threshold)
- **Skew & kurtosis** (equity returns are not normal — this is the standard disclosure of that)
- **Historical VaR/CVaR** (empirical, not the parametric-normal version already in
  `ex_ante.py` — a check on whether the normal assumption is actually reasonable for this
  return series)
- **Jensen's alpha & beta** (CAPM regression of portfolio vs. benchmark returns)
- **Up/down-capture ratios** (average portfolio return in benchmark-up months vs. benchmark-down
  months, as a ratio — a common client-facing summary of "does this protect on the downside")
- **Appraisal ratio** (alpha / residual risk) — the direct empirical input a Treynor-Black-style
  active/passual combination would need; also the natural complement to the Fundamental Law
  panel already shipped.

## 8. Test coverage for the API layer + CI

Every engine/analytics module has unit tests (40 now), but nothing exercises the FastAPI routes
themselves (`api/backtest.py`, `api/portfolio.py`, `api/risk.py`, `api/universes.py`,
`api/data_coverage.py`) — a request/response schema mismatch or wiring bug wouldn't be caught.
There's also no CI (`.github/workflows`) — tests only run when someone remembers to run pytest
locally. Both are mechanical to add (FastAPI's `TestClient` for the former, a standard
Python-test GitHub Actions workflow for the latter) and meaningfully reduce regression risk
given how much has changed in one session.

## 9. Live execution

`live/execution.py` is still just the `ExecutionAdapter` protocol — no broker/API has been
chosen. This is the biggest remaining gap between "backtest terminal" and "the same code path
trades live," which is the architectural premise stated in ARCHITECTURE.md. Needs a broker
decision (Interactive Brokers via `ib_insync`/`ibapi` is the most common choice for a
retail-accessible but institutional-capable API) before this can move past the protocol stage.

## 10. Smaller consistency fixes
- Settings' "Universe watchlist" field still stores the full watchlist name
  (`"S&P 500 Current & Past"`) rather than the bare index-name convention `UniversePicker` uses
  everywhere else now.
- Portfolio Builder / Risk & Optimization sleeve symbol fields (`AAPL,MSFT`) are free text with
  no validation against the (now fully synced) symbol universe — a typo silently produces an
  empty/degenerate result. A symbol-typeahead (same pattern as `UniversePicker`) would catch
  this at input time instead.
- Multi-benchmark comparison (compare a sleeve against more than one benchmark at once) —
  currently every endpoint takes exactly one `benchmark_symbol`.

---

## Suggested sequencing

| Tier | Items | Why here |
|---|---|---|
| Quick, high-value, low-risk | #7 (deeper ex-post metrics), #10 (consistency fixes), #8 (API tests + CI) | Mechanical, additive, no architecture change, meaningfully de-risks everything already shipped |
| Medium build | #6 (effective breadth), #2 (Black-Litterman), #3 (Michaud resampling) | Extend the Fundamental Law / risk-budgeting work already in place, moderate new code |
| Larger build, needs new data | #4 (GICS sync + Brinson-Fachler), #5 (factor risk model), #1 (stress testing) | Needs a new data sync (#4) or a materially new analytics module (#1, #5) |
| Biggest, needs an external decision | #9 (live execution) | Blocked on choosing a broker/API before any code is worth writing |

Sources consulted: [Bloomberg PORT / Aladdin / BarraOne feature comparison](https://gitnux.org/best/institutional-portfolio-management-software/),
[Brinson-Fachler attribution](https://www.neoxam.com/datahub/performance-attribution-brinson-fachler-method-explained/),
[Black-Litterman in institutional practice](https://www.investglass.com/mastering-portfolio-optimization-with-the-black-litterman-model/),
[Michaud resampled efficiency](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC8066266/),
[stress testing / scenario analysis best practice](https://ryanoconnellfinance.com/stress-testing-scenario-analysis/).
