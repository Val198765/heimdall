# Roadmap: institutional-grade upgrade

This document tracks the institutional-grade upgrade work end to end: what's shipped, and
what's next. See [ARCHITECTURE.md](ARCHITECTURE.md) for how the system is built and
[DATA.md](DATA.md) for what's in the Norgate data layer.

---

## Status: Phase 0 + most of Phase 1/2 shipped

### A. Strategy Console → integrated backtest — done
Console has a "Run backtest" mode alongside the weights-only run, sharing a
`BacktestResultPanel` component with Overview/Portfolio Builder/Risk & Optimization instead of
four hand-duplicated result blocks. Overview also gained a strategy picker (dropdown + clickable
library cards) — it no longer only runs one hardcoded demo.

### B. Fundamental Law + risk-budgeted layering — done
- `analytics/fundamental_law.py`: information coefficient (cross-sectional rank correlation vs.
  forward returns), breadth (v1: non-zero positions per rebalance, annualized — documented as
  overstating breadth under daily rebalancing of the same names), transfer coefficient
  (constraint drag), and the `IR ~= IC * sqrt(BR) * TC` combinator.
- `analytics/ex_ante.py`: real Ledoit-Wolf (2004) shrinkage covariance (was a
  `NotImplementedError` stub), plus `forecast_tracking_error`/`forecast_var`/`forecast_cvar`
  against it.
- `analytics/optimizer.py::risk_budgeted_weights`: maximize expected return subject to
  forecasted tracking error <= a budget the user sets, instead of trading return against
  variance via a bare `risk_aversion` scalar.
- `/risk/optimize` now supports both modes (`risk_aversion` legacy mean-variance, or
  `target_tracking_error` risk-budgeted) and returns ex-ante TE/VaR, the cross-sleeve transfer
  coefficient, and per-sleeve IC/breadth/implied-IR. Risk & Optimization's frontend has a mode
  toggle and a Fundamental Law table.
- **Known limitation, not hidden**: IC is `None` for equal-weight in/out strategies (no
  cross-sectional conviction dispersion to correlate) — the "Dow Momentum (proportional
  conviction)" example strategy is the one that actually exercises it meaningfully.

### C/D. Mini time-series database + performance — done
- `DuckDBFeed` ([timeseries_db.py](../backend/app/data/timeseries_db.py)): bulk multi-symbol
  reads as one SQL scan over the Parquet cache instead of one file open per symbol.
- `precompute_slice_positions`/`LazyBars` ([engine/strategy.py](../backend/app/engine/strategy.py)):
  replaced ~125,000 per-symbol-per-day `.loc[:day]` label lookups with vectorized `searchsorted`
  + **lazy** slicing — a symbol's history is only sliced if the strategy actually reads it.
  Net effect on a real S&P 500 backtest: weights-only run 7.5s -> ~1s (13x), full backtest
  18.6s -> 0.8s (23x) for an equal-weight strategy that never touches bar values; a
  worst-case strategy that reads every symbol's full history every day is still at least as
  fast as the old eager approach.
- Membership matrix and bar data loaded once per run instead of once per trading day.

### Data coverage — done
- All ~15,900 US equity symbols (live + delisted) and 12 major index memberships (Dow, S&P
  100/500/MidCap400/SmallCap600/Composite1500, Nasdaq 100/Composite, NYSE Composite, Russell
  1000/2000/3000) are synced.
- `scripts/sync_norgate_cache.py` is incremental by default (only re-fetches a trailing
  lookback window per symbol, never a full re-pull) and never destructive (a delisted symbol or
  a name that drops off a watchlist stays in the cache — see [DATA.md](DATA.md)).
- `GET /data-coverage` + a Settings-page panel surface cache freshness instead of that being
  invisible until a backtest fails on a miss.

### Dividends, splits, whole shares, cash/leverage — done
- Switched the Norgate feed from `TOTALRETURN` to `CAPITAL` adjustment: `close` is split-only
  adjusted (continuous across a split boundary) and dividends are real, dated cash amounts
  (`dividend` column) rather than silently reinvested into the price. The standard
  continuous-weight engine adds dividend income back into its own return calculation
  explicitly, so it stays total-return-correct.
- `engine/share_accounting.py` (`whole_shares=True` on `BacktestEngine.run`): real integer
  share positions; a dividend is recognized in NAV the day it's paid but not *redeployed* until
  the next rebalance; splits need no explicit handling since the adjusted price already absorbs
  them (verified this the hard way — applying `split_ratio` to share counts on top of an
  already-adjusted price double-counts the split, see the module's docstring).
- `min_cash_pct` (cash floor) and `max_gross_leverage` (gross exposure cap, funded by
  negative/borrowed cash beyond 1.0x) — both exposed in the Strategy Console UI and verified
  against real AAPL dividend dates and a real 2x-leveraged SPY strategy (financing cost showed
  up correctly via the existing cost model).

### Example strategies — done
Four saved to the library, deliberately more complex than a plain equal-weight demo: 2x daily-
reset leveraged SPY, 200-day trend rotation across the Dow, a 10%-vol-target overlay, and a
proportional-conviction (not equal-weight) Dow momentum sleeve — the last one is what actually
exercises the Fundamental Law's IC calculation meaningfully.

### Misc fixes
- `risk_free_rate` was a persisted Settings value shown in the UI but never actually used in any
  Sharpe calculation — now threaded through properly everywhere `compute_metrics` is called.
- `AllocationDial` replaced (was a fiddly hand-rolled radial drag control) with a plain
  `<input type="range">` — click-to-position, drag, and keyboard arrows all work now.
- Removed the unused/never-wired `JMTLBlendedFeed` stub and every reference to it.
- 36 backend tests (was 21), covering the new share-accounting, ex-ante, fundamental-law, and
  optimizer modules.

### E. Historical US risk-free rate series — done, confirmed live
`scripts/sync_risk_free_rates.py` pulls `%3MTCM` (3-Month Treasury Constant Maturity rate) from
Norgate — same connection as the price/universe data, no separate API key — and forward-fills
it into one daily series at `backend/data/cache/rates/risk_free_rate_daily.parquet` (history
depth depends on the local Norgate Data Updater license; see
[DATA.md](DATA.md#risk-free-rate-cache)). `ex_post.py`'s Sharpe/Sortino and
`engine/backtest.py`'s financing-cost calculation both now use the real historical rate for
each date instead of one flat Settings scalar for the whole backtest, falling back to the flat
value exactly as before when unsynced. A one-time backfill by design — no scheduled refresh.
Settings page shows a sync-status indicator (`GET /settings/risk-free-rate-status`).

### New example strategies — done
Three more saved to the library, complementary to the existing four (leverage/vol-target/trend/
proportional-momentum): **12-1 Momentum**, **Short-Term Reversal**, and **Low-Volatility
Anomaly** (all on S&P 100), the three most-cited cross-sectional equity factors. Backtested
2024-07-25→2026-07-24 with monthly rebalancing: momentum and reversal both showed positive IR
(0.33, 0.48) vs. SPY; low-vol showed negative excess return over this specific window — expected,
since the anomaly typically lags in a strong momentum-driven bull market, not a bug.

### Rebalance-frequency fix — done
`rebalance_frequency` (`"daily"`/`"weekly"`/`"monthly"`) was a dead Settings field — persisted,
shown in the UI, never read by the backtest engine, so every backtest rebalanced daily
regardless of the selection. `BacktestEngine.run` now only calls the strategy on scheduled
rebalance days (see [ARCHITECTURE.md](ARCHITECTURE.md#the-timing-model-no-lookahead-by-construction)),
wired through `/backtest/run`, `/portfolio/backtest`, and `/risk/optimize`. 6 new tests confirm
call frequency and turnover actually drop under weekly/monthly.

### Fundamental data — investigated, not built
Norgate's `fundamental()`/`sharesoutstanding()`/`sharesfloat()` are current-snapshot-only (no
historical time series) and `financial_summary()` is free text, not structured numerics — see
[DATA.md](DATA.md#fundamental-data--investigated-not-usable-for-backtesting) for why this makes
them unsuitable for point-in-time backtesting without lookahead bias. Not built out; flagged so
this isn't re-investigated as a false opportunity later.

---

### F–I, L. Quick-win tier from docs/FUTURE_IDEAS.md — done (2026-07-26)
- **F. Universe-picker / Settings consistency**: Settings' watchlist field now defaults to the
  bare index name (`"S&P 500"`) and uses `UniversePicker` itself instead of free text —
  `universe_watchlist` was never actually read by any backtest path (a pure orphaned UI field),
  so this was a display-only fix, not a behavior change.
- **G. Deeper ex-post metrics**: `ex_post.py` grew from 7 to 18 metrics — Sortino, Calmar,
  Omega, skew/kurtosis, historical VaR/CVaR (95%), Jensen's alpha/beta (CAPM regression),
  up/down-capture, and appraisal ratio (alpha / residual risk). All wired through
  `compute_metrics`, the `Metrics` API schema, and a new stat-tile block in
  `BacktestResultPanel`.
- **H. Test coverage for the API layer + CI**: `TestClient`-based tests now exercise
  `api/backtest.py`, `api/portfolio.py`, `api/risk.py`, `api/universes.py`,
  `api/data_coverage.py`, and the new `api/symbols.py` (24 new tests, hermetic — a synthetic
  `FakeFeed` fixture in `tests/conftest.py` means none of them touch live Norgate or the local
  DuckDB cache). `.github/workflows/tests.yml` runs backend pytest (windows-latest, since
  `norgatedata` is Windows-only) and frontend typecheck+lint (ubuntu-latest) on push/PR.
- **I. Effective breadth**: `fundamental_law.py::effective_breadth` discounts the naive
  per-rebalance active-position count by each symbol's lag-1 weight autocorrelation (Bartlett/
  Quenouille AR(1) effective-sample-size correction) — a position held unchanged for weeks now
  scores far below its naive bet count. Surfaced alongside naive breadth in `/risk/optimize`'s
  Fundamental Law table.
- **L. Strategy lookback pre-roll**: `BacktestEngine.run`/`run_strategy_code` accept a
  `lookback_days` (calendar days) parameter that pre-rolls price history fetched before
  `start`, so a signal needing e.g. 273 days of lookback has real data on day one instead of
  empty weights. Also added a hard error ("empty weights on every rebalance day") instead of
  silently returning a no-op backtest when a strategy's lookback genuinely exceeds the window.
  Exposed in the Strategy Console UI and threaded through the portfolio-blend/optimizer sleeve
  specs too.

### Multi-benchmark comparison + symbol typeahead — done (2026-07-26)
- `/backtest/run`, `/portfolio/backtest`, and `/risk/optimize` all accept an optional
  `compare_benchmark_symbols: list[str]` — computes net-return cumulative series + the full
  ex-post metrics package against each extra symbol, without disturbing the single required
  `benchmark_symbol` every other metric (IR, TE, alpha) is still anchored to. Rendered as an
  "Additional Benchmark Comparisons" table in `BacktestResultPanel`.
- New `GET /symbols?q=&limit=` endpoint (reads the same sync manifest `data_coverage.py`
  already surfaces) backs a new `SymbolTypeahead` component — debounced per-token autocomplete
  plus a "no cached symbol matches" warning, wired into the Strategy Console, Portfolio
  Builder, and Risk & Optimization sleeve symbol fields in place of unchecked free text.

### J. Sector/factor data + attribution — done
`norgatedata.classification` (GICS sector/industry) is synced via `sync_norgate_cache.py
--sync-classifications`. `analytics/attribution.py` implements Brinson-Fachler (allocation/
selection/interaction vs. a benchmark's sector weights), surfaced in a frontend panel.

### M. Stress testing, Treynor-Black, Michaud resampling — done (2026-07-26, Treynor-Black replaced Black-Litterman on 2026-07-29)
The larger-build tier from `docs/FUTURE_IDEAS.md` (#1, #3, #16):
- **Stress testing** (`analytics/stress_testing.py`): parametric-only (this account's cache only
  goes back to ~2024-07-25, so no literal historical-path replay) — equity shock (-20%/-30% on
  net exposure), a vol-spike rescaling of the shrinkage covariance (re-prices 1-day parametric
  VaR at a target annualized vol), and a rate shock (+100bp against whatever fraction of NAV is
  currently financed on margin). Always computed and returned from `/risk/optimize` alongside
  the chosen allocation — no extra round trip needed since it's cheap.
- **Treynor-Black** (`analytics/treynor_black.py`): originally shipped as Black-Litterman (a
  `return_model` toggle blending an equal-weight-equilibrium prior with PM-set views), replaced
  2026-07-29 by the generalized multi-sleeve Treynor-Black combination from
  `docs/FUTURE_IDEAS.md` #16 — a better architectural fit since this terminal's sleeves already
  are the active bets and the benchmark already is the passive core, with no market-cap
  equilibrium workaround needed. `factor_adjusted_alpha` regresses each sleeve's returns on the
  benchmark (market beta) plus a style-proxy basket (Momentum/Value/Quality/Low-Vol/Size, the
  same basket the crowding check uses); `residual_covariance` reuses the Ledoit-Wolf shrinkage
  estimator on the regression residuals; `optimal_active_weights` solves the resulting alpha
  against a tracking-error budget by reusing `risk_budgeted_weights`; `core_allocation` reports
  (diagnostically — there's no synthetic benchmark-holding slot in the sleeve weights) the
  passive weight that would neutralize the active sleeves' aggregate market beta. Wired as a
  fifth `optimize_mode` (`"treynor_black"`), not a `return_model` toggle, since it produces its
  own weights rather than just an alternate `mu`.
- **Michaud resampling** (`analytics/optimizer.py::resampled_frontier`): bootstrap-resamples the
  sleeve return history, re-solves mean-variance per resample, reports the mean weight and its
  std across resamples — a direct measure of how much of the point-estimate allocation is
  estimation noise. Off by default (meaningfully more compute than the rest of the endpoint);
  toggled on via a checkbox + resample-count input in Risk & Optimization.

### K. Live execution — done (2026-07-31)
`live/execution.py`'s `IBKRExecutionAdapter` implements the `ExecutionAdapter` protocol against
Interactive Brokers (via `ibkr_client`), submitting to IB Gateway's paper-trading port only (see
`PaperGuardError`). See §N below for the trade-blotter/audit-trail integration built on top of it.

## Next up

### Engine audit punch list — mostly done (2026-07-29)
Worked through most of [ENGINE_ISSUES.md](ENGINE_ISSUES.md)'s prioritized punch list:
- `/portfolio/backtest` and `/risk/optimize` now support the same job/poll + progress-bar pattern
  `/backtest/run` already had (`POST .../start` + `GET .../{job_id}`), reporting "sleeve i of N" —
  `compute_sleeve_returns` takes an optional `progress_cb`. Both frontend pages poll and render a
  progress bar identical in style to the Strategy Console's.
- `brinson_fachler_over_time`'s per-day Python loop and the "Unclassified" sector's
  near-infinite `selection`/`interaction` blowup (division by a near-zero, not-quite-zero sector
  weight) were both already fixed in the prior sector-attribution vectorization pass — the latter
  hardened further this session with an explicit `_MIN_SECTOR_WEIGHT` floor in both the
  single-period and vectorized code paths.
- `BacktestResultPanel`'s chart-series arrays are now memoized (`useMemo`), and the Strategy
  Console has a UI tip nudging strategy authors toward `.iloc`/numpy over chained pandas calls in
  a per-symbol loop.

Still open from that list at the time: the efficient frontier's straight-line-by-construction
issue (needs a product decision on which fix direction, see ENGINE_ISSUES.md §6), parallelizing
sleeve execution, and per-strategy-parameter optimization through Walk-Forward — all three closed
out below in "Engine audit follow-through."

### N. Liquidity, crowding, factor drift, tear sheet, blotter — done (2026-07-30)
The five items queued 2026-07-29 (see [FUTURE_IDEAS.md](FUTURE_IDEAS.md) #11–15 for the original
research) all shipped:
- **Days-to-liquidate** (`analytics/liquidity.py`): per-position and portfolio-level estimated
  exit time at 3% of 30-day ADV.
- **Correlation & crowding risk** (`analytics/crowding.py`): rolling correlation vs. a
  Momentum/Value/Quality/Low-Vol/Size proxy-ETF basket (`DEFAULT_FACTOR_PROXIES`), reused by
  Treynor-Black's factor-adjusted alpha (§M) as its factor basket too.
- **Factor exposure drift**: sector-exposure-over-time reuses the existing Brinson-Fachler
  weights-history/sector-map inputs, no new data path.
- **Formal tear sheet export**: real PDF (`reportlab` + `matplotlib`) and multi-sheet Excel
  (`openpyxl`) generation — not the browser-print stub originally sketched as option 1 — wired to
  download buttons on `/backtest/run`, `/portfolio/backtest`, and `/risk/optimize`. New ex-post
  metrics (Treynor ratio, M², max-drawdown duration) and analytics (trailing return horizons,
  monthly returns table, TTM dividend yield, top holdings, per-symbol return contribution) feed
  it.
- **Trade blotter / audit trail** (`core/blotter_store.py`): append-only, one entry per rebalance
  decision (`timestamp`, `source`, `strategy_id`, `portfolio_id`, `target_weights`,
  `implied_orders`, `nav_at_decision`), written from the live execution adapter now that IBKR
  paper trading places real (if paper) orders.

254 backend tests passing (was 218 at Phase 0/1/2 close-out).

### Engine audit follow-through — done (2026-07-31)
The three items still open in [ENGINE_ISSUES.md](ENGINE_ISSUES.md)'s punch list after the
2026-07-29 pass:
- **Efficient frontier straight-line fix**: `optimizer.py::mean_variance_weights` gained a
  `full_investment` flag (`sum(w) == max_gross_leverage` equality) used only by
  `efficient_frontier`, breaking the scale-invariance that collapsed the sweep to a ray from the
  origin — fix direction #1 from §6, chosen over reframing around `target_volatility` or just
  relabeling the chart. The Risk & Optimization frontier panel now also states plainly that it's
  a full-investment sweep, distinct from the cash/leverage-flexible allocation solved above it.
- **Sleeve-execution parallelization**: measured both approaches on a real 5-sleeve S&P 100
  blend before deciding anything — see §3/§8 of [ENGINE_ISSUES.md](ENGINE_ISSUES.md) for the
  numbers. Threading gave no real speedup (the per-day strategy loop is GIL-bound Python, and
  losing the shared `data_cache` outweighed whatever numpy-release benefit threading offered).
  Multiprocessing genuinely parallelizes that CPU-bound loop (~2.2x wall-clock in the measured
  case) at the cost of every worker re-fetching its own bulk price data. `compute_sleeve_returns`
  gained an opt-in `parallel` flag (default off, same "measure first" posture as Michaud
  resampling) using `ProcessPoolExecutor` — one process per sleeve, only ever reconstructing the
  real `default_feed` singleton in-process (a live `DuckDBFeed` holds an unpicklable `duckdb`
  connection, so an arbitrary caller-supplied feed can't cross the process boundary; passing
  `parallel=True` with any other feed silently falls back to sequential). Wired as
  `parallel_sleeves` on `/portfolio/backtest`, `/risk/optimize`, and `/risk/walk-forward`, with a
  matching checkbox in Portfolio Builder and Risk & Optimization.
- **Per-strategy-parameter optimization in Walk-Forward** (§7): a strategy can now declare a
  module-level `PARAM_GRID = {"NAME": [v1, v2, ...]}` alongside a `PARAMS = {"NAME": default}`
  dict it reads at call time (`PARAMS["FAST"]` instead of a hardcoded local constant) —
  `compile_on_rebalance` parses the grid and can force specific values onto a strategy's own
  `PARAMS` dict in place, without recompiling. New `analytics/param_walk_forward.py` rolls a
  training window forward, searches the grid for the best in-sample Sharpe each step, and scores
  that fixed choice on the following unseen test window — the same no-lookahead discipline the
  existing sleeve-weight walk-forward already applies, extended to a strategy's own tunable
  constants. **Cheaper than the original sketch**: since a strategy's decision on day N never
  depends on how a walk-forward loop later carves up the date range, one full-span
  `BacktestEngine.run` per grid combination is enough — the rolling windows are pure slicing of
  those already-computed daily series — so the cost is `len(combinations)` backtest runs, not
  `len(combinations) * window_count`. New `/backtest/param-walk-forward` (+ `/start` and
  `/{job_id}` poll variants) and a "Walk-Forward parameter search" panel in the Strategy Console.
  A new demo strategy, "12-1 Momentum (S&P 100, param-tunable)", exercises it — a live run over
  2025-01-01→2026-07-24 showed the chosen `LOOKBACK_DAYS`/`SKIP_DAYS` genuinely bouncing between
  windows rather than settling on one value, the parameter-overfitting signal this feature exists
  to surface. 268 backend tests passing (was 254).

### Strategy library performance audit + fixes — done (2026-08-01)
Profiled every non-trivial strategy in `data/strategies.json` against real cached data to find
the next vectorization target following Low-Volatility Anomaly's precedent. Headline finding:
**RSI(14) Mean Reversion was the most expensive strategy in the library by a wide margin (11.6s
vs. 4.3s for the next-closest, MACD, and ~0.1-1.4s for everything else)** — not because its
per-symbol scoring was unusually expensive in isolation (it already had the "avoid chained
pandas" treatment), but because its Wilder-average recursion still ran as a Python-level loop
*per symbol*, and it rebalances *daily* (~370 times over the measured window) versus MACD's
identical recursive shape at *weekly* (~33 times) — rebalance frequency turned out to be the
dominant multiplier, not the per-symbol loop shape alone.

Both were fixed same-session: RSI and MACD now stack every eligible symbol's trailing price
window into one matrix and run the Wilder/EMA recursion as a loop over time steps (not symbols),
the same rewrite Low-Vol Anomaly already had. Verified against real data before shipping — MACD
produces byte-identical weights to the original on every overlapping day; RSI is mathematically
identical for any symbol with sufficient history, with one documented minor data-sufficiency
change (a symbol needs the full lookback window now, not just the bare minimum) affecting a
handful of days near the end of the measured window. **Measured result: RSI 11.6s -> 5.3s
(~2.2x), MACD 4.3s -> 1.6s (~2.7x)** — smaller than the ~15-18x Low-Vol Anomaly's own rewrite
saw, likely because fixed per-rebalance-day engine overhead dilutes the strategy-code-only
speedup once folded into a full `BacktestEngine.run` measurement. 268 backend tests still
passing (strategy library content isn't itself unit-tested — verified instead via a real-data
before/after comparison against the previous implementation, same discipline as prior
"byte-identical" claims in this doc).

Full numbers, the fix, and remaining low-priority items (#12: `200-day Trend Rotation`'s
`.tail(200).mean()`, negligible absolute cost) are in
[ENGINE_ISSUES.md §8](ENGINE_ISSUES.md#8-strategy-library-performance-audit-2026-08-01) and its
punch list.

### PCA factor risk model — done (2026-08-01)
`analytics/factor_model.py` implements the PCA statistical factor model sketched in
[FUTURE_IDEAS.md](FUTURE_IDEAS.md#5-a-real-factor-risk-model-beyond-shrinkage-covariance--done-2026-08-01):
`fit_pca_factors` eigendecomposes the sample covariance and keeps the top-k principal components
as systematic factors, `pca_factor_covariance` reconstructs an N x N covariance from them. Wired
into `/risk/optimize` as an opt-in `covariance_model` (`"shrinkage"` default, `"pca_factor"`
alternative), falling back to shrinkage (reported, not silent) when there isn't room for even one
factor below both the observation and sleeve count. A Risk & Optimization UI toggle and stat tile
expose the choice and the resulting explained-variance ratio. 276 backend tests passing (was
273).

### Net-exposure-scaled benchmark for active return — done (2026-08-01)
A dollar-neutral L/S sleeve's negative "Active Return" vs. a fixed benchmark (e.g. SPY) is a
benchmark-choice artifact, not necessarily evidence of a bad strategy: comparing a ~0-net-exposure
book against a beta-1 benchmark makes it look like it's "trailing" something it was never actually
exposed to. `analytics/ex_post.py::net_exposure_scaled_benchmark_return(net_exposure,
benchmark_returns)` scales the benchmark's return by the strategy's own day-by-day net
(long-minus-short) exposure instead of assuming a fixed 1.0x exposure or a flat 0% cash
benchmark — net exposure near but not exactly zero (real books hold a small cash/collateral
sliver) is handled naturally, with no special-casing needed. Wired into `/backtest/run`,
`/portfolio/backtest`, and `/risk/optimize` as a new `exposure_scaled_net_metrics` response field
(reusing `compute_metrics` wholesale against the scaled benchmark), and a third "vs
exposure-scaled benchmark" toggle in `BacktestResultPanel` alongside the existing gross/net view.
6 new tests (4 in `test_ex_post.py`, 1 each in `test_api_backtest.py`/`test_api_portfolio.py`/
`test_api_risk.py`) — 282 backend tests passing (was 276).

**Real finding from verifying this against live data**: regression-based metrics fed the scaled
benchmark (beta, Jensen's alpha, correlation/R², Treynor, M², capture ratios) can become
numerically extreme (observed beta ~110, alpha ~440% annualized on an otherwise unremarkable
book) when net exposure stays persistently small, since the scaled benchmark then has very low
variance and any regression against it divides by that near-zero denominator. This is a genuine,
expected property of the math, not a bug — documented in the function's docstring and the UI
caption, which steers users to the four non-regression metrics (`active_return_annualized`,
`tracking_error`, `information_ratio`, `hit_rate`) as the reliable ones at low net exposure; those
were the actual point of this feature and stay well-behaved at any exposure level including zero.

### Per-security short-borrow fees — done (2026-08-01)
The cost model's `short_borrow_bps` (30bps/year) was a single flat rate applied to all short
exposure uniformly, documented as a simplification since this codebase has no per-symbol
borrow-rate data source. `analytics/costs.py::effective_short_borrow_bps(weights_history,
cost_model)` computes a per-day short-exposure-weighted average rate, blending a new
`CostModel.short_borrow_bps_overrides: dict[str, float]` (symbol -> bps) against the flat default
for any shorted name without an override — a user-supplied override map (there's still no live
borrow-rate feed integrated), but now a real fund can model a specific hard-to-borrow name
differently from a general-collateral one. Wired transparently into `BacktestEngine.run` (single
strategy) via the realized-day weights matrix already computed internally, and into
`/portfolio/backtest`/`/risk/optimize` via the existing `blended_weights_history` helper — no new
required parameters, `short_borrow_bps_overrides={}` (the default) reproduces exactly today's
flat-rate behavior. 6 new tests (3 in `test_costs.py`, 1 each in `test_api_backtest.py` via the
engine wiring already covered, `test_api_portfolio.py`, `test_api_risk.py`) confirming an
override materially changes charged cost — 301 backend tests passing (was 295 after the audit).

### Execution timeout for strategy code — done (2026-08-01)
Two independent, honestly-scoped safety nets against slow/runaway strategy code, replacing "no
timeout at all" (previously flagged in README's Roadmap and ARCHITECTURE.md's trust model
section as the biggest open gap for exposing this beyond a single trusted operator):
- **Loop-level deadline** (`BacktestEngine.run`'s new `max_execution_seconds`, default 60s):
  checked between rebalance days, raising `StrategyExecutionTimeout` if cumulative strategy-code
  time exceeds it. Catches the common case -- a strategy that keeps returning normally but
  accumulates too much time across many rebalance days (an accidental O(n^2) loop, reading far
  more history than needed) -- and integrates for free with every API handler's existing
  `except Exception` fallback (surfaced as a normal `ok=False, error=...` response, no new
  wiring needed).
- **Job-level runtime limit** (`core/jobs.py`, 15 minutes): a polling client is told a background
  job has failed after this long even if the underlying daemon thread is still running --
  Python has no clean way to forcibly kill a thread, so this doesn't stop a single `on_rebalance`
  call that itself hangs (an actual infinite loop inside one call never returns control to check
  anything), but it's a real improvement over a client polling forever with zero feedback.

**Honestly still not solved**: neither mechanism provides OS-level process isolation or a hard
kill of a single hung call -- that would need subprocess-based execution with an explicit
terminate signal, a bigger architectural change not made here. This remains, as documented, "a
trusted-operator research console, not a hard sandbox for untrusted code" (see
ARCHITECTURE.md) -- these two additions bound the *damage from slow code*, not malicious code.
7 new tests (3 in `test_backtest.py`, 4 in new `test_jobs.py`) — 309 backend tests passing (was
302).

### New non-momentum L/S strategy: L/S Low-Volatility Anomaly (S&P 500) — done (2026-08-01)
Saved to the library as a real end-to-end exercise of the cash/collateral/short-borrow fixes
above, not a momentum variant: long the bottom decile / short the top decile of trailing 60-day
realized volatility across the S&P 500, equal-weighted, dollar-neutral (0.5x gross long, 0.5x
gross short). Same matrix-stacking vectorization as Low-Volatility Anomaly (S&P 100), extended
to also short the top decile.

Run 2025-01-01→2026-07-24 (388 trading days) against real data: net exposure held at exactly
0.0000 every day (genuinely dollar-neutral by construction, not just close), gross exposure a
flat 1.0x, cost breakdown sane (commission $16.8k, slippage $84k — the larger, liquidity-
dependent piece, as documented — financing $13.3k from the residual collateral shortfall, short
borrow $24.5k, MER $133k, TER 2.04% annualized, each line item arithmetically consistent with
the total). Confirmed the per-security short-borrow override actually matters: overriding two
names (PLTR/TSLA) to 350bps/150bps vs. the flat 30bps default raised total short-borrow cost from
$19,960 to $24,490 (~23%) on the same run. Confirmed the new Portfolio Builder cash-floor
enforcement works end to end: the same strategy run through `/portfolio/backtest` with
`min_cash_pct=0.10` reported `capital_allocation_leverage=0.90` exactly; with no cash floor set,
exactly `1.0` (today's behavior, unchanged).

**Real-world result, not a bug**: net return -26.29% vs. SPY's +26.96% over the window -- the
low-vol anomaly's short-the-high-vol leg loses heavily during a strong momentum/growth-driven
bull market (the exact regime dependence already documented for the long-only S&P 100 version:
"typically lags in a strong momentum-driven bull market"), here fully realized as an outright
loss rather than just underperformance, since the short leg is directly exposed to whatever
high-beta/high-vol names rallied hardest.

### Engine audit punch list — fully closed (2026-08-01)
The last two open items in [ENGINE_ISSUES.md](ENGINE_ISSUES.md)'s punch list both landed:
`200-day Trend Rotation` got the same numpy-matrix vectorization as RSI/MACD/Low-Vol Anomaly
(verified byte-identical output), and Michaud resampling's standalone cost was finally measured
in isolation on a real 5-sleeve blend (~1.46s at the default 300 resamples) — confirming it was
never worth optimizing further at this terminal's sleeve counts. See ENGINE_ISSUES.md's punch
list for both.

### AUDIT_PLAN Phase E performance pass — done (2026-08-06)
The audit's full §3 performance punch list shipped (see [AUDIT_PLAN.md](AUDIT_PLAN.md) Phase E
for the per-item measurements): `shrinkage_covariance`'s phi_hat loop → vectorized closed form
(~44x on a 1000×300 fit, bit-identical), discarded `whole_shares` vectorized-return builds
skipped, `blended_weights_history` built only when per-security short-borrow overrides are set,
the three per-request file reads memoized keyed on mtime/size (`core/file_cache.py`),
Excel number formats moved from per-cell loops to column-level styles (1160ms → 5ms on a
600k-cell sheet, width scan capped at 26 rows), point-in-time membership precomputed per-run
(~6.8x on an S&P-500-like matrix), and the `schemas.py` API builders zipped over `.to_numpy()`
(~4-5x). Also fixed the audit's one pre-existing failing test — a genuine bug: backtest windows
predating the synced risk-free-rate series (cache starts 2024-07-25) got all-NaN daily rates,
silently poisoning every regression-based metric; `_daily_risk_free`/`sharpe_ratio` now fall
back to the earliest available rate. Backend suite: 409 passing (was 408 + 1 failure).

### MCP read-only server + background-job concurrency cap — done (2026-08-06)
Two Phase F items shipped ([docs/MCP.md](docs/MCP.md), [AUDIT_PLAN.md](docs/AUDIT_PLAN.md)
Phase F #2/#5):
- **Read-only MCP server** (`app/mcp/`, `mcp==1.9.4`): 17 tools over FastMCP — strategies,
  portfolios (including running a **saved library portfolio** by id), settings, data coverage,
  universes, symbol search, job-based backtest / portfolio-backtest / optimize (start + poll),
  synchronous strategy run, and base64 PDF/Excel tear sheets — plus `heimdall://` resources and
  a `summarize-strategy` prompt. Thin adapters over the existing API handlers (never engine
  internals), one MCP compute job at a time, stdio default transport (`python -m app.mcp`, zero
  network) with an optional token-gated streamable-HTTP mount. Live-read tools implemented but
  off by default (`HEIMDALL_MCP_ENABLE_LIVE_TOOLS`).
- **Global job thread cap** (`core/jobs.py` `MAX_CONCURRENT_JOBS`, default 2,
  env-overridable): CPU-bound backtests/optimizers queue in order instead of running all at
  once and thrashing the GIL. Applies to every job the REST API and MCP share.

Backend suite: 421 passing (was 409 at Phase E close-out). Frontend CI lint/tsc now clean.
Docs: `docs/MCP.md` new; AUDIT_PLAN Phase F marked done for the thread cap + MCP Phase 1;
README gained an MCP row and an updated roadmap.

### MCP Phase 2 write tools + Phase F security hardening — done (2026-08-06)
- **MCP write tools** ([docs/MCP.md](docs/MCP.md), AUDIT_PLAN §6.5 P2): `app/mcp/tools_write.py`
  — `save_strategy` / `update_strategy` / `delete_strategy` / `update_settings`, registered
  only when `HEIMDALL_MCP_ENABLE_WRITE_TOOLS=true` (default off). Every accepted mutation is
  recorded to a new append-only audit log (`core/mcp_audit.py` →
  `backend/data/mcp_audit.jsonl`: timestamp, tool, args, operator). `update_settings` is a
  partial update over a curated field subset (cost/financing/leverage/risk knobs; Reg-T
  margin internals and tax defaults stay UI-only).
- **Path-traversal guards** (AUDIT_PLAN Phase F #3): `app/data/symbol_validation.py`
  (`validate_symbol` / `validate_index`) wired into every feed entry point that builds a
  filename (`CachedFeed` reads+writes, `DuckDBFeed` bulk+membership, `CompositeFeed` all
  entry points so the live fallback leg is covered) and into `/api/symbols` search.
- **Auto-sync filesystem lock** (AUDIT_PLAN Phase F #4): `core/auto_sync.py::sync_lock()`
  — non-blocking cross-process exclusive lock (`msvcrt.locking` / `fcntl.flock`) around
  `_run_sync()` so two uvicorn workers can't launch cache-sync subprocesses concurrently.
- Rate limiting (Phase F #2's remaining half) deliberately deferred — localhost-only +
  edge IAM at deploy time; documented in AUDIT_PLAN Phase F.

Backend suite: 480 passing (was 421 at the MCP Phase 1 entry; +59 tests total — Phase 2
write tools + validation/lock guards). Ruff clean on all touched files.

### MCP Phase 3 live gating + /assistant + containerized IB Gateway — done (2026-08-08)
- **Two-step live rebalance path** (AUDIT_PLAN §6.1 "Phase 3" / §6.5 P3): `app/mcp/tools_live.py`
  — `preview_rebalance` (computes the real MOC trade list and **stages a pending action**;
  no order is ever placed from MCP) + `list_pending_actions`, registered behind
  `HEIMDALL_MCP_ENABLE_LIVE_TOOLS`. No `submit_rebalance`/`cancel_all_orders` tools exist.
- **`core/pending_actions_store.py`** — durable JSON store (TTL 24h, idempotency-key dedupe,
  atomic claim→complete/release transitions: a confirm *claims* the action before submitting,
  so a retried/racing confirm can never double-place).
- **`app/api/agent.py`** — the human side: `GET /agent/pending`, `POST /agent/confirm`
  (recomputes fresh via the shared `api/live._execute_submission`, records the blotter,
  marks the action confirmed exactly once), `POST /agent/pending/{id}/cancel`; plus
  `POST /agent/chat` — the in-app agent loop (§6.4 Path A) over the *same* tool callables
  MCP exposes, via an OpenAI-compatible chat-completions endpoint (`HEIMDALL_AGENT_*`
  config; empty API key disables it; one run at a time).
- **Frontend**: `PendingActionsPanel` (Confirm/Dismiss) mounted in `/live` and `/assistant`;
  new `/assistant` page (`AgentPanel` chat UI with collapsible tool trace), nav link gated on
  `NEXT_PUBLIC_AGENT_ENABLED` (default off).
- **Containerized IB Gateway** (FUTURE_IDEAS #18 done): `ibgateway` service
  (`ghcr.io/gnzsnz/ib-gateway`, IBC auto-login via root-`.env` `IBKR_USERNAME`/`IBKR_PASSWORD`,
  paper mode, `TWS_ACCEPT_INCOMING`) + `novnc` sidecar (`gotget/novnc`) — browser console at
  http://localhost:6080 for login/2FA; settings volume `./data/ibgateway` (gitignored);
  backend wired to `ibgateway:4004`; `4004` added to `PAPER_PORTS`.
- Tests: `test_pending_actions.py` (8), `test_api_agent.py` (9), `test_api_agent_chat.py` (7),
  4 new MCP live-tool tests. Backend suite: **515 passing**. Frontend `tsc`/eslint/`next
  build` clean. Docs: `docs/MCP.md` Phase 3, AUDIT_PLAN §6.5 P3 + status block, README "Live
  trading in Docker", backend/README, FUTURE_IDEAS #18.

### Docker compose stack + MCP-in-docker — done (2026-08-06)
- **`backend/Dockerfile`** (python:3.12-slim, editable install — required because every
  store/feed resolves `data/` from `__file__` — non-root `heimdall` user, `uvicorn` on
  8000) + **`frontend/Dockerfile`** (node:22 multi-stage: `npm ci` → `next build` with
  `output: "standalone"` → runtime `node server.js` as `nextjs`) + **`docker-compose.yml`**
  (backend+frontend published only on `127.0.0.1`, shared `./backend/data` volume, healthcheck
  on `/api/health`, `env_file: backend/.env` optional).
- **Auto-sync disabled in containers** via new `HEIMDALL_AUTO_SYNC_ENABLED` flag (default
  true; `main.py` lifespan skips the loop when false) — the sync scripts are
  Windows/NDU-bound and not shipped in the image; host-side sync writes into the shared
  volume. Documented in `backend/.env.example`.
- **MCP inside Docker** (docs/MCP.md "Docker"): stdio via
  `docker compose exec -T backend python -m app.mcp` (client registration snippet included);
  token-gated HTTP at `http://localhost:8000/mcp` unchanged.
- **Fixed a real frontend build bug this exposed**: `NavShell.tsx`'s `useState` lazy
  initializer read `window.localStorage` during static prerender → `next build` failed with
  "window is not defined" (CI only ran tsc+eslint, never a production build). Guarded with
  `typeof window === "undefined"`; **CI frontend job now also runs `npm run build`** so this
  class of bug can't ship again.
- ⚠️ → **Image build verified 2026-08-06**: `docker compose up --build` succeeded once the
  Docker daemon was stable (Docker Desktop engine flapped on the first attempts — environment
  issue, resolved by the operator). Smoke-tested live: backend `/api/health` 200, `/api/settings`
  returns the host's saved settings (shared data volume works), frontend `/` 200 with
  `<title>Heimdall</title>`, and the MCP stdio server runs inside the container via
  `docker compose exec -T backend python -m app.mcp` — full initialize handshake + all 17
  read-only tools listed.
- **Two browser-connectivity bugs found + fixed while the user exercised the stack** (both
  would have shipped silently otherwise):
  1. **`frontend/.env.local` leaked into the image build** — `next build` loads `.env.local`,
     which set `NEXT_PUBLIC_API_URL=http://localhost:8010/api` (the dev-server port), so the
     baked bundle called :8010 while compose serves the API on :8000 → every browser fetch
     failed ("no connectivity", settings not loading, backtests dead) even though the backend
     was healthy. Fixed: `frontend/.dockerignore` now excludes `.env*`; the image gets its
     API URL from an explicit `ARG NEXT_PUBLIC_API_URL=http://localhost:8000/api` in
     `frontend/Dockerfile`, and docker-compose passes it explicitly.
  2. **IPv6 loopback not published + narrow CORS** — compose bound only `127.0.0.1` while
     browsers resolve `localhost` to `::1` first (connection refused → "Failed to fetch"),
     and the backend whitelisted only `http://localhost:3000` (opening the UI at
     `127.0.0.1:3000` would be CORS-blocked). Fixed: compose publishes `[::1]` alongside
     `127.0.0.1` for both services, and CORS is now settings-driven
     (`HEIMDALL_CORS_ORIGINS`, default both loopback spellings) + pinned by tests
     (`tests/test_cors.py`).
  3. **NDU indicator red in the container** — the NDU is a Windows-only app that can't run
     in a Linux container, but its HTTP API (`:38889`) is reachable from the container via
     `host.docker.internal` (verified live, no 451 remote-access block). Added
     `HEIMDALL_NORGATE_API_URL` (default = the `norgatedata` package's own localhost base;
     applied by `_apply_norgate_api_url_override()` in `app/data/norgate_feed.py`); compose
     sets `http://host.docker.internal:38889/api/v1/` → `/api/data-status` returns
     `ndu_connected: true` and the live fallback leg can pull uncached symbols from the
     host's NDU.
  4. **Stale cache in the container** — the container reads the shared Parquet cache, which
     is only as fresh as the last sync; auto-sync was disabled in compose and no host sync
     had run (cache showed 08-04 while NDU had 08-06). Fixed: `scripts/` is now shipped in
     the backend image, `HEIMDALL_AUTO_SYNC_ENABLED=true` in compose, and
     `sync_risk_free_rates.py` applies the NDU URL override too — the container auto-syncs
     the shared cache daily against the host's NDU (cross-process lock keeps concurrent
     host-side syncs safe). First catch-up run verified updating files live (AAPL → 08-06).
  Verified browser-equivalent end-to-end: POST `/api/backtest/run/start` → poll
  `/api/backtest/run/{id}` → `ok:true` with full series on real cached data.

### Live account detail, P&L drivers, blotter CSV export + sync crash fix — done (2026-08-14)
- **Richer `/live/account` response**: `AccountResponse`/`PositionOut` now carry per-position
  `market_price`/`market_value`/`average_cost`/`unrealized_pnl`/`realized_pnl` (from
  `IB.portfolio()`, new `PositionDetail` in `ibkr_client.py`) plus account-level
  `daily_pnl`/`unrealized_pnl`/`realized_pnl` (IBKR's own `reqPnL` push subscription) and
  `accrued_cash` (`AccountSummary`'s combined interest+dividend accrual) — the `/live` page's
  positions table and account tiles use these instead of qty-only rows.
- **`GET /live/pnl-drivers`** (`live/pnl_drivers.py`, new): per-position breakdown of what moved
  the book — today from IBKR's own real `reqPnLSingle` per position, yesterday reconstructed as
  today's position size × the prior session's close-to-close move (Norgate, not a broker figure),
  with `positions_changed_since` flagging held symbols the blotter shows a trade for in that
  window so the UI can mark those estimates unreliable instead of presenting them as exact.
- **`GET /live/blotter/export`**: full trade blotter as a downloadable CSV, one row per trade.
  `BlotterTrade` also gained `estimated_commission`/`estimated_slippage`/`estimated_cost`/
  `commission_source` (already computed at submission time, just not persisted before), and
  `GET /live/blotter` now returns `total_estimated_cost` summed across the whole log.
- **`GET /live/ex-post-performance?start_date=`**: narrows the tracking window without discarding
  earlier history from the log (`PerformanceChart`'s "Since" control).
- **`PerformanceChart`**: rebalance-date markers (`createSeriesMarkers`, arrow-up on the
  portfolio line) so a move on the chart can be traced back to what caused it.
- **Two live-order correctness fixes**, both confirmed the hard way (crashed deep inside
  `ib_async` with an unhelpful error rather than failing cleanly):
  1. `IBKRClient.qualify` now sends a share-class ticker as `"BRK B"` not `"BRK.B"` — IBKR's
     contract API uses a space, not Norgate's dot convention; the dotted form silently qualified
     to an unresolved contract that crashed order placement instead of raising.
  2. `compute_live_target_weights` now drops Norgate's point-in-time delisted-symbol shells
     (`SYMBOL-YYYYMM`, e.g. `EA-202608`) from a live rebalance signal — valid for a backtest
     walking historical membership, never a tradable IBKR contract.
- **MCP broker-call fix** (`app/mcp/_broker_thread.py`, new): MCP tool calls that touch the
  broker (`preview_rebalance`, `cancel_all_orders`, `get_live_account`) now run on a dedicated
  `ThreadPoolExecutor` worker instead of the calling thread. The MCP transport (stdio/HTTP)
  drives tool calls from a thread that already has a running asyncio event loop; `ib_async`'s
  `IB.connect()` does a nested `run_until_complete` internally, which raises `RuntimeError: This
  event loop is already running` on that thread specifically (the plain FastAPI REST route was
  never affected — its sync-route threadpool has no event loop of its own).
- **`CompositeFeed.get_eod_bars_bulk`** now catches `NorgateUnavailableError` per-symbol on the
  fallback leg instead of letting one unreachable/delisted straggler abort the whole bulk fetch.
- **`core/config.py`**: `Settings` now resolves `.env` as an absolute path
  (`backend/../.env`, i.e. the project root) instead of a `cwd`-relative one — the relative form
  broke depending on where the process was launched from.
- **Real production bug found and fixed**: `scripts/sync_norgate_cache.py`'s daily auto-sync was
  crashing partway through every run (`RuntimeError: dictionary changed size during iteration`)
  — a worker-thread/main-thread race on the shared manifest dict — which was also the reason the
  `/live` NAV chart looked flat (the benchmark's cached price silently stopped advancing at the
  crash point, dropping every later day from the ex-post-performance series). Full root cause,
  fix, and the still-open NAV-snapshot-coverage gap it surfaced are written up in
  [ENGINE_ISSUES.md §13](ENGINE_ISSUES.md). New regression test:
  `tests/test_sync_norgate_cache.py::test_sync_prices_parallel_does_not_race_on_manifest`.
- Rebuilt and restarted the `backend` Docker image to ship the sync fix, then ran a full manual
  sync against the live container to confirm: `last_sync_ok: true`, cache current through
  2026-08-14, `SPY` (and the rest of the manifest) no longer stuck on a stale date, and the NAV
  chart plotting the account's actual recent move instead of stopping short.

See [FUTURE_IDEAS.md](FUTURE_IDEAS.md) for what's still deferred and why.
