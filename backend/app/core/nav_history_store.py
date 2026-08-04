"""Local NAV history log for the live paper account -- append-only, one row per calendar day.
Mirrors `portfolio_store.py`/`settings_store.py`'s flat-JSON-file pattern.

There is no way to backfill this: IBKR's basic API doesn't expose a historical account-value
time series for a live/paper account (that's a Flex Query / Portfolio Analyst feature, not
available here). So this only ever accumulates forward from whenever a snapshot first gets
recorded -- ex-post performance is only as long as this file's history, never longer. `live/
ex_post_performance.py` is explicit about that limitation in what it returns.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, date, datetime
from pathlib import Path

from pydantic import BaseModel

from app.core.atomic_store import write_text_atomic

NAV_HISTORY_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "nav_history.json"

# Serializes read-modify-write cycles so two concurrent polls can't lose a snapshot.
_lock = threading.Lock()


class NavSnapshot(BaseModel):
    date: str  # UTC calendar day (YYYY-MM-DD) this snapshot belongs to -- many per day now
    net_liquidation: float
    total_cash_value: float
    # UTC ISO timestamp of when the snapshot was taken. Multiple snapshots per day are allowed
    # (intraday history is preserved instead of the old one-row-per-day upsert); consumers pick
    # the day's authoritative value (see `live/ex_post_performance.py`).
    timestamp: str = ""
    # Caller-set flag for "this is the day's authoritative NAV" -- used when the caller knows a
    # snapshot is definitive (e.g. a future end-of-day sync); default False for ordinary polls.
    final: bool = False


def load_nav_history() -> list[NavSnapshot]:
    if not NAV_HISTORY_PATH.exists():
        return []
    raw = json.loads(NAV_HISTORY_PATH.read_text())
    return [NavSnapshot.model_validate(item) for item in raw]


def record_snapshot(
    net_liquidation: float, total_cash_value: float, as_of: date | None = None, final: bool = False
) -> None:
    """Appends a snapshot for `as_of` (UTC today by default) -- **append-only**, every poll is
    kept so intraday history survives (the pre-audit version upserted by day, so a same-day
    rebalance's NAV move was invisible and a failed later poll left a stale value standing as
    "the day"). Consumers pick the day's authoritative value (last snapshot, or the day's
    `final` one when marked); `final=True` marks this snapshot as definitive for its day.

    Calling this on every successful `/live/account` poll (as the API layer does) now
    accumulates intraday rows instead of overwriting -- expected, that's the point: ex-post
    dedupes by day and this file is small (one small row per poll).
    """
    # UTC, not server-local `date.today()`: the blotter timestamps are UTC, so a NAV snapshot
    # keyed on local time lands on a different calendar day than the blotter entry for the same
    # poll on any server west of UTC (and double-counts a day across a DST boundary).
    now = datetime.now(UTC)
    as_of = as_of or now.date()
    iso = as_of.isoformat()
    with _lock:
        history = load_nav_history()
        history.append(
            NavSnapshot(
                date=iso,
                net_liquidation=net_liquidation,
                total_cash_value=total_cash_value,
                timestamp=now.isoformat(),
                final=final,
            )
        )
        write_text_atomic(NAV_HISTORY_PATH, json.dumps([h.model_dump() for h in history], indent=2))
