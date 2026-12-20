from fastapi import APIRouter, HTTPException

from app.core.project_store import (
    ProjectDateLockedError,
    ProjectLockedError,
    ProjectUpdate,
    SavedProject,
    create_project,
    delete_project,
    deploy_project,
    freeze_project,
    get_project,
    list_projects,
    update_project,
)

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("", response_model=list[SavedProject])
def get_projects() -> list[SavedProject]:
    return list_projects()


@router.post("", response_model=SavedProject)
def post_project(project: SavedProject) -> SavedProject:
    return create_project(project)


@router.get("/{project_id}", response_model=SavedProject)
def get_project_route(project_id: str) -> SavedProject:
    project = get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.put("/{project_id}", response_model=SavedProject)
def put_project(project_id: str, patch: ProjectUpdate) -> SavedProject:
    try:
        updated = update_project(project_id, patch)
    except ProjectDateLockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProjectLockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return updated


@router.post("/{project_id}/freeze", response_model=SavedProject)
def post_freeze(project_id: str) -> SavedProject:
    """Freeze a fully layered project: immutable from here on, unlocks one-time OOS."""
    updated, error = freeze_project(project_id)
    if error == "Project not found":
        raise HTTPException(status_code=404, detail=error)
    if error:
        raise HTTPException(status_code=400, detail=error)
    assert updated is not None
    return updated


@router.post("/{project_id}/deploy", response_model=SavedProject)
def post_deploy(project_id: str) -> SavedProject:
    """Mark a frozen, OOS-evaluated project deployed to IBKR paper."""
    updated, error = deploy_project(project_id)
    if error == "Project not found":
        raise HTTPException(status_code=404, detail=error)
    if error:
        raise HTTPException(status_code=400, detail=error)
    assert updated is not None
    return updated


@router.delete("/{project_id}")
def delete_project_route(project_id: str) -> dict[str, bool]:
    try:
        deleted = delete_project(project_id)
    except ProjectLockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"ok": True}
