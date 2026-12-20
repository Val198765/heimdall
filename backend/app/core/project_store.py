"""Persisted project workspace linking research, strategies, portfolios and risk.

A project is the durable thread through Heimdall's research workflow:

    research notebook -> saved strategy -> portfolio / sleeves -> risk -> live paper

It stores only app-owned references and project metadata in ``backend/data/projects.json``
(never market data).  Mirrors the strategy/portfolio libraries' atomic JSON store pattern.
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.atomic_store import write_text_atomic
from app.core.date_splits import DateSplits, default_date_splits

PROJECTS_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "projects.json"

_lock = threading.Lock()

ProjectStep = Literal["research", "strategy", "portfolio", "risk", "live"]
ProjectStatus = Literal["building", "frozen", "deployed"]


class ProjectLockedError(RuntimeError):
    """Raised when trying to modify a frozen/deployed (immutable) project."""


class ProjectDateLockedError(ValueError):
    """Raised when trying to change project dates after creation."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_name(value: str) -> str:
    cleaned = str(value or "").strip()
    if not cleaned:
        raise ValueError("Project name cannot be empty.")
    return cleaned


def _dedupe_ids(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in values:
        value = str(raw or "").strip()
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out


class SavedProject(BaseModel):
    id: str = ""
    name: str
    description: str = ""
    current_step: ProjectStep = "research"
    start: str | None = None
    end: str | None = None
    splits: DateSplits | None = None
    universe_index: str | None = None
    benchmark_symbol: str = "SPY"
    notebook_ids: list[str] = Field(default_factory=list)
    strategy_ids: list[str] = Field(default_factory=list)
    portfolio_ids: list[str] = Field(default_factory=list)
    notes: str = ""
    # Lifecycle: building -> frozen (immutable, unlocks one-time OOS) -> deployed (paper).
    status: ProjectStatus = "building"
    frozen_at: str | None = None
    deployed_at: str | None = None
    deployment: dict[str, Any] = Field(default_factory=dict)
    # One-time OOS evaluation record: only possible once the project is frozen, and recorded
    # permanently (no reset); deploy requires it.
    oos_evaluated: bool = False
    oos_evaluated_at: str | None = None
    oos_evaluation_run_id: str | None = None
    oos_evaluation_kind: str | None = None
    oos_evaluation_name: str | None = None
    oos_evaluation_summary: dict[str, Any] = Field(default_factory=dict)
    # Which one-time OOS framework was chosen first: fixed_layers (Portfolio & Layers) or
    # risk_optimization (Risk & Optimization). Once OOS is recorded the project is immutable.
    oos_framework: str | None = None
    # Latest completed Validation optimization for this project. Required to unlock the
    # one-time OOS optimization path; plain fixed-layer OOS does not require it.
    validation_optimization_run_id: str | None = None
    validation_optimization_at: str | None = None
    validation_optimization_name: str | None = None
    validation_optimization_summary: dict[str, Any] = Field(default_factory=dict)
    validation_optimization_mode: str | None = None
    validation_optimization_target_tracking_error: float | None = None
    validation_optimization_allocation_rebalance_frequency: str | None = None
    created_at: str = ""
    updated_at: str = ""

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        return _clean_name(value)

    @field_validator("notebook_ids", "strategy_ids", "portfolio_ids", mode="before")
    @classmethod
    def _normalise_ids(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, (list, tuple)):
            return _dedupe_ids([str(v) for v in value])
        return []

    @model_validator(mode="after")
    def _normalise_splits(self) -> "SavedProject":
        if self.splits is None:
            self.splits = default_date_splits(self.start, self.end)
        self.start = self.splits.train.start
        self.end = self.splits.oos.end
        return self


class ProjectUpdate(BaseModel):
    """Partial update payload for PUT /projects/{id}."""

    name: str | None = None
    description: str | None = None
    current_step: ProjectStep | None = None
    start: str | None = None
    end: str | None = None
    splits: DateSplits | None = None
    universe_index: str | None = None
    benchmark_symbol: str | None = None
    notebook_ids: list[str] | None = None
    strategy_ids: list[str] | None = None
    portfolio_ids: list[str] | None = None
    notes: str | None = None

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _clean_name(value)


def _load_all() -> list[SavedProject]:
    if not PROJECTS_PATH.exists():
        return []
    try:
        raw = json.loads(PROJECTS_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        return []
    if not isinstance(raw, list):
        return []
    projects: list[SavedProject] = []
    for item in raw:
        try:
            projects.append(SavedProject.model_validate(item))
        except Exception:
            # Skip malformed entries rather than breaking the whole workspace.
            continue
    return projects


def _save_all(projects: list[SavedProject]) -> None:
    write_text_atomic(PROJECTS_PATH, json.dumps([p.model_dump() for p in projects], indent=2))


def list_projects() -> list[SavedProject]:
    return _load_all()


def get_project(project_id: str) -> SavedProject | None:
    for project in _load_all():
        if project.id == project_id:
            return project
    return None


def create_project(project: SavedProject) -> SavedProject:
    now = _now()
    with _lock:
        projects = _load_all()
        project.id = uuid.uuid4().hex
        project.name = _clean_name(project.name)
        project.created_at = now
        project.updated_at = now
        projects.append(project)
        _save_all(projects)
    return project


def update_project(project_id: str, patch: ProjectUpdate) -> SavedProject | None:
    with _lock:
        projects = _load_all()
        for idx, existing in enumerate(projects):
            if existing.id != project_id:
                continue
            if patch.model_fields_set & {"start", "end", "splits"}:
                raise ProjectDateLockedError(
                    "Project dates are set at creation and cannot be changed afterwards."
                )
            if existing.status != "building":
                raise ProjectLockedError(
                    f"Project is {existing.status} and immutable; it is deploy-only."
                )
            data = existing.model_dump()
            updates = patch.model_dump(exclude_unset=True)
            updates.pop("id", None)
            updates.pop("start", None)
            updates.pop("end", None)
            updates.pop("splits", None)
            if "name" in updates:
                if updates["name"] is None:
                    updates.pop("name")
                else:
                    updates["name"] = _clean_name(updates["name"])
            if "current_step" in updates and updates["current_step"] is None:
                updates.pop("current_step")
            if "benchmark_symbol" in updates and updates["benchmark_symbol"] is None:
                updates.pop("benchmark_symbol")
            for list_key in ("notebook_ids", "strategy_ids", "portfolio_ids"):
                if list_key in updates:
                    if updates[list_key] is None:
                        updates.pop(list_key)
                    else:
                        updates[list_key] = _dedupe_ids(
                            [str(v) for v in updates[list_key]]
                        )
            for text_key in ("description", "notes"):
                if text_key in updates and updates[text_key] is None:
                    updates[text_key] = ""
            data.update(updates)
            data["id"] = project_id
            data["created_at"] = existing.created_at
            data["updated_at"] = _now()
            updated = SavedProject.model_validate(data)
            projects[idx] = updated
            _save_all(projects)
            return updated
    return None


def delete_project(project_id: str) -> bool:
    """Delete the project workspace record (any lifecycle status). Linked notebooks,
    strategies and portfolios remain in their libraries; freezing locks artifact edits, not
    deletion of the project workspace itself."""
    with _lock:
        projects = _load_all()
        existing = next((p for p in projects if p.id == project_id), None)
        if existing is None:
            return False
        remaining = [p for p in projects if p.id != project_id]
        _save_all(remaining)
    return True


def artifact_ids_locked(kind: str) -> set[str]:
    """IDs of artifacts (notebook/strategy/portfolio) referenced by frozen/deployed projects."""
    return {
        artifact_id
        for project in list_projects()
        if project.status in ("frozen", "deployed")
        for artifact_id in getattr(project, kind, []) or []
    }


def artifact_is_locked(kind: str, artifact_id: str) -> bool:
    return artifact_id in artifact_ids_locked(kind)


def data_access_limit(project_id: str | None) -> tuple[str | None, str | None]:
    """Return `(max_iso_date, error)` for project-bound research data access.

    OOS data is hidden everywhere until the project's one-time OOS test has been run: while
    `building` and while `frozen` before OOS evaluation, all research/notebook/explorer data
    access is capped at the end of the Validation window. Only after the one-time OOS test is
    recorded (`oos_evaluated=True`) is normal data access allowed for inspection.
    """
    if not project_id:
        return None, None
    project = get_project(project_id)
    if project is None:
        return None, f"Unknown project {project_id!r}."
    if project.splits is not None and (
        project.status == "building" or not project.oos_evaluated
    ):
        return project.splits.validation.end, None
    return None, None


def freeze_project(project_id: str) -> tuple[SavedProject | None, str | None]:
    """Freeze a project after validating that it is fully layered.

    Requires at least one linked alpha fund, exactly one linked beta fund, and at least one
    linked portfolio containing both alpha and beta sleeves with non-zero weights.  Once
    frozen, all project fields/links are immutable and the one-time OOS test becomes available.
    """
    from app.core import portfolio_store, strategy_store

    with _lock:
        projects = _load_all()
        for idx, existing in enumerate(projects):
            if existing.id != project_id:
                continue
            if existing.status != "building":
                return None, f"Project is already {existing.status}; it cannot be frozen again."
            strategies = {s.id: s for s in strategy_store.list_strategies()}
            linked_strategies = [strategies[i] for i in existing.strategy_ids if i in strategies]
            alphas = [s for s in linked_strategies if getattr(s, "layer_type", "alpha") == "alpha"]
            betas = [s for s in linked_strategies if getattr(s, "layer_type", "beta") == "beta"]
            if len(alphas) < 1:
                return None, (
                    "Freeze requires at least one linked alpha fund/strategy. "
                    "Save/create alpha and beta funds in Strategy Console first."
                )
            if len(betas) != 1:
                return None, (
                    f"Freeze requires exactly one linked beta fund/strategy (found {len(betas)}). "
                    "Mark one strategy as beta and the rest as alpha."
                )
            portfolios = {p.id: p for p in portfolio_store.list_portfolios()}
            linked_portfolios = [portfolios[i] for i in existing.portfolio_ids if i in portfolios]
            if not linked_portfolios:
                return None, (
                    "Freeze requires a saved layered portfolio linked to the project. "
                    "Build and save one in Portfolio & Layers first."
                )
            layered = [
                p
                for p in linked_portfolios
                if any(getattr(s, "layer_type", "alpha") == "beta" for s in p.sleeves)
                and any(getattr(s, "layer_type", "alpha") == "alpha" for s in p.sleeves)
                and sum(abs(float(s.weight)) for s in p.sleeves) > 0
            ]
            if not layered:
                return None, (
                    "The linked portfolio must be layered with at least one alpha sleeve and "
                    "one beta sleeve with non-zero weights."
                )
            now = _now()
            data = existing.model_dump()
            data.update({"status": "frozen", "frozen_at": now, "updated_at": now})
            updated = SavedProject.model_validate(data)
            projects[idx] = updated
            _save_all(projects)
            return updated, None
    return None, "Project not found"


def deploy_project(project_id: str) -> tuple[SavedProject | None, str | None]:
    """Mark a frozen, OOS-evaluated project deployed to IBKR paper (deploy-only stage)."""
    with _lock:
        projects = _load_all()
        for idx, existing in enumerate(projects):
            if existing.id != project_id:
                continue
            if existing.status == "building":
                return None, (
                    "Freeze the project and complete its one-time OOS test before deploying."
                )
            if existing.status == "deployed":
                return None, "Project is already deployed."
            if not existing.oos_evaluated:
                return None, (
                    "Run the one-time OOS portfolio test after freezing before deploying."
                )
            if not existing.portfolio_ids:
                return None, "Project has no linked portfolio to deploy."
            now = _now()
            data = existing.model_dump()
            data.update(
                {
                    "status": "deployed",
                    "deployed_at": now,
                    "deployment": {
                        "mode": "ibkr_paper",
                        "portfolio_id": existing.portfolio_ids[0],
                        "deployed_at": now,
                        "oos_evaluation_run_id": existing.oos_evaluation_run_id,
                    },
                    "updated_at": now,
                }
            )
            updated = SavedProject.model_validate(data)
            projects[idx] = updated
            _save_all(projects)
            return updated, None
    return None, "Project not found"


def record_validation_optimization(
    project_id: str,
    *,
    run_id: str | None,
    name: str | None,
    summary: dict[str, Any] | None = None,
    mode: str | None = None,
    target_tracking_error: float | None = None,
    allocation_rebalance_frequency: str | None = None,
) -> tuple[SavedProject | None, str | None]:
    """Record the project's latest completed Validation optimization run.

    Only while the project is still `building`; this is evidence that Validation optimization
    was run before freezing and unlocks the one-time OOS optimization path on the frozen project.
    """
    with _lock:
        projects = _load_all()
        for idx, existing in enumerate(projects):
            if existing.id != project_id:
                continue
            if existing.status != "building":
                return existing, None
            now = _now()
            data = existing.model_dump()
            data.update(
                {
                    "validation_optimization_run_id": run_id,
                    "validation_optimization_at": now,
                    "validation_optimization_name": name,
                    "validation_optimization_summary": dict(summary or {}),
                    "validation_optimization_mode": mode,
                    "validation_optimization_target_tracking_error": target_tracking_error,
                    "validation_optimization_allocation_rebalance_frequency": (
                        allocation_rebalance_frequency
                    ),
                    "updated_at": now,
                }
            )
            updated = SavedProject.model_validate(data)
            projects[idx] = updated
            _save_all(projects)
            return updated, None
    return None, "Project not found"


def record_oos_evaluation(
    project_id: str,
    *,
    run_id: str | None,
    kind: str | None,
    name: str | None,
    summary: dict[str, Any] | None = None,
    framework: str | None = None,
) -> tuple[SavedProject | None, str | None]:
    """Atomically mark a project's one-time OOS evaluation (only after the project is frozen)."""
    with _lock:
        projects = _load_all()
        for idx, existing in enumerate(projects):
            if existing.id != project_id:
                continue
            if existing.status == "building":
                return None, (
                    "OOS data is locked until the project's one-time OOS test is recorded. Freeze the project after "
                    "layering the full portfolio first."
                )
            if existing.oos_evaluated:
                if run_id and existing.oos_evaluation_run_id == run_id:
                    return existing, None
                return None, (
                    "Out-of-sample test has already been evaluated for this project; it is a "
                    "one-time test and the project is deploy-only."
                )
            now = _now()
            resolved_framework = framework or (
                "risk_optimization" if kind == "optimize" else "fixed_layers"
            )
            data = existing.model_dump()
            data.update(
                {
                    "oos_evaluated": True,
                    "oos_evaluated_at": now,
                    "oos_evaluation_run_id": run_id,
                    "oos_evaluation_kind": kind,
                    "oos_evaluation_name": name,
                    "oos_evaluation_summary": dict(summary or {}),
                    "oos_framework": resolved_framework,
                    "updated_at": now,
                }
            )
            updated = SavedProject.model_validate(data)
            projects[idx] = updated
            _save_all(projects)
            return updated, None
    return None, "Project not found"
