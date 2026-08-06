"""Small file-read memoization for per-request hot paths.

Several data-access functions (`load_daily_risk_free_rate`, `read_sector_map`,
`get_constituents_frame`) re-read and re-parse the same small file on every request
(a rates parquet, a sectors JSON, a membership parquet). This module caches their parsed
result keyed on the file's (mtime_ns, size), so a long-running server process only pays the
read+parse cost once per file version; the moment a sync script rewrites the file, the
key changes and the next call re-reads it.

The returned objects are shared across callers -- treat them as read-only. Every current
consumer does (sector maps are `.get`-ed, membership frames are `.loc`/`.items`-ed, the
rates series is reindexed/forward-filled), so no defensive copies are made.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, TypeVar

T = TypeVar("T")

# (path, mtime_ns, size) -> parsed value. "Missing file" is cached under a (path, None, None)
# key so a not-yet-synced lookup is cheap too; if the file appears later, its real stat key
# simply won't match and the loader re-runs.
_cache: dict[tuple[str, int | None, int | None], Any] = {}
_MAX_ENTRIES = 64


def _stat_key(path: Path) -> tuple[str, int | None, int | None] | None:
    try:
        st = os.stat(path)
    except OSError:
        return str(path), None, None
    return str(path), st.st_mtime_ns, st.st_size


def memoized_file(path: Path, loader: Callable[[], T]) -> T:
    """Return `loader()`'s result, cached until `path`'s mtime/size changes (or it appears/
    disappears). `loader` must be a pure read of `path` -- no side effects."""
    key = _stat_key(path)
    if key in _cache:
        return _cache[key]
    value = loader()
    if len(_cache) >= _MAX_ENTRIES:
        _cache.clear()
    _cache[key] = value
    return value


def clear_cache() -> None:
    """For tests: drop all memoized entries."""
    _cache.clear()
