# API Reference

Base URL: `http://localhost:8000/api` (override on the frontend via `NEXT_PUBLIC_API_URL`).
All endpoints are FastAPI routes — interactive docs are also available at
`http://localhost:8000/docs` (Swagger UI) whenever the backend is running.

Every `on_rebalance` strategy function below has the same shape:

```python
def on_rebalance(snapshot):
    # snapshot.as_of: date
    # snapshot.bars: dict[str, pandas.DataFrame]  (OHLCV up to and including as_of, per symbol)
    return {"AAPL": 0.5, "MSFT": 0.5}  # target weights
```

---

## `GET /health`

Health check.

**Response**
```json
{"status": "ok"}
```

---

## `GET /settings` / `PUT /settings`

Engine-wide configuration, persisted to `backend/data/settings.json`.

**Schema (`EngineSettings`)**
```json
{
  "data_source": "norgate",
  "benchmark_symbol": "SPY",
  "universe_watchlist": "S&P 500 Current & Past",
  "rebalance_frequency": "daily",
  "execution_timing": "next_close",
  "max_gross_leverage": 1.0,
  "risk_free_rate": 0.0,
  "mode": "backtest"
}
```

`GET` returns the current settings (defaults above if never saved). `PUT` accepts the same
shape and persists it.

---

## `POST /strategies/run`

Runs a strategy once per trading day in `[start, end]` and returns the weights it produced
each day — no P&L, just "what would this strategy have decided." Used by the Strategy
Console for fast iteration.

**Request**
```json
{
  "code": "def on_rebalance(snapshot):\n    s = list(snapshot.bars.keys())\n    w = 1.0/len(s)\n    return {x: w for x in s}",
  "symbols": ["AAPL", "MSFT"],
  "start": "2024-08-01",
  "end": "2024-08-15"
}
```

**Response**
```json
{
  "ok": true,
  "results": [
    {"date": "2024-08-01", "weights": {"AAPL": 0.5, "MSFT": 0.5}},
    ...
  ],
  "error": null
}
```

On a bad strategy (syntax error, missing `on_rebalance`, or a raised exception), `ok` is
`false` and `error` holds a human-readable message; `results` is empty.

---

## `POST /backtest/run`

Runs a single strategy through the full backtest engine (the N → N+1 → N+2 timing model) and
returns a cumulative-return series plus ex post metrics vs. a benchmark. Powers the Overview
dashboard's performance chart.

**Request**
```json
{
  "code": "def on_rebalance(snapshot): ...",
  "symbols": ["AAPL", "MSFT"],
  "benchmark_symbol": "SPY",
  "start": "2024-08-01",
  "end": "2024-09-15"
}
```

**Response**
```json
{
  "ok": true,
  "series": [
    {"date": "2024-08-05", "portfolio_cum_return": -0.0404, "benchmark_cum_return": -0.0291},
    ...
  ],
  "metrics": {
    "information_ratio": -1.73,
    "tracking_error": 0.094,
    "active_return_annualized": -0.163,
    "hit_rate": 0.414,
    "max_drawdown": -0.0398,
    "sharpe": 1.66,
    "benchmark_sharpe": 2.70
  },
  "error": null
}
```

Any metric that would be `NaN` (e.g. tracking error of zero making information ratio
undefined) is returned as `null`.

---

## `POST /portfolio/backtest`

Runs **multiple** strategy "sleeves" independently, blends their returns by a per-sleeve
weight, and returns the blended result vs. benchmark plus each sleeve's own cumulative
return (for overlay charting). Weights don't need to sum to 1 — `gross_leverage` reports
the sum of absolute weights.

**Request**
```json
{
  "sleeves": [
    {"name": "TechEW", "code": "def on_rebalance(snapshot): ...", "symbols": ["AAPL", "MSFT"], "weight": 0.6},
    {"name": "SingleAAPL", "code": "def on_rebalance(snapshot): return {\"AAPL\": 1.0}", "symbols": ["AAPL"], "weight": 0.4}
  ],
  "benchmark_symbol": "SPY",
  "start": "2024-08-01",
  "end": "2024-09-15"
}
```

**Response**
```json
{
  "ok": true,
  "gross_leverage": 1.0,
  "series": [
    {"date": "2024-08-05", "blended_cum_return": -0.0435, "benchmark_cum_return": -0.0291},
    ...
  ],
  "sleeve_series": {
    "TechEW": [{"date": "2024-08-05", "cum_return": -0.040}, ...],
    "SingleAAPL": [{"date": "2024-08-05", "cum_return": -0.048}, ...]
  },
  "metrics": { "...": "same shape as /backtest/run's metrics" },
  "error": null
}
```

---

## `POST /risk/optimize`

Bounds-constrained mean-variance optimization across sleeves: given each sleeve's historical
return series (computed the same way as `/portfolio/backtest`), solves for the weights that
maximize `mu·w - risk_aversion * w'Σw` subject to per-sleeve `[min_weight, max_weight]` bounds
and a gross leverage cap. Also returns an efficient frontier (the same problem re-solved
across a range of `risk_aversion` values) for charting.

**Request**
```json
{
  "sleeves": [
    {"name": "TechEW", "code": "def on_rebalance(snapshot): ...", "symbols": ["AAPL", "MSFT"], "min_weight": 0.0, "max_weight": 1.0},
    {"name": "SingleAAPL", "code": "def on_rebalance(snapshot): return {\"AAPL\": 1.0}", "symbols": ["AAPL"], "min_weight": 0.0, "max_weight": 1.0}
  ],
  "benchmark_symbol": "SPY",
  "start": "2024-08-01",
  "end": "2024-09-15",
  "max_gross_leverage": 1.0,
  "risk_aversion": 3.0
}
```

Lower `risk_aversion` chases expected return more aggressively; higher values pull toward the
minimum-variance corner. The frontend's risk-profile presets map to: Conservative → 20,
Moderate → 5, Aggressive → 1.

**Response**
```json
{
  "ok": true,
  "weights": {"TechEW": 1.0, "SingleAAPL": 0.0},
  "expected_return_annualized": 0.3147,
  "volatility_annualized": 0.1897,
  "series": [
    {"date": "2024-08-05", "blended_cum_return": -0.0404, "benchmark_cum_return": -0.0291},
    ...
  ],
  "metrics": { "...": "same shape as /backtest/run's metrics" },
  "frontier": [
    {"risk_aversion": 0.1, "expected_return_annualized": 0.252, "volatility_annualized": 0.317},
    ...
  ],
  "error": null
}
```

---

## Error shape

Every endpoint above returns `ok: false` with a populated `error` string on failure — bad
strategy code, a symbol with no data in range, an empty sleeve list, etc. — rather than an
HTTP error status, so the frontend can render the message inline without special-casing HTTP
status codes. (Malformed request bodies that fail Pydantic validation still return a
standard FastAPI 422.)
