"""The workflow registry: which workflows are published, under which task queue, and
whether they are archived. Rows live in ``workflow_registry``.

Paging is by cursor: base64 of the last ``(created_at, workflow_id)`` pair (oldest
first), so concurrent inserts never shift pages.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.config import settings
from app.providers.errors import NotFound

logger = logging.getLogger(__name__)


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _to_dict(row: Any) -> Dict[str, Any]:
    return {
        "id": row.workflow_id,
        "name": row.name,
        "display_name": row.display_name or row.name,
        "description": row.description or "",
        "archived": bool(row.archived),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "available_in_chat_assistant": bool(row.available_in_chat_assistant),
        "version": int(row.version or 0),
        "task_queue": row.task_queue,
        "workspace_id": row.workspace_id,
    }


def encode_cursor(created_at: Optional[datetime], workflow_id: str) -> str:
    raw = json.dumps([_iso(created_at), workflow_id])
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def decode_cursor(cursor: str) -> tuple:
    created, wid = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8"))
    dt = datetime.fromisoformat(created) if created else None
    if dt is not None and dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt, wid


def register(ws: Optional[str], name: str, display_name: Optional[str] = None, description: Optional[str] = None,
             task_queue: Optional[str] = None, module_sha256: Optional[str] = None) -> Dict[str, Any]:
    from app.providers.models import WorkflowRegistry, new_id

    db = _session()
    try:
        row = db.query(WorkflowRegistry).filter(WorkflowRegistry.workspace_id == ws, WorkflowRegistry.name == name).first()
        if row is None:
            row = WorkflowRegistry(workflow_id=new_id("wf"), workspace_id=ws, name=name, version=0, created_at=_now())
            db.add(row)
        row.display_name = display_name if display_name is not None else (row.display_name or name)
        if description is not None:
            row.description = description
        row.task_queue = task_queue or row.task_queue or settings.DEPLOYMENT_NAME
        if module_sha256 is not None:
            row.module_sha256 = module_sha256
        row.version = int(row.version or 0) + 1
        row.archived = False
        row.updated_at = _now()
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    finally:
        db.close()


def get_by_name(ws: Optional[str], name: str) -> Optional[Dict[str, Any]]:
    from app.providers.models import WorkflowRegistry

    db = _session()
    try:
        q = db.query(WorkflowRegistry).filter(WorkflowRegistry.name == name)
        if ws is not None:
            q = q.filter(WorkflowRegistry.workspace_id == ws)
        row = q.first()
        return _to_dict(row) if row else None
    finally:
        db.close()


def get_by_id(workflow_id: str) -> Dict[str, Any]:
    from app.providers.models import WorkflowRegistry

    db = _session()
    try:
        row = db.query(WorkflowRegistry).filter(WorkflowRegistry.workflow_id == workflow_id).first()
        if row is None:
            raise NotFound(message="Workflow not found")
        return _to_dict(row)
    finally:
        db.close()


def list(ws: Optional[str] = None, cursor: Optional[str] = None, limit: int = 50, include_archived: bool = True) -> Dict[str, Any]:  # noqa: A001
    from sqlalchemy import and_, or_

    from app.providers.models import WorkflowRegistry

    db = _session()
    try:
        q = db.query(WorkflowRegistry)
        if ws is not None:
            q = q.filter(WorkflowRegistry.workspace_id == ws)
        if not include_archived:
            q = q.filter(WorkflowRegistry.archived.is_(False))
        if cursor:
            created, wid = decode_cursor(cursor)
            q = q.filter(or_(WorkflowRegistry.created_at > created, and_(WorkflowRegistry.created_at == created, WorkflowRegistry.workflow_id > wid)))
        size = max(1, min(int(limit or 50), 500))
        rows = q.order_by(WorkflowRegistry.created_at, WorkflowRegistry.workflow_id).limit(size + 1).all()
        items = [_to_dict(r) for r in rows[:size]]
        nxt = encode_cursor(rows[size - 1].created_at, rows[size - 1].workflow_id) if len(rows) > size else None
        return {"items": items, "next_cursor": nxt}
    finally:
        db.close()


def _set(workflow_id: str, **values: Any) -> Dict[str, Any]:
    from app.providers.models import WorkflowRegistry

    db = _session()
    try:
        row = db.query(WorkflowRegistry).filter(WorkflowRegistry.workflow_id == workflow_id).first()
        if row is None:
            raise NotFound(message="Workflow not found")
        for k, v in values.items():
            if v is not None:
                setattr(row, k, v)
        row.updated_at = _now()
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    finally:
        db.close()


def archive(workflow_id: str) -> Dict[str, Any]:
    return _set(workflow_id, archived=True)


def unarchive(workflow_id: str) -> Dict[str, Any]:
    return _set(workflow_id, archived=False)


def update(workflow_id: str, display_name: Optional[str] = None, description: Optional[str] = None,
           available_in_chat_assistant: Optional[bool] = None) -> Dict[str, Any]:
    return _set(workflow_id, display_name=display_name, description=description, available_in_chat_assistant=available_in_chat_assistant)


def delete(workflow_id: str) -> None:
    from app.providers.models import WorkflowRegistry

    db = _session()
    try:
        db.query(WorkflowRegistry).filter(WorkflowRegistry.workflow_id == workflow_id).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _ts_seconds(ts: Any) -> float:
    if ts is None:
        return 0.0
    if hasattr(ts, "seconds"):
        return float(ts.seconds) + float(getattr(ts, "nanos", 0) or 0) / 1e9
    if isinstance(ts, datetime):
        return ts.timestamp()
    return 0.0


async def pollers(task_queue: str) -> List[Dict[str, Any]]:
    from temporalio.api.enums.v1 import TaskQueueType
    from temporalio.api.taskqueue.v1 import TaskQueue
    from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest

    from app.providers.temporal.client import get_client

    client = await get_client()
    resp = await client.workflow_service.describe_task_queue(DescribeTaskQueueRequest(
        namespace=settings.TEMPORAL_NAMESPACE,
        task_queue=TaskQueue(name=task_queue),
        task_queue_type=TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW,
    ))
    return [{"identity": p.identity, "last_access_time": _ts_seconds(p.last_access_time)} for p in resp.pollers]


async def wait_for_poller(task_queue: str, since: Optional[float] = None, timeout: Optional[float] = None) -> bool:
    """True once a poller on ``task_queue`` was seen after ``since`` (epoch seconds)."""
    since = since if since is not None else time.time()
    deadline = time.monotonic() + float(timeout if timeout is not None else settings.WORKFLOW_REGISTRATION_WAIT)
    while time.monotonic() < deadline:
        try:
            if any(p["last_access_time"] > since for p in await pollers(task_queue)):
                return True
        except Exception as exc:
            logger.debug("describe_task_queue %s: %s", task_queue, exc)
        await asyncio.sleep(1.0)
    return False
