"""Surfaces the sync manifest (backend/data/cache/manifest.json, written by
scripts/sync_norgate_cache.py) so the frontend can show cache freshness/coverage instead of
that being invisible until a backtest fails on a cache miss.
"""

from __future__ import annotations

import json

from fastapi import APIRouter
from pydantic import BaseModel

from app.data.cache_feed import CACHE_DIR

router = APIRouter(prefix="/data-coverage", tags=["data-coverage"])

MANIFEST_PATH = CACHE_DIR / "manifest.json"


class PriceCoverage(BaseModel):
    symbol_count: int
    earliest_first_date: str | None
    latest_last_date: str | None
    symbols_with_errors: list[str]


class MembershipCoverage(BaseModel):
    index: str
    symbol_count: int
    first_date: str | None
    last_date: str | None
    synced_at: str | None


class ClassificationCoverage(BaseModel):
    synced: bool
    symbol_count: int = 0
    synced_at: str | None = None


class DataCoverageResponse(BaseModel):
    prices: PriceCoverage
    membership: list[MembershipCoverage]
    classifications: ClassificationCoverage = ClassificationCoverage(synced=False)


@router.get("", response_model=DataCoverageResponse)
def get_data_coverage() -> DataCoverageResponse:
    if not MANIFEST_PATH.exists():
        return DataCoverageResponse(
            prices=PriceCoverage(symbol_count=0, earliest_first_date=None, latest_last_date=None, symbols_with_errors=[]),
            membership=[],
        )

    manifest = json.loads(MANIFEST_PATH.read_text())
    price_entries = manifest.get("prices", {})
    ok_entries = {s: e for s, e in price_entries.items() if "last_date" in e}
    errored = [s for s, e in price_entries.items() if "last_error" in e and "last_date" not in e]

    prices = PriceCoverage(
        symbol_count=len(ok_entries),
        earliest_first_date=min((e["first_date"] for e in ok_entries.values()), default=None),
        latest_last_date=max((e["last_date"] for e in ok_entries.values()), default=None),
        symbols_with_errors=errored,
    )

    membership = [
        MembershipCoverage(
            index=index,
            symbol_count=e.get("symbol_count", 0),
            first_date=e.get("first_date"),
            last_date=e.get("last_date"),
            synced_at=e.get("synced_at"),
        )
        for index, e in manifest.get("membership", {}).items()
    ]

    classification_entry = manifest.get("classifications", {})
    classifications = ClassificationCoverage(
        synced="synced_at" in classification_entry,
        symbol_count=classification_entry.get("symbol_count", 0),
        synced_at=classification_entry.get("synced_at"),
    )

    return DataCoverageResponse(prices=prices, membership=membership, classifications=classifications)
