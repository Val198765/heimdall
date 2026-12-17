"""The feed every legacy API route uses: live Norgate, in memory only (no local market-data DB)."""

from app.data.norgate_live_feed import default_feed

__all__ = ["default_feed"]
