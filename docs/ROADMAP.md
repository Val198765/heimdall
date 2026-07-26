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

## Next up

### F. Universe-picker / Settings consistency
Settings' "Universe watchlist" field predates `UniversePicker` and still stores the full
watchlist name (`"S&P 500 Current & Past"`) rather than the bare index-name convention used
everywhere else now — worth reconciling.

### G. Deeper ex-post metrics
Still only 7 metrics in `ex_post.py` (IR, tracking error, active return, hit rate, max
drawdown, Sharpe, benchmark Sharpe). Sortino, Calmar, Omega, skew/kurtosis, downside deviation,
historical VaR/CVaR, Jensen's alpha/beta, up/down-capture, and the appraisal ratio (alpha /
residual risk — the direct empirical grounding for a Treynor-Black style active/passive
combination) are the natural next additions.

### H. Test coverage for the API layer
Still no tests exercising `api/backtest.py`, `api/portfolio.py`, `api/risk.py`,
`api/universes.py`, or `api/data_coverage.py` directly (or `timeseries_db.py`) — only the
engine/analytics modules underneath them are tested. No CI (`.github/workflows`) either.

### I. Effective breadth (Clarke/de Silva/Thorley)
The current breadth estimator (non-zero positions per rebalance, annualized) explicitly
overstates breadth under daily rebalancing of the same names — the autocorrelation-adjusted
effective-breadth estimator is the documented refinement once the simple version is validated
against realized numbers.

### J. Sector/factor data + attribution
`norgatedata.classification` (GICS sector/industry) isn't synced at all yet — needed for
Brinson-Fachler-style attribution (allocation/selection/interaction vs. a benchmark's sector
weights) and for a real factor risk model (the natural v2 beyond Ledoit-Wolf shrinkage).

### K. Live execution
`live/execution.py` remains an unimplemented stub (`ExecutionAdapter` protocol only) — no
broker/API has been chosen yet.

### L. Strategy lookback pre-roll
`run_strategy_code`/`BacktestEngine.run` fetch price data starting exactly at the requested
`start` date, with no buffer before it — a strategy needing e.g. 273 days of history (a 12-1
momentum signal) silently returns empty weights for its entire window if the window is shorter
than its lookback, with no error or warning. Found while validating the new momentum strategy.
Needs either an explicit lookback-buffer parameter or a warning when a strategy returns empty
weights on every rebalance day.

See the in-progress companion research doc (new ideas + a plan per part, requested
2026-07-26) for a broader look at what an institutional client would expect beyond this list.
