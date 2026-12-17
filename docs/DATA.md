> **Update (accounting engine / no cache):** The ledger-backed engine in
> `app/accounting/` does **not** use the Parquet cache described below. It fetches per-run
> data in memory through `app/data/norgate_live_source.py` (parallel NDU HTTP requests, raw +
> CAPITAL-adjusted series, inferred split factors, point-in-time membership map) and writes
> nothing to disk. The cache/sync pipeline below is retained only for the legacy vectorised
> research engine and is deprecated; auto-sync is off by default. See
> [ACCOUNTING.md](ACCOUNTING.md) for Norgate API details.

# Data: what's where

This describes the Norgate source data and the local cache built from it — what each
database/watchlist actually contains, what's in each cached file, and how the sync keeps the
cache current. See [ARCHITECTURE.md](ARCHITECTURE.md#data-layer-acquisition-vs-consumption) for
the acquisition/consumption split (NorgateFeed vs. the DuckDB-backed cache) and
[ROADMAP.md](ROADMAP.md) for the plan this grew out of.

## Norgate's databases (`norgatedata.databases()`)

Norgate groups symbols into named databases. The ones this project uses:

| Database | What it is | Symbol count (this account, 2026-07) |
|---|---|---|
| `US Equities` | Every currently-listed US equity Norgate covers | ~14,500 |
| `US Equities Delisted` | Every US equity Norgate used to cover but no longer lists (bought out, bankrupt, delisted) — needed for survivorship-bias-free backtests, since a strategy run only against *currently listed* names silently excludes every company that failed | ~1,400 |
| `US Indices` | Index *price/breadth series* themselves (e.g. `$SPX`, plus internal breadth tickers like `#AMEXADV`) — not constituent membership, that's a separate call (`index_constituent_timeseries`), see below | ~1,600, largely irrelevant to this project |
| `Cash Commodities`, `Continuous Futures`, `Economic`, `Forex Spot`, `World Indices` | Not used by this project (equities-only terminal so far) | — |

`scripts/sync_norgate_cache.py --all-equities` pulls every symbol in `US Equities` and
`US Equities Delisted` — i.e. every US equity Norgate has ever served, live or dead. This is
what "make sure we have everything" means concretely: not literally every Norgate database,
but the complete US equity universe (its whole point, for this project).

## Watchlists = index membership (`norgatedata.watchlists()`)

A *watchlist* is a different concept from a database — it's a named symbol list, and Norgate
publishes one pair per index: `"<Index> Current & Past"` (every symbol that was **ever** a
constituent — survivorship-bias-free) and the bare `"<Index>"` (just today's constituents).
This project always uses the `Current & Past` form (see `BacktestEngine`'s dynamic-universe
handling in [ARCHITECTURE.md](ARCHITECTURE.md#dynamic-point-in-time-universe)) —
`norgatedata.index_constituent_timeseries(symbol, index_name)` then gives that symbol's
day-by-day membership flag, which is what `sync_membership_incremental` turns into the cached
date x symbol matrix.

Norgate publishes ~60 watchlists total — every major index plus sector-cut/superset variants
(e.g. `Nasdaq 100 + Q-50 Superset`, `Russell Micro Cap excl Russell 2000`). `sync_norgate_cache.py
--all-major-indices` syncs a **curated subset**, not all ~30 base indices — the standard,
widely-recognized ones spanning large/mid/small cap across both major exchanges:

- Dow Jones Industrial Average
- S&P 100, S&P 500, S&P MidCap 400, S&P SmallCap 600, S&P Composite 1500
- Nasdaq 100, Nasdaq Composite
- NYSE Composite
- Russell 1000, Russell 2000, Russell 3000

Any other watchlist Norgate offers can still be synced on demand:
`--watchlist "<Index> Current & Past" --index "<Index>"`.

## Where prices actually live: one consolidated file, not one per symbol

`scripts/sync_norgate_cache.py` writes every symbol's price history into a single file,
`backend/data/cache/prices_all.parquet` (one `symbol` column, all symbols) — not the older
one-file-per-symbol layout described below, which is now a read fallback only (for a cache
that hasn't been re-synced since this changed). See
[ENGINE_ISSUES.md](ENGINE_ISSUES.md) §12 for why: through Docker's Windows↔container bind
mount, each of the old 16,066 individual file opens cost ~6.5ms (300-800x native), dominating
real backtest time regardless of query speed. An already-synced cache can be migrated
immediately with `scripts/migrate_price_cache.py` (no Norgate calls — pure local
consolidation) instead of waiting for the next sync to touch every symbol. `DuckDBFeed.
get_eod_bars_bulk` (`app/data/timeseries_db.py`) reads the consolidated file when present,
falling back to the per-symbol layout otherwise.

## What's in a cached price row (same columns whether read from the consolidated file or the legacy per-symbol layout)

Indexed by `Date` (plus a `symbol` column in the consolidated file). Columns, straight from
`norgatedata.price_timeseries`:

| Column | Meaning |
|---|---|
| `open`, `high`, `low`, `close` | Corporate-action-adjusted OHLC (splits/dividends folded in — this is what return calculations should use) |
| `volume` | Adjusted share volume |
| `Turnover` | Dollar volume for the day |
| `Unadjusted Close` | Close price with **no** corporate-action adjustment — the actual historical traded price, useful for sanity-checking against a chart, not for return math |
| `Dividend` | Cash dividend paid that day, if any (0.0 otherwise) |

**Known limitation of this account's data window, not a bug in this project's code**: live
price history currently returned by this Norgate connection is capped to a rolling ~501
trading days (~2 years) regardless of the `--start` requested — verified by requesting
`start_date="1970-01-01"` and getting back the same ~2-year window. If your Norgate plan
serves deeper history, nothing in the cache or sync logic limits it; the cap is coming from the
live `norgatedata.price_timeseries` call itself.

## What's in a cached membership file (`backend/data/cache/membership/<INDEX>.parquet`)

Indexed by `Date`, one boolean (0/1) column per symbol that was ever a constituent — `1` means
"a member of `<INDEX>` on this date." This is what `BacktestEngine.run`'s dynamic-universe path
slices per rebalance day to get point-in-time constituents (see
[ARCHITECTURE.md](ARCHITECTURE.md#dynamic-point-in-time-universe)).

## Risk-free rate cache (`backend/data/cache/rates/risk_free_rate_daily.parquet`)

Built by `scripts/sync_risk_free_rates.py`, **not** part of `sync_norgate_cache.py` (separate
one-off script, same underlying Norgate connection). Pulls `%3MTCM` (3-Month Treasury Constant
Maturity rate — the bond-equivalent-yield convention, not `%IRX`'s discount-rate convention)
and forward-fills it onto every calendar day from its first observation through today. Columns:
`rate_pct` (e.g. `3.63` means 3.63%/year), `source` (`"%3MTCM"`).

History depth depends entirely on what the local Norgate Data Updater license provides — a
fresh/trial NDU install may only cover the last couple of years, not decades back. Unlike the
old FRED-based version of this script, there's no synthetic pre-series splice; dates outside
the synced series' coverage fall back to the flat `EngineSettings.risk_free_rate` (see
`core/risk_free_rates.py::effective_risk_free_rate`). No scheduled refresh — this is a
deliberate one-time backfill, not a daily sync; re-run the script manually to bring it forward.

`core/risk_free_rates.py::load_daily_risk_free_rate()` returns `None` gracefully when the
parquet doesn't exist yet, so every caller (`ex_post.py`'s Sharpe/Sortino, and
`engine/backtest.py::apply_cost_model`'s financing rate) falls back to the flat Settings scalar
— see [ARCHITECTURE.md](ARCHITECTURE.md#cost--financing-model).

## Fundamental data — investigated, not usable for backtesting

Norgate exposes `norgatedata.fundamental()` / `sharesoutstanding()` / `sharesfloat()` /
`financial_summary()`, but it's much thinner than it sounds and is **not wired into this
project**:

- `sharesoutstanding("AAPL")` / `sharesfloat("AAPL")` return a single **current** value plus its
  as-of date (e.g. `(14687400000.0, '2026-05-06')`) — no historical time series through this
  API. There's no way to ask "what were shares outstanding on 2020-01-01," which is what a
  point-in-time backtest would need — using today's value across historical dates would be
  lookahead bias.
- `financial_summary("AAPL")` returns a free-text paragraph (e.g. "revenues increased 6% to
  $416.16B..."), not structured numeric fields — no P/E, EPS, book value, or revenue as a
  queryable series.

Realistic uses are limited to **current-only** display/filtering (e.g. a market-cap column in
a live Watchlist, or a live/paper-trading universe filter) — not a backtestable factor. Not
built out for now since nothing in this terminal currently needs a current-only, non-historical
data point.

## The manifest (`backend/data/cache/manifest.json`)

Written by every sync run. Two sections:

- `prices.<SYMBOL>`: `first_date`, `last_date`, `rows`, `synced_at` (wall-clock time of the last
  successful sync) — or `last_error` if the most recent attempt failed (symbol kept, not
  dropped, so a transient IPC hiccup doesn't lose history).
- `membership.<INDEX>`: `symbol_count`, `first_date`, `last_date`, `synced_at`.

Surfaced at `GET /data-coverage` and in the Settings page's "Data Cache Coverage" panel — cache
freshness and gaps are visible instead of only showing up as a cryptic cache-miss error mid-backtest.

## How the sync stays incremental and non-destructive

`scripts/sync_norgate_cache.py`, run with no `--full` flag (the default):

- **A symbol already cached** is only re-fetched from `(cached last date − --lookback-days)`
  forward — a short trailing window re-pulled on every run to catch late corrections Norgate
  sometimes backfills (dividend reclassifications, split adjustments), not the whole history.
- **A brand-new symbol** gets a full fetch (from `--start`, default far enough back to hit
  whatever window the account actually serves).
- **Membership** is small enough to always re-derive in full from the live `Current & Past`
  watchlist, but merged onto the existing cached frame (`combine_first`) rather than replacing
  it — a symbol/date the cache already had is kept even if the fresh watchlist call no longer
  returns it. Concretely: **a name that gets delisted, or drops out of an index, never
  disappears from the local cache** — it just stops gaining new dates. That's the "fine if
  Norgate doesn't have it anymore" behavior asked for: additive-only, never destructive.

Run it with no arguments beyond what you want synced — `--all-equities --all-major-indices`
for a full refresh of everything this project uses, or `--symbols AAPL MSFT` for a quick
top-up of a couple of names before a specific backtest.

### Parallelism: the sync is fast now

Every symbol is an independent HTTP pull, so the *fetch* still happens
**concurrently through a thread pool** (`--parallel N`, default **8**; `--parallel 1` restores
the old fully-sequential behavior) -- that part hasn't changed. The *write* has: each symbol's
fetched data is held in memory and the whole consolidated cache is written once at the end of
the run (see the section above), not once per symbol as it used to be. The first full sync
(`--all-equities`, ~16k live + delisted US names) went from ~1 hour+ to a few minutes on a
typical machine, and slow/backoff symbols (delisted names, NDU retries) overlap instead of
blocking the queue. The daily
auto-sync (HEIMDALL_AUTO_SYNC_ENABLED) and the Settings "Sync now" button both get the
default parallelism automatically. NDU is a localhost HTTP API and the `norgatedata` client
is a thread-safe `requests.Session`, so bump `--parallel 16` freely on a beefier machine.
If a sync process is killed mid-run (container restart, Docker Desktop flap), the progress
snapshot goes stale after 15 minutes and the status unwedges itself (`core/auto_sync.py`'s
`is_sync_running`); the next launch resumes incrementally from the manifest — nothing is
re-downloaded from scratch.
