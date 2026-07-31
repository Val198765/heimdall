"""Append-only trade blotter: one entry per live rebalance actually submitted to the broker --
a durable record independent of whatever IBKR's own account history shows, so "what did the
book look like on date X, and why" has somewhere to look after the fact instead of only being
reconstructible by re-running code that may have since changed. Mirrors
`nav_history_store.py`'s flat-JSON-file pattern. Read-only from the UI by design (no edit/delete
-- an audit trail should not be mutable).

Scope, deliberately: only live *submissions* are recorded here, not preview calls (which never
place an order and have no consequence to audit) and not backtest runs (logging every historical
backtest would bloat this file with data of no compliance value -- see docs/FUTURE_IDEAS.md
#15). Extending this to backtests, if ever wanted, should be an explicit opt-in flag on the
engine, not the default.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

BLOTTER_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "blotter.json"


class BlotterTrade(BaseModel):
    symbol: str
    side: str  # "BUY" | "SELL"
    quantity: float
    price: float
    market_value: float


class BlotterEntry(BaseModel):
    id: str = ""
    timestamp: str  # ISO 8601, UTC
    portfolio_id: str
    portfolio_name: str
    target_weights: dict[str, float]
    trades: list[BlotterTrade]
    net_liquidation: float  # NAV at the moment of decision -- "nav_at_decision"


def load_blotter() -> list[BlotterEntry]:
    if not BLOTTER_PATH.exists():
        return []
    raw = json.loads(BLOTTER_PATH.read_text())
    return [BlotterEntry.model_validate(item) for item in raw]


def record_entry(
    portfolio_id: str,
    portfolio_name: str,
    target_weights: dict[str, float],
    trades: list[BlotterTrade],
    net_liquidation: float,
) -> BlotterEntry:
    """Appends one entry -- never updates or removes an existing one, unlike
    `nav_history_store.record_snapshot`'s upsert-by-day (a blotter is a log, not a snapshot)."""
    entry = BlotterEntry(
        id=uuid.uuid4().hex,
        timestamp=datetime.now(UTC).isoformat(),
        portfolio_id=portfolio_id,
        portfolio_name=portfolio_name,
        target_weights=target_weights,
        trades=trades,
        net_liquidation=net_liquidation,
    )
    entries = load_blotter()
    entries.append(entry)
    BLOTTER_PATH.parent.mkdir(parents=True, exist_ok=True)
    BLOTTER_PATH.write_text(json.dumps([e.model_dump() for e in entries], indent=2))
    return entry
