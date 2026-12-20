"""Write tools for the MCP server -- save/update/delete strategies and update settings --
thin adapters over the existing stores (`core/strategy_store.py`, `core/settings_store.py`),
never new compute paths or engine internals (docs/AUDIT_PLAN.md §6.1).

Gated behind `HEIMDALL_MCP_ENABLE_WRITE_TOOLS` (default off): `server.py::build_mcp()` only
registers these when the flag is set. Every accepted mutation is recorded to the append-only
audit log (`core/mcp_audit.py`) -- "who changed what and when" is the point of the flag, per
the audit's §6.3.

Same conventions as `tools_read.py`: every function returns a JSON-serializable dict, errors
come back as `{"error": ...}` rather than raising, and `update_settings` exposes only a
curated subset of `EngineSettings` (see below).

Note: this module deliberately does **not** use `from __future__ import annotations` --
FastMCP introspects the tool signatures at registration and needs real (eager) annotations.
"""

from typing import Any

from app.core import mcp_audit, project_store, settings_store, strategy_store
from app.core.project_store import ProjectUpdate, SavedProject
from app.core.strategy_store import SavedStrategy


def _dump(model) -> dict:
    """pydantic -> plain dict for the MCP JSON layer."""
    return model.model_dump(mode="json")


def _audit(tool: str, args: dict) -> None:
    mcp_audit.record_audit(tool, args)


# ---------------------------------------------------------------------------
# Strategy library writes
# ---------------------------------------------------------------------------


def save_strategy(
    name: str,
    code: str,
    symbols: list[str] | None = None,
    universe_index: str | None = None,
    layer_type: str = "alpha",
) -> dict:
    """Save a new strategy to the library: `name` + `code` plus **exactly one** of
    `symbols` (fixed symbol list) or `universe_index` (dynamic index universe), and a fund
    role `layer_type` (`alpha` default, or `beta` for the single market/passive core fund).
    Returns the saved strategy with its new `id`; `{"error": ...}` on invalid input."""
    try:
        saved = strategy_store.create_strategy(
            SavedStrategy(
                name=name,
                code=code,
                symbols=symbols,
                universe_index=universe_index,
                layer_type=layer_type,
            )
        )
    except ValueError as exc:
        return {"error": str(exc)}
    _audit(
        "save_strategy",
        {
            "name": name, "symbols": symbols, "universe_index": universe_index,
            "layer_type": layer_type,
        },
    )
    return _dump(saved)


def update_strategy(
    strategy_id: str,
    name: str,
    code: str,
    symbols: list[str] | None = None,
    universe_index: str | None = None,
    layer_type: str = "alpha",
) -> dict:
    """Replace an existing saved strategy (same payload rules as `save_strategy`; the REST
    API's PUT semantics -- a full replace, not a merge). `{"error": ...}` if the id is
    unknown, belongs to a frozen project, or the universe-source rule is violated."""
    if project_store.artifact_is_locked("strategy_ids", strategy_id):
        return {"error": "Strategy belongs to a frozen project and cannot be modified."}
    try:
        updated = strategy_store.update_strategy(
            strategy_id,
            SavedStrategy(
                name=name,
                code=code,
                symbols=symbols,
                universe_index=universe_index,
                layer_type=layer_type,
            ),
        )
    except ValueError as exc:
        return {"error": str(exc)}
    if updated is None:
        return {"error": f"Strategy {strategy_id!r} not found."}
    _audit(
        "update_strategy",
        {
            "strategy_id": strategy_id, "name": name, "symbols": symbols,
            "universe_index": universe_index, "layer_type": layer_type,
        },
    )
    return _dump(updated)


def delete_strategy(strategy_id: str) -> dict:
    """Delete a saved strategy by id. `{"ok": true}` on success; `{"error": ...}` if the id
    is unknown or belongs to a frozen project."""
    if project_store.artifact_is_locked("strategy_ids", strategy_id):
        return {"error": "Strategy belongs to a frozen project and cannot be deleted."}
    if not strategy_store.delete_strategy(strategy_id):
        return {"error": f"Strategy {strategy_id!r} not found."}
    _audit("delete_strategy", {"strategy_id": strategy_id})
    return {"ok": True}


# ---------------------------------------------------------------------------
# Project workspace writes (lifecycle: building -> frozen -> deployed)
# ---------------------------------------------------------------------------


def create_project(
    name: str,
    description: str = "",
    start: str | None = None,
    end: str | None = None,
    splits: dict | None = None,
    universe_index: str | None = None,
    benchmark_symbol: str = "SPY",
    notes: str = "",
) -> dict:
    """Create a project workspace with immutable Train/Validation/OOS date splits (explicit
    `splits` object, or auto-split 60/20/20 from `start`/`end`). Returns the project including
    its id; dates cannot be changed afterward."""
    try:
        saved = project_store.create_project(
            SavedProject(
                name=name,
                description=description,
                start=start,
                end=end,
                splits=splits,
                universe_index=universe_index,
                benchmark_symbol=benchmark_symbol,
                notes=notes,
            )
        )
    except Exception as exc:  # noqa: BLE001 - return clean tool errors
        return {"error": str(exc)}
    _audit("create_project", {"name": name, "splits": _dump(saved).get("splits")})
    return _dump(saved)


def update_project(
    project_id: str,
    name: str | None = None,
    description: str | None = None,
    universe_index: str | None = None,
    benchmark_symbol: str | None = None,
    notes: str | None = None,
    notebook_ids: list[str] | None = None,
    strategy_ids: list[str] | None = None,
    portfolio_ids: list[str] | None = None,
) -> dict:
    """Partially update a building project's brief/links. Dates are immutable; frozen/deployed
    projects reject all updates. `{"error": ...}` on invalid or locked state."""
    fields: dict = {}
    for key, value in {
        "name": name,
        "description": description,
        "universe_index": universe_index,
        "benchmark_symbol": benchmark_symbol,
        "notes": notes,
        "notebook_ids": notebook_ids,
        "strategy_ids": strategy_ids,
        "portfolio_ids": portfolio_ids,
    }.items():
        if value is not None:
            fields[key] = value
    try:
        updated = project_store.update_project(project_id, ProjectUpdate(**fields))
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}
    if updated is None:
        return {"error": f"Project {project_id!r} not found."}
    _audit("update_project", {"project_id": project_id, **fields})
    return _dump(updated)


def freeze_project(project_id: str) -> dict:
    """Freeze a fully layered project (requires linked alpha fund(s), exactly one beta fund,
    and a layered portfolio with alpha+beta sleeves). Frozen projects are immutable; freezing
    unlocks the one-time OOS test on the layered portfolio."""
    try:
        updated, error = project_store.freeze_project(project_id)
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}
    if error:
        return {"error": error}
    _audit("freeze_project", {"project_id": project_id})
    return _dump(updated)


def deploy_project(project_id: str) -> dict:
    """Mark a frozen, OOS-evaluated project deployed to IBKR paper (deploy-only stage)."""
    try:
        updated, error = project_store.deploy_project(project_id)
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}
    if error:
        return {"error": error}
    _audit("deploy_project", {"project_id": project_id})
    return _dump(updated)


def delete_project(project_id: str) -> dict:
    """Permanently delete a project workspace while it is still `building` (does not delete
    linked notebooks/strategies/portfolios). Frozen/deployed projects are locked forever and
    cannot be deleted. `{"ok": true}` on success; `{"error": ...}` otherwise."""
    try:
        deleted = project_store.delete_project(project_id)
    except Exception as exc:  # noqa: BLE001 - surface locked/error cleanly
        return {"error": str(exc)}
    if not deleted:
        return {"error": f"Project {project_id!r} not found."}
    _audit("delete_project", {"project_id": project_id})
    return {"ok": True}


# ---------------------------------------------------------------------------
# Settings writes (curated subset only)
# ---------------------------------------------------------------------------

# The operational cost/financing/risk knobs an agent may tune. Reg-T margin internals and the
# tax-default fields are deliberately **not** exposed -- they are compliance-sensitive, and
# the audit's §6.1 note ("update_settings mutates global defaults; deserves care") argues for
# keeping the smallest surface that is actually useful. Extend this list deliberately.
CURATED_SETTINGS_FIELDS = frozenset(
    {
        "rebalance_frequency",
        "max_gross_leverage",
        "risk_free_rate",
        "aum",
        "commission_bps",
        "slippage_bps",
        "mer_annual",
        "financing_spread",
        "collateral_haircut",
        "short_borrow_bps",
        "margin_mode",
        "allow_revolver",
    }
)


def update_settings(
    rebalance_frequency: str | None = None,
    max_gross_leverage: float | None = None,
    risk_free_rate: float | None = None,
    aum: float | None = None,
    commission_bps: float | None = None,
    slippage_bps: float | None = None,
    mer_annual: float | None = None,
    financing_spread: float | None = None,
    collateral_haircut: float | None = None,
    short_borrow_bps: float | None = None,
    margin_mode: str | None = None,
    allow_revolver: bool | None = None,
    agent_base_url: str | None = None,
    agent_model: str | None = None,
) -> dict:
    """Update global engine settings defaults **partially** -- only the fields you pass are
    changed, everything else keeps its current value. Exposes the curated operational subset
    (cost/financing/leverage/risk knobs + the Assistant's provider base URL/model); Reg-T
    margin internals, tax defaults, and the Agent API key stay UI-only. Returns the full
    updated settings."""
    updates = {k: v for k, v in locals().items() if v is not None}
    current = settings_store.load_settings()
    updated = current.model_copy(update=updates)
    settings_store.save_settings(updated)
    _audit("update_settings", updates)
    return _dump(updated)


# ---------------------------------------------------------------------------
# Tool registry (exposed to server.py for registration)
# ---------------------------------------------------------------------------

WRITE_TOOLS: dict[str, Any] = {
    "save_strategy": save_strategy,
    "update_strategy": update_strategy,
    "delete_strategy": delete_strategy,
    "create_project": create_project,
    "update_project": update_project,
    "freeze_project": freeze_project,
    "deploy_project": deploy_project,
    "delete_project": delete_project,
    "update_settings": update_settings,
}
