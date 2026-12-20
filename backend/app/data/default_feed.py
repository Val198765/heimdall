"""Shared live Norgate DataFeed used by live-paper helpers: in memory only, no local cache."""

from app.data.norgate_live_feed import default_feed

__all__ = ["default_feed"]
