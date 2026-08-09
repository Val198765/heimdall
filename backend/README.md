# Heimdall — Backend

FastAPI + pandas/numpy/scipy engine. See the [root README](../README.md) for the full project
overview, [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md) for design decisions, and
[docs/API.md](../docs/API.md) for the endpoint reference.

## Setup

```bash
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"     # .venv/bin/pip on macOS/Linux
.venv/Scripts/python -m uvicorn app.main:app --port 8000
```

Interactive API docs: `http://localhost:8000/docs`.

Real Norgate data (rather than the local Parquet cache) requires the
[Norgate Data Updater](https://norgatedata.com/) running locally — Windows only. Everything
else (the API server, the engine, the cache) runs anywhere Python 3.12 runs.

## Optional: live paper trading (Interactive Brokers)

Everything above (backtesting, strategy building, portfolio construction, risk/optimization)
works with no broker connection at all. The **Live Trading** section only needs a broker if
you actually want to place paper orders. Two supported setups:

**A. Containerized Gateway (Docker stack).** `docker compose up` already includes an
`ibgateway` service (IB Gateway in paper mode) + a `novnc` browser console. It auto-logs-in
with `IBKR_USERNAME`/`IBKR_PASSWORD` from the project-root `.env` (see `.env.example`), and
IBKR's 2FA prompt is accepted in the console at `http://localhost:6080`. The backend reaches
it automatically (`HEIMDALL_IBKR_HOST=ibgateway`, `HEIMDALL_IBKR_PORT=4004`). See the
top-level README's "Live trading in Docker" section for the full login story.

**B. Host-installed Gateway/TWS.** Install
[IBKR Trader Workstation (TWS)](https://www.interactivebrokers.com/en/trading/tws.php)
or [IB Gateway](https://www.interactivebrokers.com/en/trading/ib-gateway.php) (Gateway is
lighter weight — no charts/trading UI, just the API socket) and log in with a **paper
trading account** (free to create from an existing or demo IBKR account). Windows:
`scripts/setup/download_ibkr_gateway.ps1` downloads the official installer and launches it
for you (skips the download entirely if `C:\Jts\ibgateway` already exists; pass `-Force` to
reinstall anyway) — no credentials needed to install, only to log in afterward. In
TWS/Gateway: enable the API (`Configure -> Settings -> API -> Settings`, check
"Enable ActiveX and Socket Clients"), and confirm the socket port matches
`HEIMDALL_IBKR_PORT` in your `.env` (defaults to `4002`, IB Gateway's paper port — TWS's
paper port is `7497`, so set `HEIMDALL_IBKR_PORT=7497` if using TWS instead of Gateway).
Leave TWS/Gateway running while the backend is up. No API key or credentials go in `.env` —
the running Gateway/TWS session is already authenticated; the backend just connects to its
local socket.

This build only ever connects to IBKR's designated **paper-trading** ports (`4002` Gateway /
`7497` TWS, plus `4004` — the containerized Gateway's forwarded paper socket) — see
`app/live/ibkr_client.py`'s `PAPER_PORTS` guard, which refuses to connect to the live-money
ports (`4001`/`7496`) even if misconfigured.

## Project layout

```
app/
  data/       # DataFeed protocol + adapters (see docs/ARCHITECTURE.md for the acquisition/
              #   consumption split): NorgateFeed, DuckDBFeed, CompositeFeed
  engine/     # Strategy protocol, BacktestEngine (timing + cost/NAV walk), strategy code
              #   runner, sleeves.py (multi-sleeve blending)
  analytics/  # ex_post (realized metrics), ex_ante (Ledoit-Wolf shrinkage covariance +
              #   forecasted TE/VaR/CVaR), optimizer (mean-variance, risk-budgeted,
              #   Michaud resampling, efficient frontier), fundamental_law, attribution
              #   (Brinson-Fachler), crowding, liquidity, stress_testing, treynor_black
  live/       # IBKR paper-trading execution adapter (ibkr_client.py wraps ib_async),
              #   holdings-aware rebalancing, client-id pooling
  reporting/  # Tear-sheet export (PDF via reportlab/matplotlib, Excel via openpyxl)
  api/        # One router module per resource, all mounted under /api in main.py;
              #   schemas.py holds response shapes shared across backtest/portfolio/risk
  core/       # App config, engine settings persistence, strategy/portfolio library
              #   persistence, trade blotter store
scripts/
  sync_norgate_cache.py         # ETL: Norgate -> Parquet cache (run on Windows, once per close)
  sync_risk_free_rates.py       # ETL: Norgate %3MTCM -> risk-free rate Parquet cache (one-time backfill)
  test_norgate_pull.py          # manual smoke test: pull real EOD bars
  test_norgate_constituents.py  # manual smoke test: pull real index membership
tests/        # pytest suite — all synthetic data, no live Norgate connection required
```

## Running tests

```bash
.venv/Scripts/python -m pytest -q
.venv/Scripts/python -m ruff check .
```

The test suite never touches live Norgate or the Parquet cache — every test constructs a
`FakeFeed` with deterministic synthetic data, so it runs identically on any machine,
including CI without a Norgate license.

To manually verify against **real** Norgate data (requires NDU running):

```bash
.venv/Scripts/python scripts/test_norgate_pull.py
.venv/Scripts/python scripts/test_norgate_constituents.py
```

## Syncing the Norgate cache

```bash
.venv/Scripts/python scripts/sync_norgate_cache.py \
  --symbols SPY AAPL MSFT \
  --watchlist "Dow Jones Industrial Average Current & Past" \
  --index "Dow Jones Industrial Average" \
  --start 1990-01-01
```

Writes to `backend/data/cache/prices_all.parquet` (one consolidated file, all symbols — see
[docs/DATA.md](../docs/DATA.md) for why), `backend/data/cache/membership/{index}.parquet`,
`backend/data/cache/classifications/` (GICS sector/industry, via `--sync-classifications`), and
`backend/data/cache/rates/risk_free_rate_daily.parquet` (via the separate
`scripts/sync_risk_free_rates.py`). All gitignored — machine-local runtime state, not source —
except a `.gitkeep` so `backend/data/cache/` exists in a fresh clone even before anything is
synced.

**There is no persistent `.duckdb` database file anywhere.** `DuckDBFeed`
([timeseries_db.py](app/data/timeseries_db.py)) opens an **in-memory** DuckDB connection
(`duckdb.connect()`, no path argument) and queries the Parquet files above directly via SQL
(`read_parquet(...)`) — DuckDB here is a fast bulk-read query engine over Parquet, not a
database you'd back up or inspect as a `.db` file. The Parquet files themselves are the entire
persistent cache; delete `backend/data/cache/` and the next request just re-syncs (or falls back
to live Norgate) with nothing lost beyond re-fetch time.

Every API route reads through `data/default_feed.py`'s `CompositeFeed`, which tries this cache
first and falls back to live Norgate on a miss — so syncing is an optional speed/portability
optimization, not a prerequisite for the backend to work.

## Adding a dependency

Dependencies in `pyproject.toml` are pinned to exact versions (`==`), not ranges — this is a
deliberate project convention, not a default. When adding one, pin it the same way:

```bash
.venv/Scripts/pip index versions <package>   # see what's available
# add "<package>==<version>" to pyproject.toml, matching the style already there
.venv/Scripts/pip install -e ".[dev]"
```

## License

Apache 2.0 — see [LICENSE](../LICENSE) at the repo root.
