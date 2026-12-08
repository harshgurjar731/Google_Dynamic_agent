"""Agent definitions, workspace-scoped, in ``provider_agents``.

Plain CRUD in a session per call. ``update`` bumps ``version`` and snapshots the
previous definition into ``provider_agent_versions``; ``delete`` is a soft delete
(``deleted_at``) so workflows that still name a deleted agent take the normal
"agent not found" path. ``update`` with ``tools`` replaces the whole array;
``metadata`` is merged by the caller (agent_service), not here.
"""
from __future__ import annotations

import asyncio
import copy
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.providers.errors import InvalidRequest, NotFound

TOOL_TYPES = {"function", "document_library", "web_search", "web_search_premium", "code_interpreter", "image_generation", "connector"}
FIELDS = ("name", "description", "model", "instructions", "tools", "completion_args", "guardrails", "handoffs", "metadata", "deployment_chat")
NAME_SLUG = re.compile(r"[^a-z0-9_]+")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _session():
    from app.database import SessionLocal

    if SessionLocal is None:
        raise RuntimeError("database is not available")
    return SessionLocal()


def _to_dict(row: Any) -> Dict[str, Any]:
    return {
        "id": row.id,
        "object": "agent",
        "name": row.name,
        "description": row.description or "",
        "model": row.model,
        "instructions": row.instructions or "",
        "tools": copy.deepcopy(row.tools or []),
        "completion_args": copy.deepcopy(row.completion_args or {}),
        "guardrails": copy.deepcopy(row.guardrails or []),
        "handoffs": [h for h in (row.handoffs or [])],  # (module defines list())
        "metadata": copy.deepcopy(row.metadata_ or {}),
        "version": int(row.version or 0),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "deployment_chat": bool(row.deployment_chat),
    }


def _normalise_tool(t: Any) -> Dict[str, Any]:
    if hasattr(t, "model_dump"):
        t = t.model_dump(exclude_none=True)
    if not isinstance(t, dict):
        raise InvalidRequest(status=422, message=f"Unsupported tool entry: {t!r}")
    ttype = t.get("type") or "function"
    if ttype not in TOOL_TYPES:
        raise InvalidRequest(status=422, message=f"Unknown tool type: {ttype}")
    if ttype == "web_search_premium":
        t = dict(t, type="web_search")
    return dict(t, type=t.get("type", ttype))


def _validate(db: Any, ws: Optional[str], data: Dict[str, Any], self_id: Optional[str] = None) -> Dict[str, Any]:
    from app.providers.models import ProviderAgent

    out = {k: v for k, v in data.items() if k in FIELDS}
    if "model" in out and not (out["model"] or "").strip():
        raise InvalidRequest(status=422, message="An agent needs a model.")
    if "tools" in out:
        out["tools"] = [_normalise_tool(t) for t in (out["tools"] or [])]
    if "handoffs" in out:
        ids = [h for h in (out["handoffs"] or []) if h]
        if ids:
            q = db.query(ProviderAgent.id).filter(ProviderAgent.id.in_(ids), ProviderAgent.deleted_at.is_(None))
            if ws:
                q = q.filter(ProviderAgent.workspace_id == ws)
            found = {r[0] for r in q.all()}
            missing = [h for h in ids if h not in found or h == self_id]
            if missing:
                raise InvalidRequest(status=422, message=f"Handoff agents not found: {', '.join(missing)}")
        out["handoffs"] = ids
    for key in ("guardrails",):
        if key in out and out[key] is not None:
            out[key] = [g.model_dump(exclude_none=True) if hasattr(g, "model_dump") else g for g in out[key]]
    if "completion_args" in out and hasattr(out["completion_args"], "model_dump"):
        out["completion_args"] = out["completion_args"].model_dump(exclude_none=True)
    return out


def _ws(ctx: Any) -> Optional[str]:
    from app.auth.context import current_workspace_id

    return getattr(ctx, "workspace_id", None) or current_workspace_id()


def _load(db: Any, ctx: Any, agent_id: str, include_deleted: bool = False) -> Any:
    from app.providers.models import ProviderAgent

    q = db.query(ProviderAgent).filter(ProviderAgent.id == agent_id)
    if not include_deleted:
        q = q.filter(ProviderAgent.deleted_at.is_(None))
    ws = _ws(ctx)
    if ws:
        q = q.filter(ProviderAgent.workspace_id == ws)
    row = q.first()
    if row is None:
        raise NotFound(message="Agent not found")
    return row


# --------------------------------------------------------------------------- sync API
def create(ctx: Any, fields: Dict[str, Any]) -> Dict[str, Any]:
    from app.providers.models import ProviderAgent, new_id

    db = _session()
    try:
        data = _validate(db, _ws(ctx), fields)
        if not data.get("name"):
            raise InvalidRequest(status=422, message="An agent needs a name.")
        if not data.get("model"):
            raise InvalidRequest(status=422, message="An agent needs a model.")
        row = ProviderAgent(
            id=new_id("ag"),
            workspace_id=_ws(ctx),
            name=data["name"],
            description=data.get("description") or "",
            model=data["model"],
            instructions=data.get("instructions") or "",
            tools=data.get("tools") or [],
            completion_args=data.get("completion_args") or {},
            guardrails=data.get("guardrails") or [],
            handoffs=data.get("handoffs") or [],
            metadata_=data.get("metadata") or {},
            version=0,
            deployment_chat=bool(data.get("deployment_chat", False)),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    finally:
        db.close()


def get(ctx: Any, agent_id: str) -> Dict[str, Any]:
    db = _session()
    try:
        return _to_dict(_load(db, ctx, agent_id))
    finally:
        db.close()


def find_by_name(ctx: Any, name: str) -> Optional[Dict[str, Any]]:
    from app.providers.models import ProviderAgent

    db = _session()
    try:
        q = db.query(ProviderAgent).filter(ProviderAgent.name == name, ProviderAgent.deleted_at.is_(None))
        ws = _ws(ctx)
        if ws:
            q = q.filter(ProviderAgent.workspace_id == ws)
        row = q.order_by(ProviderAgent.created_at.desc()).first()
        return _to_dict(row) if row else None
    finally:
        db.close()


def update(ctx: Any, agent_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    from app.providers.models import ProviderAgentVersion

    db = _session()
    try:
        row = _load(db, ctx, agent_id)
        data = _validate(db, _ws(ctx), fields, self_id=agent_id)
        if not data:
            return _to_dict(row)
        db.add(ProviderAgentVersion(workspace_id=row.workspace_id, agent_id=row.id, version=int(row.version or 0), snapshot=_to_dict(row)))
        for key, value in data.items():
            if key == "metadata":
                row.metadata_ = value or {}
            elif key in ("tools", "guardrails", "handoffs"):
                setattr(row, key, value or [])
            elif key == "completion_args":
                row.completion_args = value or {}
            elif key == "deployment_chat":
                row.deployment_chat = bool(value)
            elif value is not None:
                setattr(row, key, value)
        row.version = int(row.version or 0) + 1
        row.updated_at = _now()
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    finally:
        db.close()


def update_version(ctx: Any, agent_id: str, version: int) -> Dict[str, Any]:
    """Restore a previous snapshot (as a new version)."""
    from app.providers.models import ProviderAgentVersion

    db = _session()
    try:
        row = _load(db, ctx, agent_id)
        snap = (
            db.query(ProviderAgentVersion)
            .filter(ProviderAgentVersion.agent_id == agent_id, ProviderAgentVersion.version == int(version))
            .first()
        )
        if snap is None:
            raise NotFound(message=f"Agent version {version} not found")
        fields = {k: snap.snapshot.get(k) for k in FIELDS if k in snap.snapshot}
        row_id = row.id
    finally:
        db.close()
    return update(ctx, row_id, fields)


def delete(ctx: Any, agent_id: str) -> None:
    db = _session()
    try:
        row = _load(db, ctx, agent_id)
        row.deleted_at = _now()
        db.commit()
    finally:
        db.close()


def list(ctx: Any, page: int = 0, page_size: int = 100) -> List[Dict[str, Any]]:  # noqa: A001
    from app.providers.models import ProviderAgent

    db = _session()
    try:
        q = db.query(ProviderAgent).filter(ProviderAgent.deleted_at.is_(None))
        ws = _ws(ctx)
        if ws:
            q = q.filter(ProviderAgent.workspace_id == ws)
        size = max(1, min(int(page_size or 100), 1000))
        rows = q.order_by(ProviderAgent.created_at.desc(), ProviderAgent.id.desc()).offset(max(0, int(page or 0)) * size).limit(size).all()
        return [_to_dict(r) for r in rows]
    finally:
        db.close()


def purge_all(workspace: Optional[str] = None) -> int:
    """Cleanup: hard-delete agents (and their versions) of one or every workspace."""
    from app.auth.context import unscoped
    from app.providers.models import ProviderAgent, ProviderAgentVersion

    with unscoped():
        db = _session()
        try:
            q = db.query(ProviderAgent)
            if workspace:
                q = q.filter(ProviderAgent.workspace_id == workspace)
            ids = [r.id for r in q.all()]
            if ids:
                db.query(ProviderAgentVersion).filter(ProviderAgentVersion.agent_id.in_(ids)).delete(synchronize_session=False)
                db.query(ProviderAgent).filter(ProviderAgent.id.in_(ids)).delete(synchronize_session=False)
            db.commit()
            return len(ids)
        finally:
            db.close()


def purge_deleted(older_than: Optional[datetime] = None) -> int:
    """Remove soft-deleted agents (cleanup)."""
    from app.auth.context import unscoped
    from app.providers.models import ProviderAgent

    with unscoped():
        db = _session()
        try:
            q = db.query(ProviderAgent).filter(ProviderAgent.deleted_at.isnot(None))
            if older_than is not None:
                q = q.filter(ProviderAgent.deleted_at < older_than)
            n = q.delete(synchronize_session=False)
            db.commit()
            return int(n or 0)
        finally:
            db.close()


# --------------------------------------------------------------------------- async variants
async def create_async(ctx: Any, fields: Dict[str, Any]) -> Dict[str, Any]:
    return await asyncio.to_thread(create, ctx, fields)


async def get_async(ctx: Any, agent_id: str) -> Dict[str, Any]:
    return await asyncio.to_thread(get, ctx, agent_id)


async def update_async(ctx: Any, agent_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    return await asyncio.to_thread(update, ctx, agent_id, fields)


async def delete_async(ctx: Any, agent_id: str) -> None:
    await asyncio.to_thread(delete, ctx, agent_id)


async def list_async(ctx: Any, page: int = 0, page_size: int = 100) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(list, ctx, page, page_size)


def slug(name: str) -> str:
    s = NAME_SLUG.sub("_", (name or "").lower()).strip("_")
    return s or "agent"
