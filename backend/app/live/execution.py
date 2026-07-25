"""Live execution adapter, matching the same interface the backtest engine uses internally
so a Strategy never knows whether it's running historically or live.

Stub pending broker/API selection.
"""

from __future__ import annotations

from typing import Protocol


class ExecutionAdapter(Protocol):
    def submit_target_weights(self, weights: dict[str, float]) -> None:
        """Rebalances the live account to the given target weights, at the close/MOC auction."""
        ...
