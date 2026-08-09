"""Loads the historical daily US risk-free-rate series built by
`scripts/sync_risk_free_rates.py` (Norgate `%3MTCM`, the 3-Month Treasury Constant Maturity
rate -- see that script's docstring and docs/ROADMAP.md).

Returns `None` when the sync hasn't been run yet, so every caller has an explicit, cheap
fallback to the flat `EngineSettings.risk_free_rate` scalar rather than erroring — this is an
enhancement, not a new required setup step.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from app.core.file_cache import memoized_file

RATE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "cache" / "rates" / "risk_free_rate_daily.parquet"


def _load_rate_impl() -> pd.Series | None:
    """Read + parse the rates parquet -- memoized by `load_daily_risk_free_rate` so a
    long-running server doesn't re-read it on every request (only re-reads when the file's
    mtime/size changes, i.e. after a fresh sync)."""
    if not RATE_PATH.exists():
        return None
    frame = pd.read_parquet(RATE_PATH)
    return frame["rate_pct"] / 100.0


def load_daily_risk_free_rate() -> pd.Series | None:
    """Annual decimal rate (0.03 = 3%), one value per calendar day, or `None` if
    `scripts/sync_risk_free_rates.py` hasn't been run yet."""
    return memoized_file(RATE_PATH, _load_rate_impl)


def effective_risk_free_rate(settings_flat_rate: float) -> float | pd.Series:
    """The historical daily series when it's been synced, else `settings_flat_rate`
    (`EngineSettings.risk_free_rate`) unchanged — the fallback every API route should use so
    this feature is additive (works better once synced, never breaks before that)."""
    daily = load_daily_risk_free_rate()
    return daily if daily is not None else settings_flat_rate


def sync_status() -> dict:
    """Sync state for display in Settings -- whether the historical Norgate `%3MTCM` series is
    active for Sharpe/Sortino and financing-cost calculations, and its date coverage/latest
    value."""
    daily = load_daily_risk_free_rate()
    if daily is None:
        return {"synced": False, "start_date": None, "end_date": None, "latest_rate_pct": None}
    return {
        "synced": True,
        "start_date": str(daily.index.min().date()),
        "end_date": str(daily.index.max().date()),
        "latest_rate_pct": round(float(daily.iloc[-1]) * 100.0, 2),
    }
