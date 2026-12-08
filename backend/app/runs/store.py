"""Synchronous persistence for background runs (the manager offloads every call to a thread).

Every function degrades to a no-op without a database; errors roll back and are logged.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence

from app.runs.models import PipelineRunEvent, PipelineRunRecord

logger = logging.getLogger(__name__)

INTERRUPTED_MESSAGE = "The server restarted while this was running."


def _session():
    try:
        from app.database import SessionLocal
    except Exception:  # noqa: BLE001
        return None
    return SessionLocal() if SessionLocal is not None else None


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.isoformat() + "Z"


def to_dict(row: PipelineRunRecord) -> Dict[str, Any]:
    total = row.layers_total or 0
    done = row.layers_done or 0
    fraction = 1.0 if row.status == "completed" else (min(done / total, 0.99) if total else 0.0)
    return {"id": row.id, "kind": row.kind, "title": row.title or "", "status": row.status,
            "request": row.request, "result": row.result, "error": row.error,
            "progress": {"total": total, "done": done, "fraction": fraction, "label": row.current_label or "",
                         "note": row.note or ""},
            "last_seq": row.last_seq or 0, "created_at": _iso(row.created_at), "updated_at": _iso(row.updated_at),
            "finished_at": _iso(row.finished_at)}


def create_run(run_id: str, kind: str, title: str, request: Any) -> Optional[Dict[str, Any]]:
    db = _session()
    if db is None:
        return None
    try:
        row = PipelineRunRecord(id=run_id, kind=kind, title=(title or "")[:500], status="running", request=request)
        db.add(row)
        db.commit()
        db.refresh(row)
        return to_dict(row)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("Could not store run %s: %s", run_id, exc)
        return None
    finally:
        db.close()


def write_batch(run_id: str, events: Sequence[Sequence[Any]], fields: Optional[Dict[str, Any]] = None) -> None:
    """Append ``(seq, event, data[, at_ms])`` rows and update the run's fields in one transaction."""
    db = _session()
    if db is None:
        return
    try:
        now_ms = int(time.time() * 1000)
        for item in events or []:
            seq, event, data = item[0], item[1], item[2]
            at = item[3] if len(item) > 3 and item[3] is not None else now_ms
            db.add(PipelineRunEvent(run_id=run_id, seq=int(seq), event=str(event), data=data, at=int(at)))
        if fields:
            row = db.get(PipelineRunRecord, run_id)
            if row is not None:
                for k, v in fields.items():
                    if hasattr(row, k):
                        setattr(row, k, v)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("Could not write events for run %s: %s", run_id, exc)
    finally:
        db.close()


def get_run(run_id: str) -> Optional[Dict[str, Any]]:
    db = _session()
    if db is None:
        return None
    try:
        row = db.get(PipelineRunRecord, run_id)
        return to_dict(row) if row is not None else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read run %s: %s", run_id, exc)
        return None
    finally:
        db.close()


def _csv(value: Optional[str]) -> List[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def list_runs(status: Optional[str] = None, kind: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    db = _session()
    if db is None:
        return []
    try:
        q = db.query(PipelineRunRecord)
        if _csv(status):
            q = q.filter(PipelineRunRecord.status.in_(_csv(status)))
        if _csv(kind):
            q = q.filter(PipelineRunRecord.kind.in_(_csv(kind)))
        rows = q.order_by(PipelineRunRecord.created_at.desc()).limit(max(1, min(int(limit or 50), 200))).all()
        return [to_dict(r) for r in rows]
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not list runs: %s", exc)
        return []
    finally:
        db.close()


def _events(run_id: str, after: int = 0) -> List[PipelineRunEvent]:
    db = _session()
    if db is None:
        return []
    try:
        rows = (db.query(PipelineRunEvent).filter(PipelineRunEvent.run_id == run_id, PipelineRunEvent.seq > after)
                .order_by(PipelineRunEvent.seq).all())
        db.expunge_all()
        return rows
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read events of run %s: %s", run_id, exc)
        return []
    finally:
        db.close()


def events_after(run_id: str, after: int = 0) -> List[Dict[str, Any]]:
    return [{"seq": r.seq, "event": r.event, "data": r.data} for r in _events(run_id, after)]


def events_with_times(run_id: str) -> List[Dict[str, Any]]:
    return [{"seq": r.seq, "event": r.event, "data": r.data, "at": r.at} for r in _events(run_id, 0)]


def ensure_schema() -> None:
    """Older databases lack ``pipeline_run_events.at``."""
    try:
        from sqlalchemy import inspect, text

        from app.database import engine
    except Exception:  # noqa: BLE001
        return
    try:
        cols = {c["name"] for c in inspect(engine).get_columns("pipeline_run_events")}
        if cols and "at" not in cols:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE pipeline_run_events ADD COLUMN at BIGINT"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not upgrade the run events table: %s", exc)


def mark_interrupted() -> int:
    from app.auth.context import unscoped

    db = _session()
    if db is None:
        return 0
    try:
        with unscoped():
            rows = db.query(PipelineRunRecord).filter(PipelineRunRecord.status == "running").all()
            now = datetime.now(timezone.utc)
            for row in rows:
                row.status = "interrupted"
                row.error = INTERRUPTED_MESSAGE
                row.finished_at = now
            db.commit()
            return len(rows)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("Could not close out interrupted runs: %s", exc)
        return 0
    finally:
        db.close()


def prune(keep_runs: int = 200) -> int:
    from app.auth.context import unscoped

    db = _session()
    if db is None:
        return 0
    try:
        with unscoped():
            ids = [r.id for r in db.query(PipelineRunRecord.id).order_by(PipelineRunRecord.created_at.desc())
                   .offset(keep_runs).all()]
            if ids:
                db.query(PipelineRunEvent).filter(PipelineRunEvent.run_id.in_(ids)).delete(synchronize_session=False)
                db.query(PipelineRunRecord).filter(PipelineRunRecord.id.in_(ids)).delete(synchronize_session=False)
                db.commit()
            return len(ids)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("Could not prune runs: %s", exc)
        return 0
    finally:
        db.close()


def stored_ids(ids: Iterable[str]) -> List[str]:
    db = _session()
    if db is None:
        return []
    try:
        return [r.id for r in db.query(PipelineRunRecord.id).filter(PipelineRunRecord.id.in_(list(ids))).all()]
    finally:
        db.close()
