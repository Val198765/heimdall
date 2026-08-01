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

## 2. Black-Litterman view-based allocation — superseded by #16 (2026-07-29)

Shipped 2026-07-26 as a `return_model` toggle, then removed and replaced by the generalized
Treynor-Black combination (#16 below) on 2026-07-29: Treynor-Black needed no market-cap
equilibrium workaround (this terminal's sleeves already are the active bets, the benchmark
already is the passive core) and produces its own weights + skill diagnostics (alpha, beta,
residual risk) instead of just an alternate expected-return estimate. See
`docs/ROADMAP.md` §M and `analytics/treynor_black.py`.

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

## 11. Days-to-liquidate (3% of 30-day ADV) — done (2026-07-30)

**Shipped**: `analytics/liquidity.py` implements exactly this plan. See ROADMAP.md §N.

**What**: per-position (and portfolio-level, worst-case-position) estimated days required to
exit at a capped participation rate — the industry-standard convention is "no more than X% of a
name's own trailing average daily volume per day," commonly 3% for a liquidity-conscious
institutional book (more aggressive desks run 10-20%, but 3% is the conservative default worth
shipping first). `days_to_liquidate = position_shares / (0.03 * ADV_30d_shares)`.

**Why**: this is one of the first questions any institutional allocator asks in due diligence —
"if I need my money back, how fast can you actually get out without moving the market against
yourself?" It's a different question from the cost model's slippage bps (which prices *impact*
of a given trade) — this prices *time*, which matters independently (a redemption notice period,
a risk-limit breach that needs unwinding fast, a fund closure). None of the existing analytics
(cost model, stress testing) answer it today.

**Data check, confirmed available**: `volume` is already a synced column in the Norgate feed/cache
(`backend/app/data/norgate_feed.py`, `"Volume": "volume"`) — no new sync needed, unlike #4's GICS
classifications which needed a new `--sync-classifications` mode.

**Plan**: `analytics/liquidity.py::days_to_liquidate(weights, nav, bars_by_symbol, participation_rate=0.03, adv_window=30) -> dict[str, float]` —
for each held symbol, compute trailing `adv_window`-day average `volume`, convert the position's
dollar weight to a share count via NAV and the symbol's current price, divide by
`participation_rate * ADV`. Surface as a new column in whatever per-position weight/holdings view
exists (Portfolio Builder's sleeve view, or a new panel), plus a portfolio-level summary stat
("worst single-name days-to-liquidate" and "% of NAV liquidatable within 5 days" are the two
numbers a PM/allocator actually wants at a glance). Cheap: one rolling-mean per symbol, no
optimizer or covariance work involved — a good candidate for the "quick, high-value" tier.

## 12. Factor exposure drift monitoring — done (2026-07-30)

**Shipped**: `analytics/attribution.py::sector_exposure_over_time` implements exactly this plan,
reusing the existing Brinson-Fachler weights-history/sector-map inputs. See ROADMAP.md §N.

**What**: track a sleeve's or blended portfolio's style/sector tilts *over time* across
rebalances — not just the single point-in-time Brinson-Fachler snapshot (#4, shipped) or the
single-period ex-ante risk figures, but a time series showing whether the book's actual exposures
are holding steady or drifting away from what was pitched/expected.

**Why**: "style drift" (a value manager quietly becoming a growth manager, a market-neutral book
accumulating net beta) is one of the most common institutional red flags, and it's invisible in a
single end-of-window backtest summary — it only shows up by looking at the *path*, not the
endpoint. An allocator running ongoing due diligence on an existing manager checks this
continuously; this terminal currently has no time-series exposure view at all, only end-of-window
aggregates.

**Plan**: reuse the sector weights already computed per rebalance day inside
`brinson_fachler_over_time`'s inputs (`weights_history` + `sector_map`) rather than building a new
data path — `analytics/attribution.py::sector_exposure_over_time(weights_history, sector_map) ->
pd.DataFrame` (sector x day matrix of portfolio weight, cheap: a single `groupby(sector_of).sum()`
per day, same vectorization pattern already used in `brinson_fachler_over_time`). For a factor
(not just sector) view, correlate the sleeve's daily returns on a rolling window against a small
basket of style-proxy ETFs/indices (see #13 below — the two ideas share the same "rolling
correlation to a reference basket" machinery, worth building once and reusing). Surface as a
stacked-area or line chart per sector/factor over the backtest window, flagging (visually, e.g. a
threshold band) when a tilt moves outside some tolerance band from its start-of-window value.

## 13. Correlation & crowding risk vs. known factor indices — done (2026-07-30)

**Shipped**: `analytics/crowding.py::factor_correlations` implements exactly this plan, and its
`DEFAULT_FACTOR_PROXIES` basket is reused by Treynor-Black's (#16) factor-adjusted alpha too.
See ROADMAP.md §N.

**What**: rolling correlation of a sleeve's (or blended portfolio's) daily returns against a small
basket of known factor/style benchmarks — Momentum, Value, Quality, Low-Vol, Size — to answer "is
this strategy actually doing something differentiated, or is it just a relabeled bet on a factor
everyone already owns?"

**Why**: this is the standard "crowding" question an allocator building a multi-manager book asks
before adding a new sleeve — a manager with a great standalone Sharpe who turns out to be 0.9
correlated with a widely-held factor index adds far less diversification value than the headline
number suggests, and crowded factor trades are also the ones most prone to synchronized unwinds
(the August 2007 quant crash is the canonical cautionary example). This terminal already computes
correlation/R² against the *chosen benchmark* (`ex_post.py`'s `correlation`/`r_squared`, shipped)
but nothing against a broader factor-index basket independent of whatever single benchmark a run
happens to specify.

**Plan**: a small hardcoded (initially) basket of proxy ETFs already coverable by the existing
Norgate symbol sync — e.g. `MTUM` (momentum), `VLUE` (value), `QUAL` (quality), `USMV` (low-vol),
`IWM`/`IWB` (size) — no new data source needed, same `compare_benchmark_symbols` mechanism
`/backtest/run` etc. already has for arbitrary extra symbols. `analytics/crowding.py::factor_correlations(returns, factor_returns_frame, window=63) -> pd.DataFrame` —
rolling (not just full-window point-estimate) correlation per factor, since a static full-window
number can hide a strategy that only recently became crowded. Surface as a small correlation
table (full-window) plus an optional rolling-correlation chart, in the same
"Additional Benchmark Comparisons" family already in `BacktestResultPanel` rather than a wholly
separate UI section.

## 14. Formal tear sheet / PM letter export — done (2026-07-30)

**Shipped**: option 2 (server-generated), not the browser-print stub sketched as option 1 below —
`reporting/tear_sheet.py` renders real PDF (`reportlab` + `matplotlib`) and multi-sheet Excel
(`openpyxl`), wired to download buttons on `/backtest/run`, `/portfolio/backtest`, and
`/risk/optimize`. See ROADMAP.md §N.

**What**: a one-click, print/PDF-ready export of the standard institutional performance
tear sheet — the stat block (returns, Sharpe, IR, drawdown, the ex-post metrics already
computed), the equity curve, the cost waterfall, sector attribution — bundled into a document a
PM can actually hand to an LP or send in a quarterly letter, instead of only ever living in the
interactive UI.

**Why**: every institutional platform surveyed (Bloomberg PORT, Aladdin) treats a formatted,
shareable report as a first-class deliverable, not an afterthought — the numbers this terminal
already computes are institutional-grade, but they're currently only consumable by someone
looking at the screen. LP reporting, board decks, and compliance recordkeeping all need a static,
dated artifact, not a live dashboard.

**Plan**: two viable approaches, worth deciding rather than defaulting silently:
1. **Browser print stylesheet** — a `@media print` CSS pass on the existing result panels (hide
   nav/controls, force light background, paginate sensibly) plus a "Print / Save as PDF" button
   that calls `window.print()`. Zero new dependencies, works with data already on the page,
   but limited layout control and no server-side archival copy.
2. **Server-generated PDF** — a new `/reports/tear-sheet` endpoint that takes a backtest/blend
   result and renders a fixed-layout PDF (e.g. via `weasyprint` rendering an HTML/Jinja template,
   or a charting library that emits static images server-side for the equity curve). More work,
   but produces an archivable file independent of the browser and a consistent look regardless of
   what the live UI currently renders.
Start with (1) as the fast, low-risk version; revisit (2) if a durable/archival copy becomes an
actual requirement (which likely also means #15's blotter, below, since both want durable
records).

## 15. Trade blotter / audit trail persistence — done (2026-07-30)

**Shipped**: `core/blotter_store.py` implements exactly this plan (append-only, one entry per
rebalance decision), written from the live execution adapter. See ROADMAP.md §N.

**What**: a durable, append-only record of every rebalance decision made — target weights
computed, symbols/quantities implied, timestamp, which strategy/sleeve/portfolio produced it —
persisted to disk/DB rather than existing only transiently in an API response.

**Why**: two distinct needs converge here. First, compliance/audit: any real fund needs to be able
to answer "what did the book look like on date X, and why" after the fact, not just reconstruct it
by re-running a backtest (which assumes the code and data haven't changed since). Second, and now
more urgent given the IBKR paper-trading connection that just shipped (`Add IBKR paper-trading
connection, holdings-aware rebalancing, and Live Trading terminal`): live trading actually places
orders with real (if paper) consequences, and currently has no persisted record separate from
whatever IBKR's own account history shows — a post-mortem on "why did the live adapter do X on
date Y" currently has nowhere durable to look on this side of the integration.

**Plan**: extend the existing lightweight JSON-file persistence pattern this codebase already uses
for the strategy/portfolio/weighting-script libraries (`backend/data/*.json` via
`core/*_store.py`) rather than introducing a new database dependency — `core/blotter_store.py`
append-only, one entry per rebalance decision: `{timestamp, source (backtest/live), strategy_id,
portfolio_id, target_weights, implied_orders, nav_at_decision}`. Write a blotter entry from
`BacktestEngine.run` when running in live mode (not backtest, to avoid bloating it with every
historical backtest run — a `record_blotter: bool` flag) and from the live execution adapter
(`live/execution.py` — the natural integration point for this, since it's the layer that already
knows what orders it actually placed). Surface as a simple paginated table in a new
`/live` blotter panel or Settings sub-page: date, source, symbol, target weight → resulting
order. Read-only from the UI (no edit/delete — audit trails should not be mutable by design).

## 16. Generalized (multi-factor) Treynor-Black active/passive combination — done (2026-07-29)

**What**: combine a passive core holding (the benchmark layer) with *several* actively-managed
sleeves at once, weighted by a closed-form solve over factor-adjusted alpha and residual risk —
the generalized, multi-sleeve extension of the classical single-asset Treynor-Black model.
Plain single-asset Treynor-Black breaks the moment there's more than one active sleeve (which is
the normal case here, not the exception): it assumes sleeve residuals are uncorrelated, and it has
no way to tell genuine stock-picking skill apart from an unhedged style tilt (a "high-alpha" L/S
sleeve that's secretly just an unhedged small-cap momentum bet).

**Why this is a better fit than plain Treynor-Black or Black-Litterman for this codebase
specifically**: this terminal's alpha/beta architecture (`README.md`'s "Why" section) already
maps the passive core onto the benchmark layer and each sleeve onto an active bet — no market-cap
equilibrium workaround needed (Black-Litterman's approach, and the reason `black_litterman.py`
needed the equal-weighting proxy in the first place). The generalized version's required pieces are
mostly already shipped or straightforward extensions of what's shipped:
- **Factor-adjusted alpha** (Step 1): regress each sleeve's returns on a factor basket instead of
  reading `mu = returns_frame.mean()` at face value — the same proxy-ETF basket #13's crowding
  check already fetches (Momentum/Value/Quality/Low-Vol/Size) is a reasonable starting factor set,
  no new data source needed.
- **Residual covariance `Σ_ε`** (Step 2): `analytics/ex_ante.py`'s Ledoit-Wolf shrinkage
  covariance is already the right shape of estimator, just needs to run on regression residuals
  instead of raw returns.
- **Unconstrained active weights `w_A = Σ_ε⁻¹ α`** (Step 3): a straightforward `numpy.linalg.solve`
  call, mechanically similar to what `mean_variance_weights` already does.
- **Rescale to a tracking-error budget** (Step 4.1): `target_tracking_error` mode already does
  conceptually the same rescaling step against forecasted TE.
- **Neutralize aggregate active beta against the core allocation** (Step 4.2): new — `w_core = 1 -
  Σ w_k * β_k` using each sleeve's factor-model market beta from Step 1.

Handles the sleeve types Simple Treynor-Black can't: market-neutral L/S (β≈0, ignored cleanly
since the formula only cares about α/residual risk), short-only equity (negative β but positive α
still gets allocated correctly), and correlated active bets (two sleeves both stock-picking inside
tech get the correlation-aware haircut `Σ_ε⁻¹` naturally applies, instead of over-concentrating).

**Shipped**: `analytics/treynor_black.py` implements exactly this plan —
`factor_adjusted_alpha(sleeve_returns, factor_returns) -> (alpha, betas, residuals)` (OLS per
sleeve against the benchmark as the market factor plus `crowding.DEFAULT_FACTOR_PROXIES`),
`residual_covariance(residuals) -> pd.DataFrame` (Ledoit-Wolf shrinkage reused from
`ex_ante.py`), `optimal_active_weights(alpha, residual_cov, bounds, max_gross_leverage,
target_tracking_error) -> pd.Series` (Steps 3-4.1, implemented as a thin wrapper over
`optimizer.risk_budgeted_weights`), `core_allocation(active_weights, market_betas) -> float`
(Step 4.2, reported as a diagnostic — there's no synthetic benchmark-holding slot in the sleeve
weights dict to actually invest it in). Wired as a fifth `optimize_mode` (`"treynor_black"`) in
`/risk/optimize`, replacing Black-Litterman (#2) entirely — not available for the walk-forward
endpoint yet (same scope Black-Litterman had).

---

## Suggested sequencing

| Tier | Items | Why here |
|---|---|---|
| Quick, high-value, low-risk | #7, #10, #8, #11 — all done | Mechanical, additive, no architecture change, no new data sync needed |
| Medium build | #6, #2 (superseded by #16), #3, #13 — all done | Extend the Fundamental Law / risk-budgeting work already in place, moderate new code |
| Larger build, needs new data | #4, #1, #12 — done; #5 (factor risk model) still open | #4/#1/#12 shipped; #5 (PCA/fundamental factor model beyond shrinkage covariance) is the one item in this tier not yet built |
| Reporting / durability | #14, #15 — done | Both shipped 2026-07-30 (see ROADMAP.md §N) |
| Biggest, needs an external decision | #9 (live execution) | Mostly done — IBKR paper-trading connection now shipped (see ROADMAP.md); remaining gap is hardening, not the broker decision |

Only #5 (factor risk model) and #9's hardening remain genuinely open as of 2026-07-31 — see
ROADMAP.md's "Next up" for the current punch list.

Sources consulted: [Bloomberg PORT / Aladdin / BarraOne feature comparison](https://gitnux.org/best/institutional-portfolio-management-software/),
[Brinson-Fachler attribution](https://www.neoxam.com/datahub/performance-attribution-brinson-fachler-method-explained/),
[Black-Litterman in institutional practice](https://www.investglass.com/mastering-portfolio-optimization-with-the-black-litterman-model/),
[Michaud resampled efficiency](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC8066266/),
[stress testing / scenario analysis best practice](https://ryanoconnellfinance.com/stress-testing-scenario-analysis/).
