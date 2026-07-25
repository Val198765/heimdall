"""The feed every API route should use: cache-first, falling back to live Norgate."""

from __future__ import annotations

from app.data.cache_feed import CachedFeed
from app.data.feed import CompositeFeed
from app.data.norgate_feed import NorgateFeed

default_feed = CompositeFeed(primary=CachedFeed(), fallback=NorgateFeed())
