# Data: live Norgate access (no local market-data store)

Heimdall uses Norgate Data as its sole market-data source. The Norgate Data Updater (NDU) is a
Windows-only app holding Norgate's proprietary database and exposing a local HTTP API
(`localhost:38889/api/v1/`); Linux Docker containers reach it on the Windows host via
`host.docker.internal`. There is **no local market-data database, Parquet cache or DuckDB
store** in the application: fetching per run goes into bounded in-process memory and is
discarded at the end. Only our own data (settings, saved strategies/portfolios, notebooks,
accounting ledger, blotter) is persisted.

## Engines

- **Accounting engine** (`app/accounting/`): fetches per-run data via
  `app/data/norgate_live_source.py` — raw (NONE) prices plus CAPITAL-adjusted prices for split
  inference/signals, dividends from the raw series, instrument/futures metadata, point-in-time
  index membership, FX series and economic rate series. It uses an in-memory `date -> set`
  membership map and drops everything when the run ends.
- **Legacy DataFeed routes** (`app/data/norgate_live_feed.py`): live Norgate implementation of
  the old DataFeed protocol with bounded in-memory caches and in-memory GICS sector lookups.
  Nothing writes vendor data to disk.
- **Research Lab** (`app/research/service.py`): live catalog/search, symbol snapshots and
  point-in-time index membership. Its symbol catalog and membership frames are bounded
  in-process caches only (time-bounded, dropped on restart); no vendor data is written to disk.

## Norgate facts used by the platform

- `price_timeseries` adjustment settings: `NONE` (raw/unadjusted) and `CAPITAL` (split/capital
  adjustments only). Raw columns include Open/High/Low/Close/Volume/Turnover/Unadjusted Close/
  Dividend; futures add Open Interest and continuous Delivery Month.
- Norgate does not expose explicit split ratios; split factors are inferred per date from
  `CAPITAL_close / raw_close`. Dividends are dated on the day before the ex-date (the
  entitlement date), matching the ledger's dividend crediting day.
- Point-in-time index membership: `watchlist_symbols("<Index> Current & Past")` gives the full
  historical roster; `index_constituent_timeseries(symbol, "<Index>")` gives the day-by-day
  constituent flag.
- Futures metadata: `point_value`, `tick_size`, `margin` (initial margin per contract),
  `first_notice_date`, market/session symbols. Continuous symbols start with `&` (signals only,
  rejected for order routing); individual contracts look like `ES-2026H`.
- Symbol conventions: Canadian equities end `.ca` (e.g. `RY.ca`); delisted names embed the date
  (e.g. `ACO.Y-202512.ca`). US symbols have no suffix.
- FX pairs are 6-letter crosses (`CADUSD`, `USDCAD`, ...). Economic/rate series are prefixed
  with `%` (e.g. `%FFYE` US Fed Funds Effective, `%CACRT` BoC overnight target). Rate series are
  quoted in percent and converted to decimal by the accounting service.

## Historical depth and entitlement

History depth depends on the local Norgate subscription/trial. `backend/scripts/probe_norgate_capabilities.py`
prints the databases/watchlists/futures sessions available to the current entitlement.

## Risk-free rate / policy rates

The accounting engine defaults policy rates to `%FFYE` for USD and `%CACRT` for CAD when
present; a flat `default_policy_rate` or per-currency `policy_rate_symbols` in Settings can
override this. Legacy analytics still use `EngineSettings.risk_free_rate` (fallback flat rate)
or the synced rate series if present.
