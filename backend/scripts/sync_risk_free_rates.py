"""Pulls historical US risk-free rate series from FRED (Federal Reserve Economic Data, St.
Louis Fed) and builds one daily risk-free-rate series back to 1950, for Sharpe/Sortino/CAPM-style
metrics that should use the rate actually prevailing on each historical date rather than one
flat number for the whole backtest period (see `app/analytics/ex_post.py`).

Two ways to fetch, tried in this order:
1. The official `api.stlouisfed.org/fred/series/observations` JSON API, if
   `HEIMDALL_FRED_API_KEY` is set (in `backend/.env` -- see `.env.example`; get a free key at
   https://fred.stlouisfed.org/docs/api/api_key.html). This is the stable, versioned, supported
   way to pull series data.
2. `fredgraph.csv?id=<SERIES_ID>`, FRED's public CSV export endpoint (no key needed -- the same
   one "download data" on the FRED website uses), if no key is configured. It does reject
   requests with no User-Agent (403), which is set below.

Three series, spliced by era (a single series doesn't cover the whole span at daily
granularity):

- `TB3MS` (3-Month Treasury Bill: Secondary Market Rate, monthly, since 1934-01-01) -- the
  backbone for 1950 through mid-1954, before the modern fed funds market existed. Forward-filled
  to daily.
- `DFF` (Effective Federal Funds Rate, daily, since 1954-07-01) -- the primary series for the
  modern era, at actual daily granularity.
- `SOFR` (Secured Overnight Financing Rate, daily, since 2018-04-03) -- the current
  market-convention overnight rate now that LIBOR has been fully phased out (2023); stored
  alongside DFF for the post-2018 period as an alternative, not a replacement (DFF stays primary
  throughout for a single consistent methodology across the whole 1950-present span).

Run with: .venv/Scripts/python scripts/sync_risk_free_rates.py
"""

from __future__ import annotations

import io
import json
import urllib.request
from datetime import date
from pathlib import Path

import pandas as pd

from app.core.config import settings

RATES_DIR = Path(__file__).resolve().parent.parent / "data" / "cache" / "rates"
OUTPUT_PATH = RATES_DIR / "risk_free_rate_daily.parquet"

FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
FRED_API_URL = (
    "https://api.stlouisfed.org/fred/series/observations"
    "?series_id={series_id}&api_key={api_key}&file_type=json"
)
# FRED blocks CSV-endpoint requests with no User-Agent (403) -- this is what a normal browser
# sends, nothing exotic, just enough to not look like a bare scraper.
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) heimdall-sync/1.0"


def _fetch_fred_series_via_api(series_id: str, api_key: str) -> pd.Series:
    url = FRED_API_URL.format(series_id=series_id, api_key=api_key)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read())
    observations = payload["observations"]
    frame = pd.DataFrame(observations)[["date", "value"]]
    frame["date"] = pd.to_datetime(frame["date"])
    frame["value"] = pd.to_numeric(frame["value"], errors="coerce")  # FRED uses "." for missing
    return frame.set_index("date")["value"].dropna()


def _fetch_fred_series_via_csv(series_id: str) -> pd.Series:
    url = FRED_CSV_URL.format(series_id=series_id)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read()
    frame = pd.read_csv(io.BytesIO(raw))
    frame.columns = ["date", "value"]
    frame["date"] = pd.to_datetime(frame["date"])
    frame["value"] = pd.to_numeric(frame["value"], errors="coerce")  # FRED uses "." for missing
    return frame.set_index("date")["value"].dropna()


def fetch_fred_series(series_id: str) -> pd.Series:
    """Returns a daily-indexed Series of the raw published values (monthly series will have
    gaps between publication dates -- forward-fill is the caller's job, not this function's,
    since "how to fill" is a modeling choice that differs by series). Uses the official FRED
    API when `HEIMDALL_FRED_API_KEY` is configured, else the key-less public CSV endpoint."""
    if settings.fred_api_key:
        return _fetch_fred_series_via_api(series_id, settings.fred_api_key)
    return _fetch_fred_series_via_csv(series_id)


def build_daily_risk_free_rate(end: date) -> pd.DataFrame:
    """Splices TB3MS (pre-1954-07) with DFF (1954-07 onward) into one daily series (annualized
    %, e.g. 5.25 means 5.25%/year), plus SOFR stored alongside for the post-2018 period."""
    tb3ms = fetch_fred_series("TB3MS")  # monthly, 1934+
    dff = fetch_fred_series("DFF")  # daily, 1954-07-01+
    sofr = fetch_fred_series("SOFR")  # daily, 2018-04-03+

    all_days = pd.date_range("1950-01-01", end, freq="D")

    tb3ms_daily = tb3ms.reindex(all_days, method="ffill")
    dff_daily = dff.reindex(all_days, method="ffill")

    splice_date = pd.Timestamp("1954-07-01")
    rate = pd.Series(index=all_days, dtype=float)
    rate.loc[:splice_date] = tb3ms_daily.loc[:splice_date]
    rate.loc[splice_date:] = dff_daily.loc[splice_date:]
    source = pd.Series("TB3MS", index=all_days, dtype=object)
    source.loc[splice_date:] = "DFF"

    sofr_daily = sofr.reindex(all_days, method="ffill")

    return pd.DataFrame({"rate_pct": rate, "source": source, "sofr_pct": sofr_daily})


def main() -> None:
    RATES_DIR.mkdir(parents=True, exist_ok=True)
    print("Fetching TB3MS, DFF, SOFR from FRED...")
    frame = build_daily_risk_free_rate(date.today())
    frame.to_parquet(OUTPUT_PATH)
    print(f"Wrote {len(frame)} daily rows to {OUTPUT_PATH}")
    print(frame.dropna(subset=["rate_pct"]).tail(5))


if __name__ == "__main__":
    main()
