"""Lists available backtest universes for the frontend's universe picker — replaces a
free-text `universe_index` input (typo-prone: the string must match a Norgate watchlist name
exactly) with a real dropdown.

Source of truth is the local Parquet membership cache (`backend/data/cache/membership/`,
one file per synced index) rather than a live Norgate call — cheap, works without NDU running,
and only ever lists universes a backtest can actually run against today. A short list of
well-known indices not yet synced is appended (marked `cached: false`) so a fresh environment's
dropdown isn't empty; picking one still requires `scripts/sync_norgate_cache.py --watchlist ...
--index ...` first, or a live NDU fallback.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.data.cache_feed import MEMBERSHIP_DIR

router = APIRouter(prefix="/universes", tags=["universes"])

# Common Norgate index watchlists, suggested even before they've been synced locally.
KNOWN_UNIVERSES = [
    "Dow Jones Industrial Average",
    "S&P 500",
    "Nasdaq 100",
    "Russell 1000",
    "Russell 2000",
]


class UniverseOption(BaseModel):
    index: str
    cached: bool


class UniverseListResponse(BaseModel):
    universes: list[UniverseOption]


@router.get("", response_model=UniverseListResponse)
def list_universes() -> UniverseListResponse:
    cached_names = (
        {p.stem for p in MEMBERSHIP_DIR.glob("*.parquet")} if MEMBERSHIP_DIR.exists() else set()
    )
    options = [UniverseOption(index=name, cached=True) for name in sorted(cached_names)]
    options += [
        UniverseOption(index=name, cached=False)
        for name in KNOWN_UNIVERSES
        if name not in cached_names
    ]
    return UniverseListResponse(universes=options)
