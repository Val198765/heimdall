"""Pulls the historical US risk-free rate series from Norgate (`%3MTCM`, the 3-Month Treasury
Constant Maturity rate) and caches it as one daily series for Sharpe/Sortino/CAPM-style metrics
and financing-cost pricing that should use the rate actually prevailing on each historical date
rather than one flat number for the whole backtest period (see `app/analytics/ex_post.py` and
`app/engine/backtest.py::apply_cost_model`).

Uses `%3MTCM` rather than `%IRX` (the CBOE 13-Week T-Bill Index): `%IRX` is quoted on a
discount-rate basis, which structurally understates the true annualized yield, while `%3MTCM` is
the bond-equivalent constant-maturity yield -- the same convention as the Treasury's official
"Daily Treasury Par Yield Curve" and what Sharpe/Sortino calculations conventionally mean by
"the risk-free rate." Same source Norgate already provides for prices, so no separate API key or
external dependency is needed (this replaced an earlier FRED-based version of this script).

Norgate's own history for `%3MTCM` is whatever the local Norgate Data Updater license provides
(a fresh/trial NDU install may only have a couple of years) -- unlike the old FRED splice this
does not manufacture a synthetic pre-series back to 1950. `effective_risk_free_rate` already
falls back to the flat `EngineSettings.risk_free_rate` for any date outside the synced series'
coverage, so a backtest that runs earlier than Norgate's `%3MTCM` history still works, just
without the day-by-day historical accuracy for those older dates.

Run with: .venv/Scripts/python scripts/sync_risk_free_rates.py
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd

# Apply HEIMDALL_NORGATE_API_URL so this script also reaches a host-side NDU when run inside
# a container (same override app/data/norgate_feed.py applies for the main app; no-op on the
# host where the default matches the package's own localhost base).
from app.data.norgate_feed import _apply_norgate_api_url_override

_apply_norgate_api_url_override()

RATES_DIR = Path(__file__).resolve().parent.parent / "data" / "cache" / "rates"
OUTPUT_PATH = RATES_DIR / "risk_free_rate_daily.parquet"

SERIES_SYMBOL = "%3MTCM"


def fetch_3mtcm_series(end: date) -> pd.Series:
    """Raw published daily values (annualized %, e.g. 5.25 means 5.25%/year) from Norgate,
    indexed by date. Requires the Norgate Data Updater running locally."""
    import norgatedata

    prices = norgatedata.price_timeseries(
        SERIES_SYMBOL,
        start_date="1900-01-01",
        end_date=end.isoformat(),
        format="pandas-dataframe",
    )
    return prices["Close"].rename("rate_pct")


def build_daily_risk_free_rate(end: date) -> pd.DataFrame:
    """Forward-fills Norgate's `%3MTCM` publication dates onto every calendar day between its
    first and last observation, so a weekend/holiday during a backtest still has a rate."""
    series = fetch_3mtcm_series(end)
    all_days = pd.date_range(series.index.min(), end, freq="D")
    daily = series.reindex(all_days, method="ffill")
    return pd.DataFrame({"rate_pct": daily, "source": SERIES_SYMBOL})


def main() -> None:
    RATES_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Fetching {SERIES_SYMBOL} from Norgate...")
    frame = build_daily_risk_free_rate(date.today())
    frame.to_parquet(OUTPUT_PATH)
    print(f"Wrote {len(frame)} daily rows to {OUTPUT_PATH}")
    print(frame.dropna(subset=["rate_pct"]).tail(5))


if __name__ == "__main__":
    main()
