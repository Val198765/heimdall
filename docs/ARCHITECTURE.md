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

## One code path, backtest and live

A strategy is a function: `on_rebalance(snapshot: MarketSnapshot) -> dict[str, float]`
(target weights). This is the `Strategy` protocol in
[`engine/strategy.py`](../backend/app/engine/strategy.py). `BacktestEngine` and (eventually)
a live execution loop both call the *same* function — only the adapter underneath differs:

- Backtest: `BacktestEngine.run` feeds it historical snapshots and simulates fills.
- Live (not yet implemented — see [`live/execution.py`](../backend/app/live/execution.py)):
  would feed it the latest snapshot and hand the resulting weights to a real
  `ExecutionAdapter.submit_target_weights`.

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
       │  sync_norgate_cache.py (ETL, run once per close)
       ▼
Parquet cache (backend/data/cache/) — portable, fast
       │
       ▼
CachedFeed  ──┐
              ├──► CompositeFeed  ◄── what every API route actually uses
NorgateFeed ──┘     (cache first, live fallback on a miss)
```

`DataFeed` ([`data/feed.py`](../backend/app/data/feed.py)) is the protocol every adapter
implements: `get_eod_bars(symbol, start, end)` and `get_index_constituents(index, as_of)`
(the latter is point-in-time / survivorship-bias-free — it checks each symbol that was
*ever* in the index against its membership flag on that date, not today's constituent list).

`JMTLBlendedFeed` ([`data/jmtl_feed.py`](../backend/app/data/jmtl_feed.py)) is a stub adapter
meant to re-point the JMTL index-series engine's leverage/roll logic at Norgate-sourced bars.
Not wired up yet.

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
- There is **no hard timeout** on strategy execution (Windows doesn't support the usual
  `signal.alarm` approach; this needs a proper subprocess/thread-based watchdog).
- There is **no resource limiting** (memory/CPU) — a pathological strategy can still hang or
  exhaust memory in-process.

**This is only appropriate because the trust boundary is "the terminal's own authenticated
operator," not "any internet user."** If this product is ever extended to run strategies
submitted by users you don't fully trust — e.g. a multi-tenant SaaS version — this must move
to subprocess or container isolation with real CPU/memory/time limits *before* that happens.
Don't treat the current trimmed-builtins approach as sufficient for that case.

## Analytics: ex post vs. ex ante

These are architecturally different problems, kept in separate modules on purpose:

- **Ex post** ([`analytics/ex_post.py`](../backend/app/analytics/ex_post.py)) is realized-return
  math: given two return series (portfolio, benchmark), compute active return, tracking
  error, information ratio, hit rate, max drawdown, Sharpe. No model required — it's
  arithmetic over what already happened.
- **Ex ante** ([`analytics/ex_ante.py`](../backend/app/analytics/ex_ante.py), currently a stub)
  is forecasted risk: given target weights and a covariance/factor model, project tracking
  error or VaR *before* the strategy has traded. This needs an actual risk model — a choice
  not yet made (sample covariance vs. shrinkage estimator vs. factor model).

## Multi-strategy blending and optimization

`engine/sleeves.py` provides `compute_sleeve_returns` — runs each of several strategies
independently through `BacktestEngine` and returns their aligned daily return series. This
is the shared primitive behind two features:

- **Portfolio Builder** (`api/portfolio.py`): takes user-specified weights per sleeve
  (allocation dials in the UI) and computes `blended_returns = Σ weight_i * sleeve_returns_i`.
  Weights don't have to sum to 1 — the sum of their absolute values is reported as gross
  leverage.
- **Risk & Optimization** (`api/risk.py`, `analytics/optimizer.py`): given the same sleeve
  return series, computes their sample mean (`mu`) and covariance (`Sigma`), then solves
  `maximize mu·w - risk_aversion * w'Σw` subject to per-sleeve weight bounds and a gross
  leverage cap, via `scipy.optimize.minimize` (SLSQP). The "efficient frontier" shown in the
  UI sweeps `risk_aversion` across a range and re-solves at each point — it's a simple
  mean-variance model with no transaction costs and no factor risk model, meant as a
  starting point for "what allocation would have worked historically, given these bounds,"
  not a production risk system.

## Frontend

Next.js (App Router) + TypeScript + Tailwind, deliberately dense rather than spacious — the
brief was "a terminal, not a vibe-coded web app." Design tokens (colors, categorical palette)
live in [`globals.css`](../frontend/src/app/globals.css) as CSS custom properties. Charts use
TradingView's `lightweight-charts` (not the hosted TradingView widget — the open-source
canvas-rendering library) via two thin wrapper components:

- `PerformanceChart` — two fixed series (portfolio vs. benchmark), used on Overview and Risk pages.
- `MultiSeriesChart` — an arbitrary list of named series, used on Portfolio Builder to overlay
  the blend, benchmark, and each sleeve. Note: this component's chart-creation effect must
  reset `seriesRefs.current = []` in its cleanup — without that, React Strict Mode's
  dev-mode double-invoke leaves stale series references pointing at an already-disposed
  chart instance, which throws on the next `removeSeries` call. (This was a real bug, not a
  hypothetical — see git history if you hit something similar.)

`AllocationDial` is a hand-rolled radial control (drag vertically to change value) rather than
a plain range slider, since the brief specifically asked for dials, not sliders.
