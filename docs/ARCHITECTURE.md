# Architecture

This document explains the design decisions behind the engine — not just what the code does
(the code should already say that) but *why* it's shaped this way, so future changes don't
accidentally break an invariant that isn't obvious from reading one file in isolation.

## The core idea: alpha over beta

Every strategy in Heimdall is framed as an **alpha layer** sitting on top of a **beta layer**
(a broad market benchmark). This isn't just a UI framing choice — it's structural:

- A strategy never gets evaluated on its own (Sharpe, CAGR in isolation). It's always
  decomposed against its benchmark: active return, tracking error, information ratio, hit
  rate. See [`analytics/ex_post.py`](../backend/app/analytics/ex_post.py).
- The [`BacktestEngine`](../backend/app/engine/backtest.py) always takes a `benchmark_symbol`
  alongside the strategy — there's no code path that produces a return series without a
  benchmark to compare it to.

## The timing model (no lookahead by construction)

Norgate is an EOD-only data source. Institutional clients rebalancing on a close/MOC auction
is the assumed use case, not a limitation to design around. The rule:

> A signal computed using data up to and including the close of day **N** can only be
> executed at the close of day **N+1**, and its first realized return is the move from
> **N+1's close to N+2's close**.

This is enforced inside `BacktestEngine.run`, not documented as a convention a strategy author
has to remember:

```python
for i, signal_day in enumerate(trading_days[:-2]):
    execute_day = trading_days[i + 1]
    realize_day = trading_days[i + 2]
    snapshot = MarketSnapshot(as_of=signal_day, bars={...up to signal_day only...})
    weights = strategy.on_rebalance(snapshot)
    # weights are priced using execute_day -> realize_day returns
```

A strategy's `on_rebalance` is handed a `MarketSnapshot` that only ever contains bars up to
and including `as_of` — there is no way for a strategy to accidentally see `N+1`'s close when
deciding what to do on `N`. If you're extending the engine, preserve this: don't hand a
strategy a feed object it could use to peek forward, only the pre-sliced snapshot.

`rebalance_frequency` (`"daily"` | `"weekly"` | `"monthly"`, from `EngineSettings`) controls
*which* signal days actually call into `on_rebalance` — `_rebalance_signal_days` in
`engine/backtest.py` picks the first trading day of each new week/month as the decision day.
On every other trading day the prior rebalance's weights simply carry forward unchanged (zero
turnover, no new cost), rather than the engine re-querying the strategy — and therefore
re-trading to the exact same target — on every single trading day regardless of the setting.
This used to be a dead setting (persisted, shown in the UI, never actually read anywhere); it's
now threaded through every call site (`/backtest/run`, and `compute_sleeve_returns` for
`/portfolio/backtest` and `/risk/optimize`).

A strategy needing e.g. 273 days of history (a 12-1 momentum signal) can request that history
via `lookback_days`, which pre-rolls price data fetched *before* `start` so the strategy has
real bars to read on its very first rebalance day instead of silently seeing an empty/short
history (see `BacktestEngine.run`'s docstring). If a strategy still returns empty weights on
every rebalance day (lookback under-set, or a `start` date shorter than the cache's own history,
which begins 2024-07-25 — see [DATA.md](DATA.md)), `BacktestEngine.run` raises rather than
returning a silent flat/empty result that looks like a successful run.

## One code path, backtest and live

A strategy is a function: `on_rebalance(snapshot: MarketSnapshot) -> dict[str, float]`
(target weights). This is the `Strategy` protocol in
[`engine/strategy.py`](../backend/app/engine/strategy.py). `BacktestEngine` and the live
execution loop both call the *same* function — only the adapter underneath differs:

- Backtest: the ledger-backed `AccountingBacktestEngine` runs it over per-run in-memory
  Norgate history and posts fills/positions to the double-entry ledger.
- Live (see [`live/target_weights.py`](../backend/app/live/target_weights.py) and
  [`live/execution.py`](../backend/app/live/execution.py)): the same accounting signal path
  (live in-memory data, point-in-time membership, Settings/per-strategy overrides, short
  weights, continuous-futures alias resolution) produces the latest target weights and prices;
  `IBKRExecutionAdapter` reconciles the real paper account against them via IB Gateway.

If you ever find yourself writing strategy logic that only works in one of the two contexts,
that's a sign it's leaking out of the `on_rebalance` boundary — push it into the adapter
instead.

## Data layer: acquisition vs. consumption

The `norgatedata` Python library is an IPC client to the Norgate Data Updater (NDU), a
Windows-only desktop application. Two consequences shaped the data layer:

1. **NDU only runs on Windows** — so anything that must run on Linux (a real deployment)
   can't call `norgatedata` directly.
2. **IPC round-trips are slow** relative to a backtest loop that wants to pull the same
   symbols across many rebalance dates.

The fix is a strict acquisition/consumption split:

```
NorgateFeed (Windows, live IPC)
       │  sync_norgate_cache.py (ETL, incremental, run once per close)
       ▼
Parquet cache (backend/data/cache/) — portable, fast
       │
       ▼
DuckDBFeed  ──┐
              ├──► CompositeFeed  ◄── what every API route actually uses
NorgateFeed ──┘     (cache first, live fallback on a miss)
```

`DataFeed` ([`data/feed.py`](../backend/app/data/feed.py)) is the protocol every adapter
implements: `get_eod_bars(symbol, start, end)`, `get_index_constituents(index, as_of)` (the
point-in-time / survivorship-bias-free membership — checks each symbol that was *ever* in the
index against its membership flag on that date, not today's constituent list), and
`get_universe_symbols(index)` (the full historical roster — every symbol ever in the index,
used to bulk-load bars once before filtering to each day's actual membership; see
[Dynamic universe](#dynamic-point-in-time-universe) below). Two optional bulk extensions —
`get_eod_bars_bulk` and `get_constituents_frame` — let a feed serve a whole roster or a full
membership matrix in one call instead of one per symbol/day; `DuckDBFeed`
([`data/timeseries_db.py`](../backend/app/data/timeseries_db.py)) implements both by querying
the Parquet cache directly via DuckDB (one SQL scan across many files), and is the `primary`
leg of `CompositeFeed` in `default_feed`. See [DATA.md](DATA.md) for what's synced and how.

## Dynamic (point-in-time) universe

`BacktestEngine.run` takes either `universe: list[str]` (a fixed symbol list) or
`universe_index: str` (a Norgate watchlist/index name) — exactly one, validated at the top of
`run()`. When `universe_index` is set: the engine calls `get_universe_symbols` once to bulk-load
bars for the full historical roster, then at each signal day calls `get_index_constituents`
to get that day's actual point-in-time membership and restricts `snapshot.bars` to just those
symbols. A strategy written against a dynamic universe never hardcodes tickers — it sees
`list(snapshot.bars.keys())`, whatever that was on that date — so "run this against everyone
in the S&P 500" is a real, survivorship-bias-free operation instead of a fixed list someone
maintains by hand.

**Performance caveat, not hidden**: `get_index_constituents` on live Norgate iterates the
entire roster per call — fine for something like the Dow 30, slow for the S&P 500 without the
Parquet cache synced first (`scripts/sync_norgate_cache.py`). Large universes should always
go through the cache.

## Strategy code execution: trust model

The Strategy Console, Portfolio Builder, and Risk & Optimization pages all let a user submit
raw Python code that gets `exec`'d server-side
([`engine/runner.py`](../backend/app/engine/runner.py)). This is a deliberate design choice,
not an oversight — the entire premise of the product is "run custom code, including live,"
the same way a Jupyter notebook or QuantConnect research environment does for its own
authenticated user.

What this means concretely:

- Builtins are trimmed to a safe-ish subset (no `open`, `__import__`, `eval`, `exec`, file or
  process access) — a baseline, not real isolation.
- **Two wall-clock safety nets exist (2026-08-01), neither of which is a hard kill**:
  `BacktestEngine.run`'s `max_execution_seconds` (default 60s) is checked between rebalance days
  and raises `StrategyExecutionTimeout` if cumulative strategy time runs over — this bounds a
  strategy that keeps returning normally but accumulates too much time across many days (an
  accidental O(n^2) loop, reading far more history than needed), and it costs nothing extra to
  wire in since every API handler already has a catch-all `except Exception`. Background jobs
  (`core/jobs.py`) separately get marked "error" for a polling client after 15 minutes even if
  the underlying thread is still running. Neither can forcibly stop a single `on_rebalance` call
  that itself hangs (Windows doesn't support the usual `signal.alarm` approach for a true kill,
  and Python has no clean way to kill a thread) — that specific case (one call, genuine infinite
  loop, never returns control) still runs until the process itself restarts.
- **A background-job concurrency cap (2026-08-06)**: `core/jobs.py`'s `MAX_CONCURRENT_JOBS`
  (default 2, env-overridable) is a bounded semaphore so at most that many CPU-bound jobs
  (backtests, optimizers) execute at once — excess submissions queue in their daemon thread in
  order instead of all running together and thrashing the GIL. This is a *stability* cap (jobs
  slow each other down), not a security one.
- There is **no resource limiting** (memory/CPU) — a pathological strategy can still exhaust
  memory in-process, and a single hung call (see above) still burns CPU in the background.

**This is only appropriate because the trust boundary is "the terminal's own operator" — bound
to localhost, with authentication provided by the edge IAM layer if the app is ever deployed**
(the audit's Phase F #1; the docs previously called this "authenticated operator" with no auth
implemented — today the actual boundary is the localhost bind). If this product is ever extended
to run strategies submitted by users you don't fully trust — e.g. a multi-tenant SaaS version —
this must move to subprocess or container isolation with a real OS-level kill signal and
CPU/memory limits *before* that happens. Don't treat the current timeouts as sufficient for that
case — they bound the damage from *slow* code, not a hard sandbox against a single hung or
malicious call.

The read-only MCP server ([docs/MCP.md](docs/MCP.md)) shares this trust model: it is another
interface into the same localhost process, spawning a separate process via stdio for local
agents (zero network surface) or mounting a token-gated HTTP transport when explicitly enabled.

## Analytics: ex post vs. ex ante

These are architecturally different problems, kept in separate modules on purpose:

- **Ex post** ([`analytics/ex_post.py`](../backend/app/analytics/ex_post.py)) is realized-return
  math: given two return series (portfolio, benchmark), compute active return, tracking
  error, information ratio, hit rate, max drawdown, Sharpe. No model required — it's
  arithmetic over what already happened.
- **Ex ante** ([`analytics/ex_ante.py`](../backend/app/analytics/ex_ante.py)) is forecasted
  risk: given target weights and a covariance/factor model, project tracking error or VaR
  *before* the strategy has traded. Backed by a Ledoit-Wolf shrinkage covariance by default, with
  a PCA statistical factor model ([`analytics/factor_model.py`](../backend/app/analytics/factor_model.py))
  selectable as an alternative risk model in Risk & Optimization.

## Cost & financing model

`analytics/costs.py` defines `CostModel` — commission/slippage (bps of turnover), a daily-
accrued MER, and financing interest on any gross exposure beyond 1.0x NAV, collateralized at
a haircut and drawn from a modeled revolver. Defaults are grounded in real convention, not
invented: **102% collateral haircut** is the standard US equity securities-lending margin and
the Canadian mutual-fund regulatory minimum for repo collateral; the **financing rate**
(4.5% base + 1.0% spread) mirrors how SOFR-referenced portfolio financing is actually priced;
**commission/slippage** as bps-of-turnover is standard backtesting practice (commissions are
the easy, roughly-fixed part of transaction costs; slippage the harder, liquidity-dependent
part).

The **4.5% financing base rate is only the fallback** used when the historical Norgate
`%3MTCM` short-rate series hasn't been synced (`scripts/sync_risk_free_rates.py`, see
[DATA.md](DATA.md#risk-free-rate-cache)). Once synced, `apply_cost_model` charges each
backtest day's *actual* historical rate (same series `ex_post.py`'s Sharpe/Sortino
use) plus `financing_spread` instead of one flat rate for the whole backtest — so leverage
drawn in a near-zero-rate period isn't charged the same financing cost as leverage drawn during
a high-rate period. `CostModel.use_historical_financing_rate` (default `true`) is the escape
hatch: `ZERO_COST` sets it `false` so a "no cost" run is genuinely zero-cost regardless of
whether the historical series is synced.

`BacktestEngine.run(..., cost_model=None)` — `None` (the default) means no costs applied at
all, reproducing the engine's original behavior exactly, so nothing that predates the cost
model needed to change. When a `CostModel` is supplied, `apply_cost_model` (in
`engine/backtest.py`, public — not engine-private, see below) walks NAV forward day by day:

- **Turnover** — `Σ|w_new - w_old|` between consecutive rebalances — drives trading costs.
- **Leverage** — `Σ|w|` from the weights just decided — anything over 1.0x is `excess`;
  `collateral_required = excess * NAV * haircut` is the modeled revolver draw for that day;
  financing interest is `draw * annual_rate / 252`.
- **MER** accrues every day regardless of rebalancing: `NAV * mer_annual / 252`.
- `net_return = gross_return - (trading_cost + financing_interest + mer) / prior_NAV`, then
  `NAV` compounds forward on `net_return`.

`BacktestResult` gained `net_returns`, `nav`, `leverage_ratio`, `revolver_draw`, `turnover`,
and `cost_totals` (dollar totals plus each annualized as a % of average NAV — trading costs
and financing costs annualized this way plus MER's realized rate together form **TER**, this
project's explicit definition: MER + realized trading expense ratio + realized financing
expense ratio. The term is genuinely inconsistent across the industry — this is a documented
choice, not an assumption of universal meaning).

**Known simplification, not hidden**: all exposure beyond 1.0x NAV is financed identically
whether it comes from a long position or a short — a real short-borrow desk prices individual
"hard to borrow" names very differently. Fine for a research/backtesting engine; would need
real desk-level borrow rates before this became a live trading cost model.

## Multi-strategy blending and optimization

`engine/sleeves.py` provides `compute_sleeve_returns` — runs each of several strategies
independently through `BacktestEngine` (gross of costs) and returns their full
`BacktestResult`s, aligned to the same benchmark. Two more helpers there — `sleeve_returns_frame`
and `blend_sleeves` — combine sleeves' gross returns, turnover, and leverage into one blended
series, weighted by capital allocation (`abs(weight)` for turnover/leverage, since a short
allocation to a sleeve still trades and still consumes exposure). **The cost model is applied
once, at this blended level** — a fund pays one MER and finances against its total exposure,
not one per sleeve. This is the shared primitive behind two features:

- **Portfolio Builder** (`api/portfolio.py`): takes user-specified weights per sleeve
  (allocation dials in the UI), blends, then applies the cost model to get net-of-cost
  performance. Weights don't have to sum to 1 — `capital_allocation_leverage` (the sum of
  their absolute values) is reported separately from the day-by-day trading `leverage_ratio`
  the cost model actually uses.
- **Risk & Optimization** (`api/risk.py`, `analytics/optimizer.py`): computes each sleeve's
  sample mean (`mu`) and covariance (`Sigma`) from **gross** returns (asset-level return
  characteristics — costs shouldn't distort the optimizer's view of the assets themselves),
  solves `maximize mu·w - risk_aversion * w'Σw` subject to per-sleeve weight bounds and a
  gross leverage cap via `scipy.optimize.minimize` (SLSQP), then blends the *resulting*
  weights the same way Portfolio Builder does and applies the cost model afterward. The
  "efficient frontier" sweeps `risk_aversion` across a range and re-solves at each point —
  a simple mean-variance model with no factor risk model, meant as a starting point for "what
  allocation would have worked historically, given these bounds," not a production risk system.

## Strategy Library

`core/strategy_store.py` persists named strategies (`SavedStrategy`: id, name, code, and
exactly one of `symbols`/`universe_index`) to a JSON file, same pattern as `settings_store.py`.
`api/strategy_library.py` exposes full CRUD. This exists so a strategy written once in the
Strategy Console can be picked — possibly several at once, via the frontend's
`StrategyPicker` component — into Portfolio Builder or Risk & Optimization sleeves, instead
of re-pasting its code every time. Ad-hoc, unsaved custom-code sleeves remain available
alongside the library in both pages — saving isn't required to use a strategy, just to reuse it.

## Frontend

Next.js (App Router) + TypeScript + Tailwind, deliberately dense rather than spacious — the
brief was "a terminal, not a vibe-coded web app." Design tokens (colors, categorical palette)
live in [`globals.css`](../frontend/src/app/globals.css) as CSS custom properties. Charts use
TradingView's `lightweight-charts` (not the hosted TradingView widget — the open-source
canvas-rendering library) via a few thin wrapper components:

- `PerformanceChart` — a fixed two-series (portfolio vs. benchmark) chart; still used where
  only two series are needed.
- `MultiSeriesChart` — an arbitrary list of named series; used everywhere gross/net/benchmark
  or per-sleeve overlays are shown (Overview, Portfolio Builder, Risk & Optimization). Also
  used for the NAV/revolver-draw charts via its `valueFormat="dollar"` option (percent is the
  default; lightweight-charts needs an actual `PriceFormatCustom` formatter function for
  dollars, not just a different number). Note: this component's chart-creation effect must
  reset `seriesRefs.current = []` in its cleanup — without that, React Strict Mode's
  dev-mode double-invoke leaves stale series references pointing at an already-disposed
  chart instance, which throws on the next `removeSeries` call. (This was a real bug, not a
  hypothetical — see git history if you hit something similar.)
- `WaterfallChart` — a plain horizontal-bar breakdown (not a true connected waterfall shape,
  deliberately: annualized cost components don't sum exactly against annualized gross/net
  returns due to compounding, so a shape implying exact additivity would overstate precision).
- `StrategyPicker` — checkbox multi-select over the strategy library, used by Portfolio
  Builder and Risk & Optimization to add sleeves.

`AllocationDial` is a hand-rolled radial control (drag vertically to change value) rather than
a plain range slider, since the brief specifically asked for dials, not sliders.
