"""Persistent notebook documents (our own research notes/code -- not market data).

Stored as JSON in backend/data/notebooks.json.  Notebook cells hold code/markdown source and
saved outputs from the last run so a research session can be resumed later.
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.atomic_store import write_text_atomic

NOTEBOOKS_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "notebooks.json"
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_all(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or NOTEBOOKS_PATH
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text())
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _write_all(notebooks: list[dict[str, Any]], path: Path | None = None) -> None:
    p = path or NOTEBOOKS_PATH
    write_text_atomic(p, json.dumps(notebooks, indent=2, default=str))


def list_notebooks(path: Path | None = None) -> list[dict[str, Any]]:
    return [
        {
            "id": nb["id"],
            "title": nb.get("title", "Untitled"),
            "updated_at": nb.get("updated_at"),
            "created_at": nb.get("created_at"),
            "cell_count": len(nb.get("cells", [])),
        }
        for nb in _read_all(path)
    ]


def get_notebook(notebook_id: str, path: Path | None = None) -> dict[str, Any] | None:
    for nb in _read_all(path):
        if nb.get("id") == notebook_id:
            return nb
    return None


def save_notebook(payload: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    """Create (no id) or update (existing id) a notebook; returns the stored notebook."""
    with _lock:
        notebooks = _read_all(path)
        now = _now()
        nb_id = payload.get("id")
        cells = payload.get("cells", []) or []
        title = str(payload.get("title") or "Untitled Notebook")
        if nb_id:
            for i, existing in enumerate(notebooks):
                if existing.get("id") == nb_id:
                    updated = {
                        **existing,
                        "title": title,
                        "cells": cells,
                        "updated_at": now,
                    }
                    notebooks[i] = updated
                    _write_all(notebooks, path)
                    return updated
        new_nb = {
            "id": nb_id or uuid.uuid4().hex[:12],
            "title": title,
            "cells": cells,
            "created_at": now,
            "updated_at": now,
        }
        notebooks.append(new_nb)
        _write_all(notebooks, path)
        return new_nb


def delete_notebook(notebook_id: str, path: Path | None = None) -> bool:
    with _lock:
        notebooks = _read_all(path)
        remaining = [nb for nb in notebooks if nb.get("id") != notebook_id]
        if len(remaining) == len(notebooks):
            return False
        _write_all(remaining, path)
        return True
