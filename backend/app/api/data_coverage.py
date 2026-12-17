"""Live-source status compatibility endpoint.

The local market-data cache has been removed.  Market data is fetched per run in memory from
Norgate; there is no local price/membership coverage store to report.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(prefix="/data-coverage", tags=["data-coverage"])


class PriceCoverage(BaseModel):
    symbol_count: int = 0
    earliest_first_date: str | None = None
    latest_last_date: str | None = None
    symbols_with_errors: list[str] = []


class MembershipCoverage(BaseModel):
    index: str
    symbol_count: int = 0
    first_date: str | None = None
    last_date: str | None = None
    synced_at: str | None = None


class ClassificationCoverage(BaseModel):
    synced: bool = False
    symbol_count: int = 0
    synced_at: str | None = None


class DataCoverageResponse(BaseModel):
    source: str = "norgate_live"
    prices: PriceCoverage = PriceCoverage()
    membership: list[MembershipCoverage] = []
    classifications: ClassificationCoverage = ClassificationCoverage()


@router.get("", response_model=DataCoverageResponse)
def get_data_coverage() -> DataCoverageResponse:
    return DataCoverageResponse()
