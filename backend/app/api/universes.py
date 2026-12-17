"""Available index/watchlist universes from live Norgate (no local membership cache)."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.research.service import get_research_service

router = APIRouter(prefix="/universes", tags=["universes"])

KNOWN_UNIVERSES = [
    "S&P TSX 60",
    "S&P TSX Composite",
    "Dow Jones Industrial Average",
    "S&P 500",
    "Nasdaq 100",
    "Russell 1000",
    "Russell 2000",
]


class UniverseOption(BaseModel):
    index: str
    available: bool = True


class UniverseListResponse(BaseModel):
    universes: list[UniverseOption]


@router.get("", response_model=UniverseListResponse)
def list_universes() -> UniverseListResponse:
    try:
        names = get_research_service().list_indices()
    except Exception:
        names = []
    if not names:
        names = list(KNOWN_UNIVERSES)
    return UniverseListResponse(universes=[UniverseOption(index=n) for n in sorted(set(names))])
