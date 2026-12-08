"""Human review steps, where a workflow waits for a person.

Reviews are rows in ``human_reviews``, so the inbox survives restarts. A decision
releases the local engine's in-process wait (engine ``local``), is sent as a
``review_decision`` signal to a Temporal-hosted execution (engine ``temporal``,
through ``executions.send_signal``), or is only recorded (engine ``monitor``,
human-on-the-loop). Temporal-hosted runs wait durably at workflow level with
``wait_condition``, so no activity is held open.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import Column, DateTime, Integer, String, Text

from app.database import Base, SessionLocal

logger = logging.getLogger(__name__)

DECISIONS = ("approve", "edit", "reject")
ENGINES = ("local", "temporal", "monitor")
_PAYLOAD_MAX = 200000
_STATUS_FOR = {"approve": "approved", "edit": "edited", "reject": "rejected"}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class HumanReview(Base):
    __tablename__ = "human_reviews"

    workspace_id = Column(String, index=True, nullable=True)
    id = Column(Integer, primary_key=True, index=True)
    execution_id = Column(String, index=True, nullable=False)
    workflow_name = Column(String, nullable=True)
    step_id = Column(String, nullable=False)
    engine = Column(String, default="local")
    status = Column(String, default="pending", index=True)
    title = Column(String, nullable=True)
    instructions = Column(Text, nullable=True)
    reviewer_role = Column(String, nullable=True)
    payload = Column(Text, nullable=True)
    editable = Column(Text, nullable=True)
    comment = Column(Text, nullable=True)
    edits = Column(Text, nullable=True)
    decided_by = Column(String, nullable=True)
    sla_seconds = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=_now)
    decided_at = Column(DateTime, nullable=True)


try:
    from app.auth import scoping

    scoping.register(HumanReview)
except Exception:  # pragma: no cover - auth not importable in a stripped deployment
    pass

_waiters: Dict[Tuple[str, str], asyncio.Event] = {}


def _loads(text: Optional[str], default: Any) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        return default


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.replace(tzinfo=timezone.utc).isoformat() if dt else None


def to_dict(row: HumanReview) -> Dict[str, Any]:
    return {
        "id": row.id, "execution_id": row.execution_id, "workflow_name": row.workflow_name, "step_id": row.step_id,
        "engine": row.engine or "local", "status": row.status, "title": row.title, "instructions": row.instructions,
        "reviewer_role": row.reviewer_role, "payload": _loads(row.payload, row.payload),
        "editable": _loads(row.editable, []), "comment": row.comment, "edits": _loads(row.edits, None),
        "decided_by": row.decided_by, "sla_seconds": row.sla_seconds,
        "created_at": _iso(row.created_at), "decided_at": _iso(row.decided_at),
    }


def _dump_payload(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, default=str)
    return text[:_PAYLOAD_MAX]


def open_review(execution_id: str, step_id: str, workflow_name: Optional[str] = None, payload: Any = None,
                title: Optional[str] = None, instructions: Optional[str] = None, reviewer_role: Optional[str] = None,
                editable: Optional[List[str]] = None, sla_seconds: Optional[int] = None,
                engine: str = "local") -> Dict[str, Any]:
    if engine not in ENGINES:
        raise ValueError(f"Unknown review engine '{engine}'")
    db = SessionLocal()
    try:
        row = (db.query(HumanReview)
               .filter(HumanReview.execution_id == execution_id, HumanReview.step_id == step_id,
                       HumanReview.status == "pending").first())
        if row is None:
            row = HumanReview(execution_id=execution_id, step_id=step_id, workflow_name=workflow_name,
                              engine=engine, status="pending", title=title or f"Review: {step_id}",
                              instructions=instructions, reviewer_role=reviewer_role,
                              payload=_dump_payload(payload), editable=json.dumps(list(editable or [])),
                              sla_seconds=sla_seconds)
            db.add(row)
            db.commit()
            db.refresh(row)
        return to_dict(row)
    finally:
        db.close()


def get(review_id: int) -> Optional[Dict[str, Any]]:
    db = SessionLocal()
    try:
        row = db.get(HumanReview, review_id)
        return to_dict(row) if row is not None else None
    finally:
        db.close()


def list_reviews(status: Optional[str] = "pending", execution_id: Optional[str] = None,
                 limit: int = 200) -> List[Dict[str, Any]]:
    db = SessionLocal()
    try:
        q = db.query(HumanReview)
        if status:
            q = q.filter(HumanReview.status == status)
        if execution_id:
            q = q.filter(HumanReview.execution_id == execution_id)
        rows = q.order_by(HumanReview.created_at.desc(), HumanReview.id.desc()).limit(limit).all()
        return [to_dict(r) for r in rows]
    finally:
        db.close()


def _settle(review_id: int, status: str, comment: Optional[str] = None, edits: Optional[Dict[str, Any]] = None,
            decided_by: Optional[str] = None) -> Dict[str, Any]:
    db = SessionLocal()
    try:
        row = db.get(HumanReview, review_id)
        if row is None:
            raise LookupError(f"Review {review_id} not found")
        if row.status != "pending":
            raise PermissionError(f"Review {review_id} is already {row.status}.")
        row.status = status
        row.comment = comment
        row.edits = json.dumps(edits) if edits else None
        row.decided_by = decided_by
        row.decided_at = _now()
        db.commit()
        db.refresh(row)
        return to_dict(row)
    finally:
        db.close()


async def decide(review_id: int, decision: str, comment: Optional[str] = None, edits: Optional[Dict[str, Any]] = None,
                 decided_by: Optional[str] = None) -> Dict[str, Any]:
    if decision not in DECISIONS:
        raise ValueError(f"Unknown decision '{decision}' (use approve, edit or reject)")
    current = get(review_id)
    if current is None:
        raise LookupError(f"Review {review_id} not found")
    if decision == "edit" and edits:
        allowed = current.get("editable") or []
        if allowed:
            bad = [k for k in edits if k not in allowed]
            if bad:
                raise ValueError(f"These fields may not be edited: {', '.join(bad)}")
    result = _settle(review_id, _STATUS_FOR[decision], comment, edits if decision == "edit" else None, decided_by)
    engine = result.get("engine") or "local"
    if engine == "monitor":
        return result
    if engine == "temporal":
        from app.services.workflow_engine import executions

        result["signal"] = await executions.send_signal(result["execution_id"], "review_decision", {
            "step_id": result["step_id"], "decision": decision, "comment": comment, "edits": edits or {},
            "decided_by": decided_by,
        })
        return result
    event = _waiters.get((result["execution_id"], result["step_id"]))
    if event is not None:
        event.set()
    return result


async def wait(execution_id: str, step_id: str, review_id: int, timeout_seconds: float) -> Dict[str, Any]:
    key = (execution_id, step_id)
    event = _waiters.get(key) or asyncio.Event()
    _waiters[key] = event
    try:
        current = get(review_id)
        if current and current["status"] != "pending":
            return current
        try:
            await asyncio.wait_for(event.wait(), timeout=max(1.0, float(timeout_seconds or 0)))
        except asyncio.TimeoutError:
            try:
                return _settle(review_id, "timed_out", "No decision within the SLA.")
            except PermissionError:
                pass  # decided at the last moment
        return get(review_id) or {}
    finally:
        _waiters.pop(key, None)


def mark_escalated(review_id: int) -> None:
    db = SessionLocal()
    try:
        row = db.get(HumanReview, review_id)
        if row is not None:
            row.status = "escalated"
            db.commit()
    finally:
        db.close()
