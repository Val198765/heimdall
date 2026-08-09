"""Append-only audit log for the MCP write tools (docs/AUDIT_PLAN.md §6.1/§6.3).

Every accepted write-tool call (save/update/delete strategy, update settings) records one
JSON line -- `{timestamp, tool, args, operator}` -- so "what did an agent change, and when"
has a durable, immutable place to look. Each line is written with a single `write()` on an
append-mode (O_APPEND) file, so a short line lands atomically even across processes -- two
concurrent MCP sessions (separate processes, the documented multi-agent case) can never
interleave or silently drop an entry. Entries are never updated or removed once written.

`operator` is a fixed label for now (the stdio MCP server is spawned by the single trusted
operator; there is no per-session identity to record -- see docs/ARCHITECTURE.md's trust
model). Long string args (e.g. a pasted strategy body) are truncated so a single write can't
bloat the file without bound.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MCP_AUDIT_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "mcp_audit.jsonl"

# Serializes appends so two threads in the same process can't interleave a line.
_lock = threading.Lock()

# Cap on any single string arg recorded; longer values keep a truncated prefix plus a marker.
_MAX_ARG_LEN = 2000


def _truncate(value: Any) -> Any:
    """Recursively cap long strings in args so a pasted strategy body can't bloat the log."""
    if isinstance(value, str):
        if len(value) > _MAX_ARG_LEN:
            return value[:_MAX_ARG_LEN] + f"...<truncated {len(value) - _MAX_ARG_LEN} chars>"
        return value
    if isinstance(value, list):
        return [_truncate(v) for v in value]
    if isinstance(value, dict):
        return {k: _truncate(v) for k, v in value.items()}
    return value


def record_audit(tool: str, args: dict, operator: str = "mcp") -> None:
    """Append one entry. Never updates or removes earlier entries -- an audit trail should
    not be mutable (same design decision as `blotter_store`)."""
    entry = {
        "timestamp": datetime.now(UTC).isoformat(),
        "tool": tool,
        "args": _truncate(args),
        "operator": operator,
    }
    line = json.dumps(entry, sort_keys=True) + "\n"
    with _lock:
        MCP_AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(MCP_AUDIT_PATH, "a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
