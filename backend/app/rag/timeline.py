"""The processing timeline for ingestion and RAG queries.

Stages are nested ``rag_events`` rows (start, duration, status, metadata) recorded
through a context manager, with the trace and parent stage carried in context
variables, which propagate through ``asyncio.to_thread`` and tasks so chunk extraction
nests correctly. Sequence numbers come from when a row was opened, because children
finish before their parents. There is no trace table: summaries are derived from the
events. Recording is best effort and never fails the work it describes.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional

from app.rag.models import RagEvent

logger = logging.getLogger(__name__)

CURRENT_TRACE: ContextVar[Optional[str]] = ContextVar("rag_trace", default=None)
CURRENT_STAGE: ContextVar[Optional[str]] = ContextVar("rag_stage", default=None)
CURRENT_SCOPE: ContextVar[str] = ContextVar("rag_scope", default="ingest")
CURRENT_SUBJECT: ContextVar[Optional[str]] = ContextVar("rag_subject", default=None)

_META_MAX = 4000
_MESSAGE_MAX = 2000
_MAX_TRACES = 500
_PRUNE_BATCH = 100
_seq: Dict[str, int] = {}
_seq_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _next_seq(trace_id: str) -> int:
    with _seq_lock:
        if trace_id not in _seq and len(_seq) >= _MAX_TRACES:
            for old in list(_seq)[:_PRUNE_BATCH]:
                _seq.pop(old, None)
        _seq[trace_id] = _seq.get(trace_id, 0) + 1
        return _seq[trace_id]


# --------------------------------------------------------------------------- traces
def start(scope: str = "ingest", subject: Optional[str] = None) -> str:
    trace_id = secrets.token_hex(8)
    CURRENT_TRACE.set(trace_id)
    CURRENT_STAGE.set(None)
    CURRENT_SCOPE.set(scope)
    CURRENT_SUBJECT.set(subject)
    return trace_id


def adopt(trace_id: Optional[str], scope: str = "ingest", subject: Optional[str] = None) -> Optional[str]:
    """Continue an existing trace in another task."""
    if not trace_id:
        return None
    CURRENT_TRACE.set(trace_id)
    CURRENT_SCOPE.set(scope)
    CURRENT_SUBJECT.set(subject)
    return trace_id


def ensure(scope: str = "ingest", subject: Optional[str] = None) -> str:
    return CURRENT_TRACE.get() or start(scope, subject)


# --------------------------------------------------------------------------- persistence
def _meta_json(meta: Optional[Dict[str, Any]]) -> Optional[Any]:
    if not meta:
        return None
    try:
        text = json.dumps(meta, default=str, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        return None
    if len(text) > _META_MAX:
        return {"truncated": True, "preview": text[:_META_MAX - 100]}
    return json.loads(text)


def _open(trace_id: str, parent_id: Optional[str], name: str, meta: Optional[Dict[str, Any]],
          status: str = "running", message: str = "") -> Optional[int]:
    try:
        from app.database import SessionLocal

        if SessionLocal is None:
            return None
        db = SessionLocal()
        try:
            row = RagEvent(trace_id=trace_id, parent_id=parent_id, scope=CURRENT_SCOPE.get(),
                           subject=CURRENT_SUBJECT.get(), stage=name, status=status,
                           message=(message or "")[:_MESSAGE_MAX], meta=_meta_json(meta), seq=_next_seq(trace_id),
                           started_at=_now())
            if status != "running":
                row.ended_at, row.duration_ms = row.started_at, 0
            db.add(row)
            db.commit()
            return row.id
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Timeline open failed: %s", exc)
        return None


def _close(pk: Optional[int], status: str, message: str, meta: Optional[Dict[str, Any]]) -> None:
    if pk is None:
        return
    try:
        from app.database import SessionLocal

        db = SessionLocal()
        try:
            row = db.get(RagEvent, pk)
            if row is None:
                return
            ended = _now()
            started = row.started_at
            if started is not None and started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            row.status = status
            row.ended_at = ended
            row.duration_ms = int((ended - started).total_seconds() * 1000) if started else None
            if message:
                row.message = message[:_MESSAGE_MAX]
            if meta:
                merged = dict(row.meta or {}) if isinstance(row.meta, dict) else {}
                merged.update(meta)
                row.meta = _meta_json(merged)
            db.commit()
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Timeline close failed: %s", exc)


# --------------------------------------------------------------------------- stages
class Stage:
    """The handle a ``stage`` block yields."""

    def __init__(self, row_id: Optional[str] = None) -> None:
        self.id = row_id
        self.meta: Dict[str, Any] = {}
        self.message = ""
        self.skipped = False

    def set(self, **meta: Any) -> "Stage":
        self.meta.update(meta)
        return self

    def note(self, message: str) -> "Stage":
        self.message = str(message or "")
        return self

    def skip(self, message: str = "") -> "Stage":
        self.skipped = True
        if message:
            self.message = str(message)
        return self


@contextmanager
def stage(name: str, trace_id: Optional[str] = None, parent_id: Optional[str] = None,
          meta: Optional[Dict[str, Any]] = None) -> Iterator[Stage]:
    trace = trace_id or CURRENT_TRACE.get()
    if not trace:
        yield Stage()
        return
    parent = parent_id if parent_id is not None else CURRENT_STAGE.get()
    pk = _open(trace, parent, name, meta)
    row_id = str(pk) if pk is not None else f"x{secrets.token_hex(4)}"  # children point at the row's id
    handle = Stage(row_id)
    t_trace = CURRENT_TRACE.set(trace)
    t_stage = CURRENT_STAGE.set(row_id)
    try:
        yield handle
    except BaseException as exc:
        _close(pk, "failed", f"{type(exc).__name__}: {exc}", handle.meta)
        raise
    else:
        _close(pk, "skipped" if handle.skipped else "ok", handle.message, handle.meta)
    finally:
        CURRENT_STAGE.reset(t_stage)
        CURRENT_TRACE.reset(t_trace)


def event(name: str, status: str = "ok", message: str = "", meta: Optional[Dict[str, Any]] = None) -> None:
    trace = CURRENT_TRACE.get()
    if trace:
        _open(trace, CURRENT_STAGE.get(), name, meta, status=status, message=message)


# --------------------------------------------------------------------------- reads
def _event_dict(e: RagEvent) -> Dict[str, Any]:
    return {"id": e.id, "trace_id": e.trace_id, "parent_id": e.parent_id, "scope": e.scope, "subject": e.subject,
            "stage": e.stage, "status": e.status, "message": e.message or "", "meta": e.meta, "seq": e.seq,
            "started_at": e.started_at.isoformat() if e.started_at else None,
            "ended_at": e.ended_at.isoformat() if e.ended_at else None, "duration_ms": e.duration_ms}


def _db():
    from app.database import SessionLocal

    return SessionLocal() if SessionLocal is not None else None


def events_for(trace_id: str) -> List[Dict[str, Any]]:
    db = _db()
    if db is None:
        return []
    try:
        rows = db.query(RagEvent).filter(RagEvent.trace_id == trace_id).order_by(RagEvent.seq, RagEvent.id).all()
        return [_event_dict(r) for r in rows]
    finally:
        db.close()


def traces(subject: Optional[str] = None, scope: Optional[str] = None, limit: int = 25) -> List[Dict[str, Any]]:
    db = _db()
    if db is None:
        return []
    try:
        q = db.query(RagEvent)
        if subject:
            q = q.filter(RagEvent.subject == subject)
        if scope:
            q = q.filter(RagEvent.scope == scope)
        rows = q.order_by(RagEvent.id.desc()).limit(int(limit) * 40).all()
    finally:
        db.close()
    groups: Dict[str, List[RagEvent]] = {}
    for r in rows:
        groups.setdefault(r.trace_id, []).append(r)
    out: List[Dict[str, Any]] = []
    for trace_id, evs in groups.items():
        evs.sort(key=lambda e: (e.seq or 0, e.id))
        root = next((e for e in evs if not e.parent_id), evs[0])
        starts = [e.started_at for e in evs if e.started_at]
        ends = [e.ended_at for e in evs if e.ended_at]
        failed = sum(1 for e in evs if e.status == "failed")
        running = sum(1 for e in evs if e.status == "running")
        status = "failed" if failed else "running" if running else "ok"
        out.append({"trace_id": trace_id, "scope": root.scope, "subject": root.subject, "root": root.stage,
                    "stages": len(evs), "failed": failed, "running": running, "status": status,
                    "duration_ms": root.duration_ms,
                    "started_at": min(starts).isoformat() if starts else None,
                    "ended_at": max(ends).isoformat() if ends and not running else None})
    out.sort(key=lambda t: t["started_at"] or "", reverse=True)
    return out[:limit]


def prune(keep_traces: int = 200) -> int:
    db = _db()
    if db is None:
        return 0
    try:
        recent: List[str] = []
        for (tid,) in db.query(RagEvent.trace_id).order_by(RagEvent.id.desc()).all():
            if tid not in recent:
                recent.append(tid)
            if len(recent) >= keep_traces:
                break
        if len(recent) < keep_traces:
            return 0
        n = db.query(RagEvent).filter(RagEvent.trace_id.notin_(recent)).delete(synchronize_session=False)
        db.commit()
        return n
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.debug("Timeline prune failed: %s", exc)
        return 0
    finally:
        db.close()
