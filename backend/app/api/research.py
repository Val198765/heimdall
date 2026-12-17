"""Research Lab API: live symbol/index search, data explorer snapshots, notebook execution and
saved notebooks."""

from __future__ import annotations

import threading
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.core import notebook_store
from app.core.safe_errors import safe_error_message
from app.research.notebook import NotebookExecutor
from app.research.service import get_research_service

router = APIRouter(prefix="/research", tags=["research"])


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"invalid date {value!r}") from exc


@router.get("/search")
def research_search(q: str = "", limit: int = 30) -> dict[str, Any]:
    try:
        return get_research_service().search(q, limit=limit)
    except Exception as exc:  # noqa: BLE001 - NDU offline / vendor errors surface cleanly
        raise HTTPException(status_code=503, detail=safe_error_message(exc, "research_search")) from exc


@router.get("/indices")
def research_indices() -> dict[str, Any]:
    try:
        return {"indices": get_research_service().list_indices()}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=safe_error_message(exc, "research_indices")) from exc


@router.get("/indices/{index_name}")
def research_index(
    index_name: str,
    as_of: str | None = None,
    start: str | None = None,
    end: str | None = None,
    include_changes: bool = True,
) -> dict[str, Any]:
    try:
        return get_research_service().index_details(
            index_name,
            as_of=_parse_date(as_of),
            start=_parse_date(start),
            end=_parse_date(end),
            include_changes=include_changes,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=safe_error_message(exc, "research_index")) from exc


@router.get("/symbols/{symbol}")
def research_symbol(
    symbol: str,
    start: str | None = None,
    end: str | None = None,
    limit: int = Query(320, ge=10, le=2000),
) -> dict[str, Any]:
    try:
        return get_research_service().symbol_snapshot(
            symbol, start=_parse_date(start), end=_parse_date(end), bars_limit=limit
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=safe_error_message(exc, "research_symbol")) from exc


class ExecuteCellRequest(BaseModel):
    code: str = ""
    session_id: str | None = None


# One executor per process so notebook variables persist between cells of the same session.
_executor_lock = threading.Lock()
_executor: NotebookExecutor | None = None


def _get_executor() -> NotebookExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = NotebookExecutor(get_research_service())
        return _executor


@router.post("/execute")
def research_execute(request: ExecuteCellRequest) -> dict[str, Any]:
    """Execute one notebook cell with restricted builtins and live Norgate data helpers.

    Passing the same `session_id` across cells keeps Python variables alive between calls
    (a Jupyter-like kernel); omitting it runs in a fresh ephemeral environment.
    """
    return _get_executor().execute(request.code, session_id=request.session_id)


@router.post("/notebooks/{notebook_id}/kernel/reset")
def reset_notebook_kernel(notebook_id: str) -> dict[str, bool]:
    _get_executor().reset_session(notebook_id)
    return {"ok": True}


class NotebookPayload(BaseModel):
    id: str | None = None
    title: str = "Untitled Notebook"
    cells: list[dict[str, Any]] = []


@router.get("/notebooks")
def list_notebooks() -> list[dict[str, Any]]:
    return notebook_store.list_notebooks()


@router.post("/notebooks")
def save_notebook(payload: NotebookPayload) -> dict[str, Any]:
    return notebook_store.save_notebook(payload.model_dump())


@router.get("/notebooks/{notebook_id}")
def get_notebook(notebook_id: str) -> dict[str, Any]:
    nb = notebook_store.get_notebook(notebook_id)
    if nb is None:
        raise HTTPException(status_code=404, detail=f"unknown notebook {notebook_id!r}")
    return nb


@router.delete("/notebooks/{notebook_id}")
def delete_notebook(notebook_id: str) -> dict[str, bool]:
    if not notebook_store.delete_notebook(notebook_id):
        raise HTTPException(status_code=404, detail=f"unknown notebook {notebook_id!r}")
    return {"ok": True}
