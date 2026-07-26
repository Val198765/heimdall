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

---

## Next up

### E. Historical US risk-free rate series — built, needs a live run to confirm
`scripts/sync_risk_free_rates.py` pulls 3-Month Treasury Bill (FRED `TB3MS`, monthly, back to
1934 — covers 1950 with room to spare), Effective Federal Funds Rate (FRED `DFF`, daily, back
to 1954-07-01) for modern-era daily granularity, and SOFR (FRED `SOFR`, daily, back to
2018-04-03) as the current market-convention overnight rate now that LIBOR is fully phased out.
Splices them into one daily series (TB3MS forward-filled pre-1954, DFF from 1954 onward, SOFR
stored alongside post-2018 for comparison) at `backend/data/cache/rates/risk_free_rate_daily.parquet`.
`ex_post.py`'s `sharpe_ratio`/`compute_metrics` now accept either a flat scalar or this
date-indexed series, and `core/risk_free_rates.py::effective_risk_free_rate` is wired into every
`/backtest`, `/portfolio`, and `/risk` endpoint — Sharpe/CAPM-style metrics use the *actual*
historical rate on each date once synced, and fall back to the flat Settings value exactly as
before when they haven't been.

**Not yet confirmed against real data**: this sandbox's network access to
`fred.stlouisfed.org` failed under both `curl` (TLS certificate-revocation-check failure) and
Python's `urllib` (connection resets after the TLS handshake) — specific to this
tool-execution environment (other sites like Google worked fine). The fetch/splice/parse logic
was verified correct against synthetic data built to match FRED's exact known CSV format
(`DATE,<SERIES_ID>` header, `.` for missing values) — every splice boundary and forward-fill
behaved as expected — but **run `scripts/sync_risk_free_rates.py` once on a machine with normal
internet access to confirm it pulls the real historical data** before relying on it. No API key
is needed; it uses FRED's public CSV export endpoint the same way "download data" on the FRED
website does.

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

See the in-progress companion research doc (new ideas + a plan per part, requested
2026-07-26) for a broader look at what an institutional client would expect beyond this list.
