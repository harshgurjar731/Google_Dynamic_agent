"""Changing a saved workflow by instruction (Refine with AI): propose a revision, review
it, apply or discard it, and manage the version history (list, restore, undo).
Proposing never changes the workflow; applying and restoring do, and each records a
version first. Publishing stays separate (``POST /workflows/{name}/publish``)."""
import asyncio
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.dependencies import get_ai_client
from app.services import workflow_revision_service as revisions

router = APIRouter(prefix="/workflows", tags=["workflow-revisions"])


class ProposeRevisionRequest(BaseModel):
    instruction: str = Field(default="", max_length=4000)
    focus_step_ids: List[str] = Field(default_factory=list, max_length=50)
    operations: Optional[List[Dict[str, Any]]] = Field(default=None, max_length=25)
    origin: str = Field(default="editor", pattern="^(editor|planner)$")


class ApplyRevisionRequest(BaseModel):
    allow_errors: bool = False


async def _call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        result = fn(*args, **kwargs)
        if asyncio.iscoroutine(result):
            return await result
        return result
    except revisions.RevisionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


async def _sync(fn: Callable[..., Any], *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except revisions.RevisionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/{name}/revisions")
async def list_revisions(name: str) -> Dict[str, Any]:
    rows = await _sync(revisions.list_revisions, name)
    return {"revisions": rows}


@router.post("/{name}/revisions", status_code=201)
async def propose_revision(name: str, body: ProposeRevisionRequest, client: Any = Depends(get_ai_client)) -> Any:
    return await _call(revisions.propose, client, name, body.instruction, body.focus_step_ids, body.operations,
                       body.origin)


@router.get("/{name}/revisions/{revision_id}")
async def get_revision(name: str, revision_id: str) -> Any:
    return await _sync(revisions.get_revision, name, revision_id)


@router.post("/{name}/revisions/{revision_id}/apply")
async def apply_revision(name: str, revision_id: str, body: Optional[ApplyRevisionRequest] = None) -> Any:
    return await _sync(revisions.apply, name, revision_id, bool(body and body.allow_errors))


@router.post("/{name}/revisions/{revision_id}/discard")
async def discard_revision(name: str, revision_id: str) -> Any:
    return await _sync(revisions.discard, name, revision_id)


@router.get("/{name}/revision-suggestions")
async def revision_suggestions(name: str, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    return {"suggestions": await _call(revisions.suggestions, name, client)}


@router.get("/{name}/versions")
async def list_versions(name: str) -> Any:
    return await _sync(revisions.list_versions, name)


@router.get("/{name}/versions/{version_no}")
async def get_version(name: str, version_no: int) -> Any:
    return await _sync(revisions.get_version, name, version_no)


@router.post("/{name}/versions/{version_no}/restore")
async def restore_version(name: str, version_no: int) -> Any:
    return await _sync(revisions.restore_version, name, version_no)


@router.post("/{name}/undo")
async def undo(name: str) -> Any:
    return await _sync(revisions.undo, name)
