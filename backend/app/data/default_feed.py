"""The feed every API route should use: cache-first, falling back to live Norgate."""

from __future__ import annotations

from app.data.feed import CompositeFeed
from app.data.norgate_feed import NorgateFeed
from app.data.timeseries_db import DuckDBFeed

default_feed = CompositeFeed(primary=DuckDBFeed(), fallback=NorgateFeed())
