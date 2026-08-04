"""Atomic file writes for the flat-JSON persistence stores (core/*_store.py).

The stores follow a load -> mutate -> write_text pattern. Without care, a concurrent reader
can observe a half-written JSON file and two racing writers can interleave truncated content
into a compliance-relevant log (blotter, NAV history) or a settings/library file. Writing to
a temp file in the same directory and `os.replace()`-ing it over the target is atomic on both
POSIX and Windows, so a reader always sees either the old complete file or the new complete
one, never a torn write. The stores pair this with a per-store `threading.Lock` around the
whole read-modify-write so two writers can't lose each other's update.
"""

from __future__ import annotations

import os
from pathlib import Path


def write_text_atomic(path: Path, text: str) -> None:
    """Write `text` to `path` atomically (temp file + os.replace)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
