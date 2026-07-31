"""Bounded pool of IB Gateway API clientIds, reused across connections instead of minting a
fresh random id every time (the old behavior in `ibkr_client.py`). IB Gateway's own "connected
clients" list only ever grows within a session -- it doesn't retroactively forget an id just
because that connection later disconnected cleanly -- so picking a new `random.randint(1000,
9999)` per request (the UI polls `/account` on a timer, and preview/rebalance each open their
own connection too) makes that list grow unbounded over a session even though at most a
handful of connections are ever open at once.

This pool hands out ids from a small fixed range and blocks briefly for one to free up under
real concurrency, so a session settles on reusing the same `pool_size` ids instead of churning
through hundreds of distinct ones.
"""

from __future__ import annotations

import threading

from app.core.config import settings

_lock = threading.Lock()
_condition = threading.Condition(_lock)
_in_use: set[int] = set()

# How long to wait for an id to free up before giving up and raising -- generous enough to
# cover a slow broker round trip blocking a release, but short enough to fail fast instead of
# hanging a request forever if the pool is genuinely undersized for real usage.
_ACQUIRE_TIMEOUT_SECONDS = 15.0


def _pool_ids() -> range:
    return range(
        settings.ibkr_client_id_base,
        settings.ibkr_client_id_base + settings.ibkr_client_id_pool_size,
    )


def acquire() -> int:
    """Checks out the lowest-numbered free id in the pool, waiting for one to be released if
    every id is currently in use. Raises `TimeoutError` rather than hanging forever if the pool
    stays exhausted -- a sign the pool is undersized for actual concurrent usage, worth surfacing
    rather than silently falling back to an unmanaged random id."""
    with _condition:
        acquired = _condition.wait_for(
            lambda: any(cid not in _in_use for cid in _pool_ids()),
            timeout=_ACQUIRE_TIMEOUT_SECONDS,
        )
        if not acquired:
            raise TimeoutError(
                f"All {settings.ibkr_client_id_pool_size} IBKR client ids are in use; "
                "increase HEIMDALL_IBKR_CLIENT_ID_POOL_SIZE if this happens under normal usage."
            )
        client_id = next(cid for cid in _pool_ids() if cid not in _in_use)
        _in_use.add(client_id)
        return client_id


def release(client_id: int) -> None:
    with _condition:
        _in_use.discard(client_id)
        _condition.notify_all()
