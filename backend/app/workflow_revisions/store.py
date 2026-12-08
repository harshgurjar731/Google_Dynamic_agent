"""Synchronous persistence for revisions and versions (plain dicts out).

Supersedes stale proposals, keeps a bounded version history with a baseline, and
forgets a deleted workflow's history. Versions are compared by semantic hash, so moving
a node on the canvas is not a new version.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from app.config import settings
from app.workflow_revisions.models import OPEN_STATUSES, WorkflowRevisionRecord, WorkflowVersionRecord

logger = logging.getLogger(__name__)

_REVISION_JSON = {"focus_step_ids": list, "operations": list, "notes": list, "diff": dict, "validation": dict,
                  "proposed_definition": dict, "trace": list, "plan": dict}
_RESOLVED = ("applied", "discarded", "superseded")


def _session():
    from app.database import SessionLocal

    if SessionLocal is None:
        raise RuntimeError("The database is not available.")
    return SessionLocal()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def _definition_dict(definition: Any) -> Dict[str, Any]:
    dump = getattr(definition, "model_dump", None)
    return dump(mode="json") if callable(dump) else dict(definition or {})


def _hash(definition: Any) -> str:
    fn = getattr(definition, "semantic_hash", None)
    if callable(fn):
        return fn()
    from app.services.workflow_engine.models import WorkflowDefinition

    return WorkflowDefinition(**_definition_dict(definition)).semantic_hash()


# --------------------------------------------------------------------------- revisions
def revision_to_dict(row: WorkflowRevisionRecord, with_definition: bool = True) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "id": row.id, "workflow_name": row.workflow_name, "status": row.status, "origin": row.origin,
        "instruction": row.instruction or "", "base_hash": row.base_hash, "summary": row.summary or "",
        "clarification": row.clarification, "reasoning": row.reasoning, "error": row.error,
        "applied_version": row.applied_version, "created_at": _iso(row.created_at),
        "resolved_at": _iso(row.resolved_at),
    }
    for key, empty in _REVISION_JSON.items():
        if key == "proposed_definition" and not with_definition:
            continue
        value = getattr(row, key)
        out[key] = value if value is not None else (None if key in ("proposed_definition", "plan") else empty())
    return out


def _assign(row: WorkflowRevisionRecord, fields: Dict[str, Any]) -> None:
    for key, value in fields.items():
        if not hasattr(row, key) or key == "id":
            continue
        if key == "proposed_definition" and value is not None:
            value = _definition_dict(value)
        setattr(row, key, value)
    if fields.get("status") in _RESOLVED and row.resolved_at is None:
        row.resolved_at = _now()


def create_revision(workflow_name: str, instruction: str = "", origin: str = "editor",
                    focus_step_ids: Optional[Iterable[str]] = None, **fields: Any) -> Dict[str, Any]:
    db = _session()
    try:
        row = WorkflowRevisionRecord(workflow_name=workflow_name, instruction=instruction or "", origin=origin,
                                     focus_step_ids=list(focus_step_ids or []), status="proposed")
        _assign(row, fields)
        db.add(row)
        db.commit()
        db.refresh(row)
        return revision_to_dict(row)
    finally:
        db.close()


def update_revision(revision_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    db = _session()
    try:
        row = db.get(WorkflowRevisionRecord, revision_id)
        if row is None:
            return None
        _assign(row, fields)
        db.commit()
        db.refresh(row)
        return revision_to_dict(row)
    finally:
        db.close()


def get_revision(revision_id: str) -> Optional[Dict[str, Any]]:
    db = _session()
    try:
        row = db.get(WorkflowRevisionRecord, revision_id)
        return revision_to_dict(row) if row is not None else None
    finally:
        db.close()


def list_revisions(workflow_name: str, limit: int = 50, with_definition: bool = False) -> List[Dict[str, Any]]:
    db = _session()
    try:
        rows = (db.query(WorkflowRevisionRecord).filter(WorkflowRevisionRecord.workflow_name == workflow_name)
                .order_by(WorkflowRevisionRecord.created_at.desc()).limit(limit).all())
        return [revision_to_dict(r, with_definition) for r in reversed(rows)]
    finally:
        db.close()


def supersede_open(workflow_name: str, except_id: Optional[str] = None) -> int:
    db = _session()
    try:
        q = db.query(WorkflowRevisionRecord).filter(WorkflowRevisionRecord.workflow_name == workflow_name,
                                                    WorkflowRevisionRecord.status.in_(list(OPEN_STATUSES)))
        if except_id:
            q = q.filter(WorkflowRevisionRecord.id != except_id)
        n = 0
        for row in q.all():
            _assign(row, {"status": "superseded"})
            n += 1
        db.commit()
        return n
    finally:
        db.close()


# --------------------------------------------------------------------------- versions
def _version_dict(row: WorkflowVersionRecord, with_definition: bool) -> Dict[str, Any]:
    out = {"version_no": row.version_no, "workflow_name": row.workflow_name, "semantic_hash": row.semantic_hash,
           "source": row.source, "label": row.label or "", "revision_id": row.revision_id,
           "step_count": row.step_count or 0, "created_at": _iso(row.created_at)}
    if with_definition:
        try:
            out["definition"] = json.loads(row.definition_json)
        except ValueError:
            out["definition"] = None
    return out


def _latest(db: Any, workflow_name: str) -> Optional[WorkflowVersionRecord]:
    return (db.query(WorkflowVersionRecord).filter(WorkflowVersionRecord.workflow_name == workflow_name)
            .order_by(WorkflowVersionRecord.version_no.desc()).first())


def record_version(workflow_name: str, definition: Any, source: str = "builder", label: str = "",
                   revision_id: Optional[str] = None) -> int:
    data = _definition_dict(definition)
    digest = _hash(definition)
    db = _session()
    try:
        latest = _latest(db, workflow_name)
        if latest is not None and latest.semantic_hash == digest:
            return latest.version_no
        number = (latest.version_no if latest else 0) + 1
        db.add(WorkflowVersionRecord(workflow_name=workflow_name, version_no=number,
                                     definition_json=json.dumps(data, default=str), semantic_hash=digest,
                                     source=source, label=(label or "")[:500], revision_id=revision_id,
                                     step_count=len(data.get("steps") or [])))
        db.commit()
        keep = max(1, int(getattr(settings, "WORKFLOW_MAX_VERSIONS", 50) or 50))
        old = (db.query(WorkflowVersionRecord).filter(WorkflowVersionRecord.workflow_name == workflow_name)
               .order_by(WorkflowVersionRecord.version_no.desc()).offset(keep).all())
        for row in old:
            db.delete(row)
        if old:
            db.commit()
        return number
    finally:
        db.close()


def ensure_baseline(workflow_name: str, definition: Any) -> Optional[int]:
    db = _session()
    try:
        if _latest(db, workflow_name) is not None:
            return None
    finally:
        db.close()
    source = getattr(definition, "source", None) or _definition_dict(definition).get("source")
    planned = getattr(source, "value", source) == "planner"
    return record_version(workflow_name, definition, source="baseline", label="Planned" if planned else "Original")


def list_versions(workflow_name: str) -> List[Dict[str, Any]]:
    db = _session()
    try:
        rows = (db.query(WorkflowVersionRecord).filter(WorkflowVersionRecord.workflow_name == workflow_name)
                .order_by(WorkflowVersionRecord.version_no.desc()).all())
        return [_version_dict(r, False) for r in rows]
    finally:
        db.close()


def get_version(workflow_name: str, version_no: int) -> Optional[Dict[str, Any]]:
    db = _session()
    try:
        row = (db.query(WorkflowVersionRecord).filter(WorkflowVersionRecord.workflow_name == workflow_name,
                                                      WorkflowVersionRecord.version_no == int(version_no)).first())
        return _version_dict(row, True) if row is not None else None
    finally:
        db.close()


def forget_workflow(workflow_name: str) -> None:
    """Delete a workflow's revisions and versions; never raises."""
    try:
        db = _session()
        try:
            db.query(WorkflowRevisionRecord).filter(WorkflowRevisionRecord.workflow_name == workflow_name).delete(
                synchronize_session=False)
            db.query(WorkflowVersionRecord).filter(WorkflowVersionRecord.workflow_name == workflow_name).delete(
                synchronize_session=False)
            db.commit()
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not forget the history of %s: %s", workflow_name, exc)
