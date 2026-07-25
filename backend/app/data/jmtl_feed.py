"""Adapter for the JMTL index-series engine.

JMTL brings index-construction logic (leverage handling, roll mechanics, rebalance rules)
built for its own original data feed. This adapter re-points that logic at Norgate-sourced
bars (via NorgateFeed) instead, so we keep JMTL's engine "brains" without its original feed.

This is a stub: wire in the actual JMTL engine calls once the blend points are confirmed.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

from app.data.norgate_feed import NorgateFeed


class JMTLBlendedFeed:
    def __init__(self, underlying: NorgateFeed | None = None) -> None:
        self.underlying = underlying or NorgateFeed()

    def get_eod_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        # TODO: apply JMTL leverage/roll adjustments on top of raw Norgate bars.
        return self.underlying.get_eod_bars(symbol, start, end)

    def get_index_constituents(self, index_symbol: str, as_of: date) -> list[str]:
        return self.underlying.get_index_constituents(index_symbol, as_of)
