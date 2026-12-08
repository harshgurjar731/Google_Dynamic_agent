"""Persist local DAG-engine executions beyond the process that ran them.

Without it, a restart loses finished runs and leaves running ones spinning forever,
with their human reviews stuck in pending. History never breaks the run itself:
errors are logged. Interrupting runs is done unscoped, because start-up and shutdown
have no workspace.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import Column, DateTime, String, Text

from app.database import Base, SessionLocal
from app.services.workflow_engine.models import WorkflowRun, WorkflowStatus

logger = logging.getLogger(__name__)

_MAX_PAYLOAD = 2_000_000
_OPEN = (WorkflowStatus.PENDING.value, WorkflowStatus.RUNNING.value)
_RESTART_ERROR = "The server restarted while this run was in progress. Start it again."


def _naive(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class LocalExecution(Base):
    __tablename__ = "local_executions"

    workspace_id = Column(String, index=True, nullable=True)
    execution_id = Column(String, primary_key=True)
    workflow_name = Column(String, index=True)
    status = Column(String, index=True)
    start_time = Column(DateTime, index=True)
    end_time = Column(DateTime, nullable=True)
    payload = Column(Text)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


def _status(run: WorkflowRun) -> str:
    return run.status.value if isinstance(run.status, WorkflowStatus) else str(run.status)


def save(run: WorkflowRun) -> None:
    try:
        payload = run.model_dump_json()
        if len(payload) > _MAX_PAYLOAD:
            payload = run.model_copy(update={"step_results": []}).model_dump_json()
        db = SessionLocal()
        try:
            row = db.get(LocalExecution, run.execution_id)
            if row is None:
                row = LocalExecution(execution_id=run.execution_id)
                db.add(row)
            row.workflow_name = run.workflow_name
            row.status = _status(run)
            row.start_time = _naive(run.start_time)
            row.end_time = _naive(run.end_time)
            row.payload = payload
            row.updated_at = _now()
            db.commit()
        finally:
            db.close()
    except Exception:  # noqa: BLE001 - history never breaks a run
        logger.exception("Could not record execution %s", getattr(run, "execution_id", "?"))


async def record(run: WorkflowRun) -> None:
    snapshot = run.model_copy(deep=True)
    await asyncio.to_thread(save, snapshot)


def _parse(row: LocalExecution) -> Optional[WorkflowRun]:
    try:
        return WorkflowRun.model_validate_json(row.payload)
    except Exception:  # noqa: BLE001
        return None


def load(execution_id: str) -> Optional[WorkflowRun]:
    db = SessionLocal()
    try:
        row = db.get(LocalExecution, execution_id)
        return _parse(row) if row is not None else None
    finally:
        db.close()


def recent(workflow_name: Optional[str] = None, limit: int = 200) -> List[WorkflowRun]:
    db = SessionLocal()
    try:
        q = db.query(LocalExecution)
        if workflow_name:
            q = q.filter(LocalExecution.workflow_name == workflow_name)
        rows = q.order_by(LocalExecution.start_time.desc()).limit(limit).all()
        return [r for r in (_parse(row) for row in rows) if r is not None]
    finally:
        db.close()


def _close(run: WorkflowRun, message: str) -> WorkflowRun:
    result = run.result if isinstance(run.result, dict) else ({"output": run.result} if run.result is not None else {})
    result = {**result, "error": message, "interrupted": True}
    return run.model_copy(update={"status": WorkflowStatus.TERMINATED, "end_time": datetime.now(timezone.utc),
                                  "result": result})


def _expire_reviews(execution_ids: Iterable[str], comment: str) -> int:
    ids = list(execution_ids)
    if not ids:
        return 0
    from app.services.workflow_engine.reviews import HumanReview

    db = SessionLocal()
    try:
        rows = (db.query(HumanReview).filter(HumanReview.execution_id.in_(ids), HumanReview.status == "pending",
                                             HumanReview.engine.in_(["local", None])).all())
        for r in rows:
            r.status = "timed_out"
            r.comment = comment
            r.decided_at = _now()
        db.commit()
        return len(rows)
    finally:
        db.close()


def interrupt_orphans() -> Dict[str, int]:
    from app.auth.context import unscoped

    closed: List[str] = []
    with unscoped():
        db = SessionLocal()
        try:
            rows = db.query(LocalExecution).filter(LocalExecution.status.in_(_OPEN)).all()
            for row in rows:
                run = _parse(row)
                if run is not None:
                    run = _close(run, _RESTART_ERROR)
                    row.payload = run.model_dump_json()
                row.status = WorkflowStatus.TERMINATED.value
                row.end_time = _now()
                closed.append(row.execution_id)
            db.commit()
        finally:
            db.close()
        reviews = _expire_reviews(closed, "The run waiting for this review was stopped by a server restart.")
    if closed:
        logger.warning("Closed %d execution(s) interrupted by a restart", len(closed))
    return {"executions": len(closed), "reviews": reviews}


def interrupt_live(runs: Iterable[WorkflowRun], reason: str = "The server shut down while this run was in progress. "
                                                              "Start it again.") -> Dict[str, int]:
    from app.auth.context import unscoped

    ids: List[str] = []
    with unscoped():
        for run in runs:
            if _status(run) not in _OPEN:
                continue
            save(_close(run, reason))
            ids.append(run.execution_id)
        reviews = _expire_reviews(ids, "The run waiting for this review was stopped by a server shutdown.")
    return {"executions": len(ids), "reviews": reviews}
