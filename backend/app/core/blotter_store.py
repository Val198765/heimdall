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
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from app.core.atomic_store import write_text_atomic

BLOTTER_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "blotter.json"

# Serializes read-modify-write cycles so two concurrent submissions can't lose an entry
# (a compliance log must not silently drop a recorded submission).
_lock = threading.Lock()


class BlotterTrade(BaseModel):
    symbol: str
    side: str  # "BUY" | "SELL"
    quantity: float
    price: float
    market_value: float
    # Order-level audit trail straight from the broker (IBKR): the actual order id, its last
    # status, the filled quantity, and the average fill price. Populated on live submissions;
    # None when the broker returned nothing usable (e.g. the order was rejected before
    # assignment) -- the sizing fields above always carry the *intended* trade.
    order_id: int | None = None
    order_status: str | None = None
    filled: float | None = None
    avg_fill_price: float | None = None
    # Cost decomposition at submission time (see `live/rebalance.py`'s TradeInstruction) -- the
    # estimate used to size/gate the order, not a post-fact reconciliation against the actual
    # fill (IBKR's own commission report isn't pulled back into the blotter).
    estimated_commission: float = 0.0
    estimated_slippage: float = 0.0
    estimated_cost: float = 0.0
    commission_source: str = ""
    asset_class: str = "equity"
    multiplier: float = 1.0


class BlotterEntry(BaseModel):
    id: str = ""
    timestamp: str  # ISO 8601, UTC
    portfolio_id: str
    portfolio_name: str
    target_weights: dict[str, float]
    trades: list[BlotterTrade]
    net_liquidation: float  # NAV at the moment of decision -- "nav_at_decision"
    # Monotonic sequence across the whole blotter (1, 2, 3, ...), assigned under the write lock
    # at append time -- entries have a stable total order even if two submissions race.
    seq: int | None = None
    # Idempotency key: the caller sends the same key when retrying the same submission, and the
    # store skips recording a duplicate entry (a retried HTTP request must not double-log).
    submission_key: str | None = None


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
    submission_key: str | None = None,
) -> BlotterEntry | None:
    """Appends one entry -- never updates or removes an existing one, unlike
    `nav_history_store.record_snapshot`'s upsert-by-day (a blotter is a log, not a snapshot).

    `submission_key`, when provided, dedupes: if an entry with the same key already exists this
    returns `None` and writes nothing -- a retried submission (same key) must not double-log.
    Returns the recorded entry, or `None` when deduped.
    """
    with _lock:
        entries = load_blotter()
        if submission_key and any(e.submission_key == submission_key for e in entries):
            return None  # already recorded -- idempotent retry
        entry = BlotterEntry(
            id=uuid.uuid4().hex,
            timestamp=datetime.now(UTC).isoformat(),
            portfolio_id=portfolio_id,
            portfolio_name=portfolio_name,
            target_weights=target_weights,
            trades=trades,
            net_liquidation=net_liquidation,
            seq=len(entries) + 1,
            submission_key=submission_key,
        )
        entries.append(entry)
        write_text_atomic(BLOTTER_PATH, json.dumps([e.model_dump() for e in entries], indent=2))
    return entry
