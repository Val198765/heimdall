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

Real Norgate data requires the [Norgate Data Updater](https://norgatedata.com/) running
locally — Windows only. Everything else (the API server, the engine, accounting, tests) runs
anywhere Python 3.12 runs, including the Linux Docker containers (they reach the host NDU at
`host.docker.internal:38889`). Market data is fetched per run into memory; there is no
persistent local market-data database or cache.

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
  data/       # Live per-run Norgate source (norgate_live_source.py) + legacy DataFeed adapters
  accounting/ # Ledger double-entry engine, simulator (shorts, 102% collateral, parked cash,
              #   futures rolls), execution, run_store (persisted runs), reporting/exporters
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
  test_norgate_pull.py          # manual smoke test: pull real EOD bars
  test_norgate_constituents.py  # manual smoke test: pull real index membership
tests/        # pytest suite — all synthetic data, no live Norgate connection required
```

## Running tests

```bash
.venv/Scripts/python -m pytest -q
.venv/Scripts/python -m ruff check .
```

The test suite never touches live Norgate or the network — every test constructs synthetic
data/fake feeds, so it runs identically on any machine, including CI without a Norgate license.

To manually verify against **real** Norgate data (requires NDU running):

```bash
.venv/Scripts/python scripts/test_norgate_pull.py
.venv/Scripts/python scripts/test_norgate_constituents.py
```

## Market data & persistence

There is no Norgate cache or auto-sync loop in the active application. The accounting engine
(`app/data/norgate_live_source.py`) fetches bars, metadata, membership, FX, rates and futures
contracts per run in parallel into memory and discards them afterwards. Persisted state under
`backend/data/` is application-owned only: settings, strategies/portfolios/notebooks JSON,
blotter/pending actions, and SQLite databases for the ledger (`accounting.sqlite`) and run
artifacts (`accounting_runs.sqlite`: trades, daily holdings/cash, events, ledger postings,
metrics). Raw vendor history is never stored.

Legacy research modules/scripts from the old Parquet cache path may remain in the tree, but no
active route depends on them.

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
