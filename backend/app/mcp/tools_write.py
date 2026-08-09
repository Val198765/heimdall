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

from app.core import mcp_audit, settings_store, strategy_store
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
) -> dict:
    """Save a new strategy to the library: `name` + `code` plus **exactly one** of
    `symbols` (fixed symbol list) or `universe_index` (dynamic index universe). Returns the
    saved strategy with its new `id`; `{"error": ...}` on invalid input."""
    try:
        saved = strategy_store.create_strategy(
            SavedStrategy(name=name, code=code, symbols=symbols, universe_index=universe_index)
        )
    except ValueError as exc:
        return {"error": str(exc)}
    _audit("save_strategy", {"name": name, "symbols": symbols, "universe_index": universe_index})
    return _dump(saved)


def update_strategy(
    strategy_id: str,
    name: str,
    code: str,
    symbols: list[str] | None = None,
    universe_index: str | None = None,
) -> dict:
    """Replace an existing saved strategy (same payload rules as `save_strategy`; the REST
    API's PUT semantics -- a full replace, not a merge). `{"error": ...}` if the id is
    unknown or the universe-source rule is violated."""
    try:
        updated = strategy_store.update_strategy(
            strategy_id,
            SavedStrategy(name=name, code=code, symbols=symbols, universe_index=universe_index),
        )
    except ValueError as exc:
        return {"error": str(exc)}
    if updated is None:
        return {"error": f"Strategy {strategy_id!r} not found."}
    _audit(
        "update_strategy",
        {"strategy_id": strategy_id, "name": name, "symbols": symbols, "universe_index": universe_index},
    )
    return _dump(updated)


def delete_strategy(strategy_id: str) -> dict:
    """Delete a saved strategy by id. `{"ok": true}` on success; `{"error": ...}` if the id
    is unknown. (Deleting from the library never touches engine data or the cache.)"""
    if not strategy_store.delete_strategy(strategy_id):
        return {"error": f"Strategy {strategy_id!r} not found."}
    _audit("delete_strategy", {"strategy_id": strategy_id})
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
    "update_settings": update_settings,
}
