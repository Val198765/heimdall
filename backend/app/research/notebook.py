"""Jupyter-style Python notebook cell execution for the research lab.

Cells run in-process with a restricted builtin set (same trust model as the strategy console:
single trusted local operator, no file/process/network globals exposed) and get:
  - `pd`, `np` (pandas/numpy)
  - `data` (live Norgate helpers: bars, instrument, search, indices, index_members)
  - `plot(value, title=, kind=)` -> renders a line chart in the notebook UI
The last expression in a cell is evaluated and returned as a rich result (DataFrame/Series are
tables, plot specs are charts, other JSON-serialisable values render as JSON/text).

This is not a hard security sandbox (Python in-process `exec` cannot kill a runaway loop or
contain malicious object-graph escapes); full subprocess isolation is tracked separately.
"""

from __future__ import annotations

import ast
import contextlib
import io
import math
import threading
from collections import OrderedDict
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

from app.research.ml_framework import SAFE_ML_API, STRATEGY_ML_API
from app.research.service import ResearchService, get_research_service

_EXEC_LOCK = threading.Lock()
_MAX_TABLE_ROWS = 200
_MAX_OUTPUT_CHARS = 30_000

# Reuse the strategy runner's safe builtin set plus a few harmless extras useful in notebooks.
_SAFE_NAMES = [
    "bool", "dict", "float", "int", "list", "set", "str", "tuple", "frozenset", "bytes",
    "abs", "all", "any", "enumerate", "filter", "iter", "len", "map", "max", "min", "next",
    "range", "reversed", "round", "sorted", "sum", "zip", "format", "pow", "divmod", "slice",
    "repr", "chr", "ord", "bin", "hex", "oct", "callable", "hash",
    "getattr", "hasattr", "isinstance", "issubclass", "type",
    "print", "Exception", "ValueError", "TypeError", "KeyError", "IndexError", "AttributeError",
    "ZeroDivisionError", "RuntimeError", "StopIteration", "ArithmeticError", "NameError",
    "ImportError", "NotImplementedError",
]


def _resolve_builtins() -> dict:
    source = __builtins__ if isinstance(__builtins__, dict) else vars(__builtins__)
    return {name: source[name] for name in _SAFE_NAMES if name in source}


_SAFE_BUILTINS = _resolve_builtins()


def _to_json_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        if not math.isfinite(float(value)):
            return None
        return float(value)
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, np.ndarray):
        return [_to_json_value(v) for v in value.tolist()]
    if isinstance(value, dict):
        return {str(k): _to_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_to_json_value(v) for v in value]
    if isinstance(value, (str, int)):
        return value
    return str(value)


class DataAPI:
    """Notebook-facing data accessor over the live in-memory Norgate research service."""

    def __init__(self, service: ResearchService | None = None, max_date: date | None = None):
        self._service = service or get_research_service()
        self._max_date = max_date

    def set_max_date(self, max_date: date | None) -> None:
        self._max_date = max_date

    def _parse_limit(self, value: Any, label: str) -> date | None:
        if value is None:
            return None
        parsed = value if isinstance(value, date) else pd.Timestamp(value).date()
        if self._max_date is not None and parsed > self._max_date:
            raise PermissionError(
                f"{label} {parsed.isoformat()} is beyond the current project data limit "
                f"{self._max_date.isoformat()}: OOS data is locked until the project's one-time OOS test is recorded."
            )
        return parsed

    def search(self, query: str, limit: int = 20) -> dict[str, Any]:
        """Search Norgate symbols and indices by ticker/name."""
        return self._service.search(query, limit=limit)

    def instrument(self, symbol: str) -> dict[str, Any]:
        """Metadata for a symbol (name, asset class, currency, exchange, futures specs)."""
        inst = self._service.source.fetch_instrument(symbol)
        return inst.__dict__.copy()

    def indices(self) -> list[str]:
        """List available index watchlists."""
        return self._service.list_indices()

    def index_details(
        self, index_name: str, as_of: str | date | None = None,
        start: str | date | None = None, end: str | date | None = None,
    ) -> dict[str, Any]:
        """Current/as-of constituents and optional additions/removals for an index."""
        def parse(v, label="date"):
            if v is None:
                return None
            return self._parse_limit(v, label)

        return self._service.index_details(
            index_name,
            as_of=parse(as_of, "as_of"),
            start=parse(start, "start"),
            end=parse(end, "end"),
            as_of_limit=self._max_date,
        )

    def index_members(self, index_name: str, as_of: str | date | None = None) -> pd.DataFrame:
        """Constituents of an index as a DataFrame [symbol, name] (point-in-time if as_of given;
        when a project data cap is active, defaults to the cap date instead of today)."""
        as_of_date = self._parse_limit(as_of, "as_of") if as_of is not None else None
        details = self._service.index_details(
            index_name, as_of=as_of_date, include_changes=False, as_of_limit=self._max_date
        )
        return pd.DataFrame(details["members"], columns=["symbol", "name"])

    def bars(
        self,
        symbol: str,
        start: str | date | None = None,
        end: str | date | None = None,
        adjusted: bool = False,
    ) -> pd.DataFrame:
        """Daily bars for a symbol as a date-indexed DataFrame.

        Columns include raw open/high/low/close plus adj_close, volume, dividend and
        split_factor.  With `adjusted=True`, open/high/low/close are replaced by the
        CAPITAL-adjusted series (split-continuous) while raw close stays as `close_raw`.
        """
        if end is not None:
            end_d = self._parse_limit(end, "end")
        else:
            end_d = date.today()
            if self._max_date is not None and end_d > self._max_date:
                end_d = self._max_date
        start_d = pd.Timestamp(start).date() if start is not None else end_d - timedelta(days=760)
        if self._max_date is not None and start_d > self._max_date:
            raise PermissionError(
                f"start {start_d.isoformat()} is beyond the current project data limit "
                f"{self._max_date.isoformat()}: OOS data is locked until the project's one-time OOS test is recorded."
            )
        df = self._service.source.fetch_bars(symbol, start_d, end_d)
        if df is None or df.empty:
            raise KeyError(f"No Norgate data for {symbol!r} in {start_d}..{end_d}")
        out = df.copy().sort_index()
        out.index = pd.to_datetime(out.index).normalize()
        if adjusted:
            out["close_raw"] = out["close"]
            for col in ("open", "high", "low", "close"):
                adj = f"adj_{col}"
                if adj in out.columns:
                    out[col] = out[adj]
        return out


def plot(value: Any, title: str = "", kind: str = "line") -> dict[str, Any]:
    """Turn a pandas Series/DataFrame (datetime index) or dict into a notebook chart spec."""
    if isinstance(value, dict) and value.get("__chart__"):
        return value
    series_list: list[dict[str, Any]] = []

    def add_series(name: str, s: pd.Series) -> None:
        cleaned = pd.to_numeric(s, errors="coerce")
        points = []
        for idx, val in cleaned.items():
            if pd.isna(val):
                continue
            if isinstance(idx, (pd.Timestamp, datetime, date)):
                x = pd.Timestamp(idx).date().isoformat()
            else:
                x = str(idx)
            points.append({"date": x, "value": float(val)})
        series_list.append({"name": name, "points": points})

    if isinstance(value, pd.Series):
        add_series(str(value.name or "value"), value)
    elif isinstance(value, pd.DataFrame):
        for col in value.columns:
            if pd.api.types.is_numeric_dtype(value[col]):
                add_series(str(col), value[col])
    elif isinstance(value, dict):
        add_series(title or "value", pd.Series(value))
    else:
        raise TypeError("plot() expects a pandas Series, DataFrame with numeric columns, or dict")
    return {"__chart__": True, "title": title, "kind": kind, "series": series_list}


def _serialize_table(df: pd.DataFrame) -> tuple[dict[str, Any], bool]:
    truncated = len(df) > _MAX_TABLE_ROWS
    view = df.head(_MAX_TABLE_ROWS).copy()
    columns = [str(c) for c in view.columns]
    rows = [[_to_json_value(v) for v in row] for row in view.itertuples(index=False, name=None)]
    return {"columns": columns, "rows": rows, "row_count": int(len(df))}, truncated


def _serialize_result(value: Any) -> dict[str, Any]:
    if isinstance(value, dict) and value.get("__chart__"):
        return {"result_type": "chart", "chart": value, "result": None}
    if isinstance(value, pd.DataFrame):
        df = value.copy()
        if isinstance(df.index, pd.DatetimeIndex) or df.index.name:
            df = df.reset_index()
        table, truncated = _serialize_table(df)
        return {"result_type": "table", "table": table, "truncated": truncated, "result": None}
    if isinstance(value, pd.Series):
        s = value.copy()
        name = str(s.name) if s.name is not None else "value"
        idx_name = s.index.name or ("date" if isinstance(s.index, pd.DatetimeIndex) else "index")
        frame = s.rename(name).reset_index()
        frame.columns = [idx_name, name]
        table, truncated = _serialize_table(frame)
        return {"result_type": "table", "table": table, "truncated": truncated, "result": None}
    if value is None:
        return {"result_type": "none", "result": None}
    if isinstance(value, (str, int, float, bool, list, tuple, dict, np.generic, np.ndarray)):
        cleaned = _to_json_value(value)
        if isinstance(cleaned, (dict, list)):
            return {"result_type": "json", "result": cleaned}
        return {
            "result_type": "text" if isinstance(cleaned, str) else "value",
            "result": cleaned,
        }
    return {"result_type": "text", "result": repr(value)}


class NotebookExecutor:
    def __init__(self, service: ResearchService | None = None):
        self._service = service or get_research_service()
        self._sessions: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._sessions_lock = threading.Lock()

    def _new_env(self) -> dict[str, Any]:
        return {
            "__builtins__": dict(_SAFE_BUILTINS),
            "__name__": "__research_notebook__",
            "pd": pd,
            "np": np,
            "ml": SAFE_ML_API,
            "data": DataAPI(self._service),
            "plot": plot,
        }

    def _get_env(self, session_id: str | None) -> dict[str, Any]:
        if not session_id:
            return self._new_env()
        with self._sessions_lock:
            env = self._sessions.get(session_id)
            if env is None:
                env = self._new_env()
                self._sessions[session_id] = env
                if len(self._sessions) > 64:
                    self._sessions.popitem(last=False)
            else:
                self._sessions.move_to_end(session_id)
            return env

    def reset_session(self, session_id: str) -> None:
        with self._sessions_lock:
            self._sessions.pop(session_id, None)

    def execute(
        self,
        code: str,
        session_id: str | None = None,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        code = code or ""
        if not code.strip():
            return {"ok": True, "stdout": "", "error": None, "result_type": "none", "result": None}
        buf = io.StringIO()
        env = self._get_env(session_id)
        max_date: date | None = None
        env["ml"] = SAFE_ML_API
        if project_id:
            from app.core.project_store import data_access_limit, get_project

            limit_iso, limit_error = data_access_limit(project_id)
            if limit_error:
                return {
                    "ok": False,
                    "stdout": "",
                    "error": f"PermissionError: {limit_error}",
                    "result_type": "none",
                    "result": None,
                }
            if limit_iso:
                max_date = date.fromisoformat(limit_iso)
            project = get_project(project_id)
            if project is not None and project.status != "building":
                # Frozen/deployed projects are immutable: notebooks may still read/analyse data
                # within the OOS data cap, but they cannot save/overwrite ML model artifacts.
                env["ml"] = STRATEGY_ML_API
        data_api = env.get("data")
        if isinstance(data_api, DataAPI):
            data_api.set_max_date(max_date)
        try:
            with _EXEC_LOCK:
                env.pop("result", None)
                with contextlib.redirect_stdout(buf):
                    tree = ast.parse(code, mode="exec")
                    last_expr = None
                    if tree.body and isinstance(tree.body[-1], ast.Expr):
                        last_expr = tree.body[-1].value
                        prefix = ast.Module(body=tree.body[:-1], type_ignores=[])
                        if prefix.body:
                            exec(compile(prefix, "<notebook>", "exec"), env)  # noqa: S102
                        value = eval(  # noqa: S307
                            compile(ast.Expression(body=last_expr), "<notebook>", "eval"), env
                        )
                    else:
                        exec(compile(tree, "<notebook>", "exec"), env)  # noqa: S102
                        value = env.get("result")
            payload: dict[str, Any] = {
                "ok": True,
                "stdout": buf.getvalue()[:_MAX_OUTPUT_CHARS],
                "error": None,
            }
            payload.update(_serialize_result(value))
            return payload
        except Exception as exc:  # noqa: BLE001 - notebook errors are displayed to the user
            return {
                "ok": False,
                "stdout": buf.getvalue()[:_MAX_OUTPUT_CHARS],
                "error": f"{type(exc).__name__}: {exc}",
                "result_type": "none",
                "result": None,
            }
