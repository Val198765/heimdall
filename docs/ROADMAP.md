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
`scripts/sync_risk_free_rates.py` pulls 3-Month Treasury Bill (FRED `TB3MS`, monthly, back to
1934 — covers 1950 with room to spare), Effective Federal Funds Rate (FRED `DFF`, daily, back
to 1954-07-01) for modern-era daily granularity, and SOFR (FRED `SOFR`, daily, back to
2018-04-03) as the current market-convention overnight rate now that LIBOR is fully phased out.
Splices them into one daily series at
`backend/data/cache/rates/risk_free_rate_daily.parquet` — see
[DATA.md](DATA.md#risk-free-rate-cache) for the confirmed live-run results (27,965 rows,
1950-present, clean splice boundary). `ex_post.py`'s Sharpe/Sortino and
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

### K. Live execution
`live/execution.py` remains an unimplemented stub (`ExecutionAdapter` protocol only) — no
broker/API has been chosen yet. Deferred pending that decision.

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

Still open from that list: the efficient frontier's straight-line-by-construction issue (needs a
product decision on which fix direction, see ENGINE_ISSUES.md §6), parallelizing sleeve
execution, and per-strategy-parameter optimization through Walk-Forward.

### Newly queued (2026-07-29)
Five items added to [FUTURE_IDEAS.md](FUTURE_IDEAS.md) after this session's institutional-feature
review: days-to-liquidate at 3% of 30-day ADV (#11), factor exposure drift monitoring (#12),
correlation & crowding risk vs. known factor indices (#13), a formal tear sheet / PM letter
export (#14), and trade blotter / audit trail persistence (#15) — the last more urgent now that
live IBKR paper trading exists and has no durable record of its own decisions yet.

See [FUTURE_IDEAS.md](FUTURE_IDEAS.md) for the full research behind this list, including what's
intentionally deferred and why.
