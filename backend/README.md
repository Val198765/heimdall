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

## Project layout

```
app/
  data/       # DataFeed protocol + adapters (see docs/ARCHITECTURE.md for the acquisition/
              #   consumption split): NorgateFeed, CachedFeed, CompositeFeed, JMTLBlendedFeed
  engine/     # Strategy protocol, BacktestEngine (timing + cost/NAV walk), strategy code
              #   runner, sleeves.py (multi-sleeve blending)
  analytics/  # ex_post (realized metrics), ex_ante (stub), optimizer (mean-variance),
              #   costs (CostModel: commission/slippage/MER/financing/collateral)
  live/       # Live execution adapter interface (stub — nothing implements it yet)
  api/        # One router module per resource, all mounted under /api in main.py;
              #   schemas.py holds response shapes shared across backtest/portfolio/risk
  core/       # App config, engine settings persistence, strategy library persistence
scripts/
  sync_norgate_cache.py         # ETL: Norgate -> Parquet cache (run on Windows, once per close)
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

Writes to `data/cache/prices/{symbol}.parquet` and `data/cache/membership/{index}.parquet`
(both gitignored — this is machine-local runtime state, not source). Every API route reads
through `data/default_feed.py`'s `CompositeFeed`, which tries this cache first and falls back
to live Norgate on a miss — so syncing is an optional speed/portability optimization, not a
prerequisite for the backend to work.

## Adding a dependency

Dependencies in `pyproject.toml` are pinned to exact versions (`==`), not ranges — this is a
deliberate project convention, not a default. When adding one, pin it the same way:

```bash
.venv/Scripts/pip index versions <package>   # see what's available
# add "<package>==<version>" to pyproject.toml, matching the style already there
.venv/Scripts/pip install -e ".[dev]"
```
