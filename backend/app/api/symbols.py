"""Symbol typeahead: lets the frontend validate/autocomplete free-text symbol fields (Portfolio
Builder / Risk & Optimization / Strategy Console sleeve symbol inputs) against symbols actually
in the local cache, instead of a plain text field where a typo silently produces an
empty/degenerate backtest result with no error until the run fails or returns nothing.

Same manifest (`backend/data/cache/manifest.json`, written by
`scripts/sync_norgate_cache.py`) `data_coverage.py` already reads for coverage reporting.
"""

from __future__ import annotations

import json

from fastapi import APIRouter
from pydantic import BaseModel

from app.data.cache_feed import CACHE_DIR

router = APIRouter(prefix="/symbols", tags=["symbols"])

MANIFEST_PATH = CACHE_DIR / "manifest.json"


class SymbolListResponse(BaseModel):
    symbols: list[str]


def _cached_symbols() -> list[str]:
    if not MANIFEST_PATH.exists():
        return []
    manifest = json.loads(MANIFEST_PATH.read_text())
    price_entries = manifest.get("prices", {})
    return sorted(s for s, e in price_entries.items() if "last_date" in e)


@router.get("", response_model=SymbolListResponse)
def list_symbols(q: str | None = None, limit: int = 20) -> SymbolListResponse:
    """`q` is a case-insensitive prefix filter (matches how a user types a ticker), so the
    frontend can debounce-query per-keystroke without ever shipping the full ~16k-symbol cache
    to the browser. Empty/missing `q` returns the first `limit` symbols alphabetically."""
    symbols = _cached_symbols()
    if q:
        q_upper = q.strip().upper()
        symbols = [s for s in symbols if s.upper().startswith(q_upper)]
    return SymbolListResponse(symbols=symbols[: max(0, limit)])
