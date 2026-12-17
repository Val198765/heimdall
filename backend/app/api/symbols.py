"""Live symbol typeahead over the Norgate catalog (in-memory search, no local cache)."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.research.service import get_research_service

router = APIRouter(prefix="/symbols", tags=["symbols"])


class SymbolListResponse(BaseModel):
    symbols: list[str]


@router.get("", response_model=SymbolListResponse)
def list_symbols(q: str | None = None, limit: int = 20) -> SymbolListResponse:
    query = (q or "").strip()
    if not query:
        return SymbolListResponse(symbols=[])
    if any(ch in query for ch in ("/", chr(92), "..")):
        return SymbolListResponse(symbols=[])
    try:
        results = get_research_service().search(query, limit=max(1, min(limit, 50)))
    except Exception:
        return SymbolListResponse(symbols=[])
    return SymbolListResponse(symbols=[r["symbol"] for r in results["securities"]][:limit])
