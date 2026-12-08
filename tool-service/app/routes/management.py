"""Tool management: listing, version history, activation, approval, rejection,
deletion, updates, import of known-good code, MCP publishing, secret
availability, and the Settings → Cleanup endpoints.

`/tools/{tool_id:int}` is declared last, with an int converter, so the literal
paths are never captured by it. Cleanup keeps running jobs (a running job would
write its tool back moments later) and the predefined native tools.
"""
import json
import logging
import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import SynthesisJob, ToolRecord
from app.schemas import ApproveRejectResponse, ToolImportRequest, ToolListResponse, ToolResponse, ToolUpdateRequest
from app.seed_native_tools import seed_native_tools
from app.services.synthesis_service import (
    PREDEFINED_TOOL_NAMES,
    activate_version,
    approve_tool,
    delete_tool,
    import_tool,
    reject_tool,
    update_tool,
)
from app.synthesis import registry

logger = logging.getLogger(__name__)
router = APIRouter(tags=["management"])

_DOCUMENTS_DIR = "/app/documents"


class PublishRequest(BaseModel):
    server_name: str


def _loads(text: Optional[str]) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _record_to_response(record: ToolRecord, full: bool = True) -> ToolResponse:
    spec = _loads(record.spec_json) or {}
    return ToolResponse(
        id=record.id,
        name=record.name,
        hash=record.hash,
        version=record.version or "1.0.0",
        version_no=record.version_no or 1,
        is_active=bool(record.is_active),
        schema=_loads(record.schema_json) or {},
        output_schema=_loads(record.output_schema_json),
        status=record.status or "pending_approval",
        source_code=record.source_code or "",
        sandbox_output=record.sandbox_output,
        created_at=record.created_at,
        mcp_published=bool(record.mcp_published),
        mcp_server_name=record.mcp_server_name,
        purpose=record.purpose or "tool",
        kind=record.kind or "pure",
        side_effects=record.side_effects or "none",
        review_required=bool(record.review_required),
        spec=spec if full and spec else None,
        report=_loads(record.report_json) if full else None,
        secrets=list(spec.get("secrets") or []) if isinstance(spec, dict) else [],
    )


def _checked(result: Dict[str, Any]) -> Dict[str, Any]:
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result.get("message") or "error")
    return result


# ── listing ─────────────────────────────────────────────────────────────


@router.get("/tools", response_model=ToolListResponse)
def list_tools(include_versions: bool = Query(False), db: Session = Depends(get_db)) -> ToolListResponse:
    rows = db.query(ToolRecord).order_by(ToolRecord.name, ToolRecord.version_no.desc()).all()
    if include_versions:
        tools = [_record_to_response(r, full=False) for r in rows]
        return ToolListResponse(tools=tools, count=len(tools))
    by_name: Dict[str, List[ToolRecord]] = {}
    for r in rows:
        by_name.setdefault(r.name, []).append(r)
    picked: List[ToolRecord] = []
    for _name, versions in by_name.items():
        active = [v for v in versions if v.is_active and v.status == "approved"]
        picked.extend(active)
        picked.extend(v for v in versions if v.status == "pending_approval" and v not in active)
        if not active:
            picked.extend(v for v in versions if v.status not in ("approved", "pending_approval"))
    tools = [_record_to_response(r, full=False) for r in picked]
    return ToolListResponse(tools=tools, count=len(tools))


@router.get("/tools/pending", response_model=ToolListResponse)
def pending_tools(db: Session = Depends(get_db)) -> ToolListResponse:
    rows = db.query(ToolRecord).filter(ToolRecord.status == "pending_approval").order_by(ToolRecord.id.desc()).all()
    tools = [_record_to_response(r) for r in rows]
    return ToolListResponse(tools=tools, count=len(tools))


@router.get("/tools/by-hash/{content_hash}", response_model=ToolResponse)
def tool_by_hash(content_hash: str, db: Session = Depends(get_db)) -> ToolResponse:
    record = registry.find_by_hash(db, content_hash)
    if record is None:
        raise HTTPException(status_code=404, detail="Tool not found")
    return _record_to_response(record)


@router.get("/tools/{name}/versions")
def tool_versions(name: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    rows = registry.versions_of(db, name)
    if not rows:
        raise HTTPException(status_code=404, detail=f"No versions of '{name}'")
    versions = [_record_to_response(r).model_dump(mode="json") for r in rows]
    return {"name": name, "versions": versions, "count": len(versions)}


@router.get("/secrets/status")
def secrets_status(names: str = Query("")) -> Dict[str, Any]:
    allow = settings.secrets_allowlist
    wanted = [n.strip() for n in names.split(",") if n.strip()]
    return {"secrets": {n: {"allowed": n in allow, "set": n in allow and bool(os.environ.get(n))} for n in wanted}}


# ── changes ─────────────────────────────────────────────────────────────


@router.post("/tools/import")
def import_tool_route(body: ToolImportRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    return _checked(import_tool(db, body.name, body.schema, body.source_code, row_hash=body.hash,
                                version=body.version, purpose=body.purpose, version_no=body.version_no))


@router.post("/tools/{tool_id}/activate")
def activate(tool_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    return _checked(activate_version(db, tool_id))


@router.post("/tools/{tool_id}/approve", response_model=ApproveRejectResponse)
def approve(tool_id: int, db: Session = Depends(get_db)) -> ApproveRejectResponse:
    r = _checked(approve_tool(db, tool_id))
    return ApproveRejectResponse(status=r["status"], tool_name=r["tool_name"], message=r["message"])


@router.post("/tools/{tool_id}/reject", response_model=ApproveRejectResponse)
def reject(tool_id: int, body: Optional[Dict[str, Any]] = Body(default=None),
           db: Session = Depends(get_db)) -> ApproveRejectResponse:
    r = _checked(reject_tool(db, tool_id))
    return ApproveRejectResponse(status=r["status"], tool_name=r["tool_name"], message=r["message"])


@router.delete("/tools/{tool_id}")
def delete(tool_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    return _checked(delete_tool(db, tool_id))


@router.put("/tools/{tool_id}")
def update(tool_id: int, body: ToolUpdateRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    return _checked(update_tool(db, tool_id, body.source_code, body.description, body.purpose))


@router.post("/tools/{tool_id}/publish-mcp")
async def publish_to_mcp(tool_id: int, body: PublishRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    from app.services.mcp_manager import mcp_manager
    from app.services.mcp_publisher import deploy_to_mcp_server, ensure_connector_registered

    record = db.get(ToolRecord, tool_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Tool not found")
    if record.status != "approved":
        raise HTTPException(status_code=400, detail=f"Only approved tools can be published (status '{record.status}')")
    if record.mcp_published and record.mcp_server_name == body.server_name:
        return {"status": "already_published", "tool_name": record.name, "server_name": body.server_name}
    server = mcp_manager.servers.get(body.server_name)
    if server is None:
        raise HTTPException(status_code=404, detail=f"MCP server '{body.server_name}' is not registered")
    try:
        deployed = await deploy_to_mcp_server(server.url, record.name, record.source_code,
                                              _loads(record.schema_json) or {})
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Deploy to '{body.server_name}' failed: {e}")
    connector_id = ""
    try:
        connector_id = await ensure_connector_registered(server.url, server.name)
    except Exception as e:  # noqa: BLE001 — best effort
        logger.warning("connector registration for %s failed: %s", server.name, e)
    record.mcp_published = True
    record.mcp_server_name = body.server_name
    db.commit()
    try:
        mcp_manager.get_server_tools(server.name)
    except Exception:  # noqa: BLE001
        pass
    return {"status": "published", "tool_name": record.name, "server_name": body.server_name,
            "deploy": deployed, "connector_id": connector_id}


# ── cleanup ─────────────────────────────────────────────────────────────


def _documents() -> List[str]:
    try:
        return [f for f in os.listdir(_DOCUMENTS_DIR) if os.path.isfile(os.path.join(_DOCUMENTS_DIR, f))]
    except OSError:
        return []


@router.get("/admin/cleanup")
def cleanup_counts(db: Session = Depends(get_db)) -> Dict[str, Any]:
    rows = db.query(ToolRecord).filter(ToolRecord.name.notin_(PREDEFINED_TOOL_NAMES)).all()
    return {
        "tools": len({r.name for r in rows}),
        "tool_versions": len(rows),
        "synthesis_jobs": db.query(SynthesisJob).count(),
        "documents": len(_documents()),
    }


@router.post("/admin/cleanup")
def cleanup(db: Session = Depends(get_db)) -> Dict[str, Any]:
    names = sorted({r.name for r in db.query(ToolRecord).filter(ToolRecord.name.notin_(PREDEFINED_TOOL_NAMES)).all()})
    versions = 0
    for name in names:
        versions += registry.delete_name(db, name)
    running = db.query(SynthesisJob).filter(SynthesisJob.status.in_(("queued", "running"))).count()
    jobs = db.query(SynthesisJob).filter(SynthesisJob.status.notin_(("queued", "running"))).delete(
        synchronize_session=False)
    db.commit()
    docs = 0
    for f in _documents():
        try:
            os.remove(os.path.join(_DOCUMENTS_DIR, f))
            docs += 1
        except OSError as e:
            logger.warning("could not delete document %s: %s", f, e)
    seed_native_tools(db)
    return {"tools": len(names), "tool_versions": versions, "synthesis_jobs": jobs,
            "synthesis_jobs_kept_running": running, "documents": docs}


# Declared last so /tools/pending and the other literal paths are not captured.
@router.get("/tools/{tool_id:int}", response_model=ToolResponse)
def get_tool(tool_id: int, db: Session = Depends(get_db)) -> ToolResponse:
    record = db.get(ToolRecord, tool_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Tool not found")
    return _record_to_response(record)
