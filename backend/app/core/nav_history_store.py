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
from datetime import date
from pathlib import Path

from pydantic import BaseModel

NAV_HISTORY_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "nav_history.json"


class NavSnapshot(BaseModel):
    date: str  # ISO date (YYYY-MM-DD) -- one entry per calendar day
    net_liquidation: float
    total_cash_value: float


def load_nav_history() -> list[NavSnapshot]:
    if not NAV_HISTORY_PATH.exists():
        return []
    raw = json.loads(NAV_HISTORY_PATH.read_text())
    return [NavSnapshot.model_validate(item) for item in raw]


def record_snapshot(
    net_liquidation: float, total_cash_value: float, as_of: date | None = None
) -> None:
    """Upserts the snapshot for `as_of` (today by default) -- the latest call for a given day
    wins, so calling this on every successful `/live/account` poll (as the API layer does)
    just keeps today's row current instead of piling up duplicates across a session."""
    as_of = as_of or date.today()
    iso = as_of.isoformat()
    history = [h for h in load_nav_history() if h.date != iso]
    history.append(
        NavSnapshot(date=iso, net_liquidation=net_liquidation, total_cash_value=total_cash_value)
    )
    history.sort(key=lambda h: h.date)
    NAV_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    NAV_HISTORY_PATH.write_text(json.dumps([h.model_dump() for h in history], indent=2))
