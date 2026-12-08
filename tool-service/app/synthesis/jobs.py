"""Asynchronous, de-duplicated, observable synthesis jobs.

Jobs exist because an HTTP request cannot be held open for a build: the
backend's 180 s timeout used to fire while the service carried on, so the tool
appeared after the workflow had already recorded "synthesis failed".

Identical specs share one in-flight job (per process), progress events are
kept in memory (the last 300 are persisted at the end), and jobs interrupted
by a restart are marked `interrupted` at start-up.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from app.config import settings
from app.models import SynthesisJob
from app.synthesis.spec import SynthesisSpec

logger = logging.getLogger(__name__)

TERMINAL = ("approved", "pending_approval", "failed", "spec_invalid", "interrupted")
_PRUNE_AFTER_SECONDS = 3600
_PERSISTED_EVENTS = 300


def _default_runner(*args: Any, **kwargs: Any) -> dict[str, Any]:
    from app.synthesis.pipeline import run_synthesis

    return run_synthesis(*args, **kwargs)


@dataclass
class _Job:
    id: str
    spec_hash: str
    name: str
    purpose: str
    status: str = "queued"
    events: list[dict[str, Any]] = field(default_factory=list)
    result: Optional[dict[str, Any]] = None
    done: threading.Event = field(default_factory=threading.Event)
    created: float = field(default_factory=time.time)

    def view(self) -> dict[str, Any]:
        return {
            "job_id": self.id,
            "status": self.status,
            "name": self.name,
            "purpose": self.purpose,
            "spec_hash": self.spec_hash,
            "result": self.result,
            "events": list(self.events),
            "done": self.done.is_set(),
        }


class JobManager:
    def __init__(self, session_factory: Callable[[], Any], runner: Callable[..., dict[str, Any]] = _default_runner,
                 workers: Optional[int] = None):
        self.session_factory = session_factory
        self.runner = runner
        self._pool = ThreadPoolExecutor(max_workers=max(1, int(workers or settings.SYNTHESIS_WORKERS)),
                                        thread_name_prefix="synth")
        self._lock = threading.RLock()
        self._jobs: dict[str, _Job] = {}
        self._inflight: dict[str, str] = {}  # spec_hash → job id

    # ── lifecycle ──

    def recover(self) -> int:
        """Mark jobs a restart interrupted. Returns how many were marked."""
        db = self.session_factory()
        try:
            rows = db.query(SynthesisJob).filter(SynthesisJob.status.in_(("queued", "running"))).all()
            for row in rows:
                row.status = "interrupted"
                row.result_json = json.dumps({
                    "status": "interrupted",
                    "tool_name": row.name,
                    "purpose": row.purpose,
                    "message": "The service restarted while this job was running; submit it again.",
                })
            db.commit()
            return len(rows)
        finally:
            db.close()

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    # ── submission ──

    def _prune(self) -> None:
        cutoff = time.time() - _PRUNE_AFTER_SECONDS
        for jid in [j.id for j in self._jobs.values() if j.done.is_set() and j.created < cutoff]:
            self._jobs.pop(jid, None)

    def submit(self, spec: SynthesisSpec) -> tuple[str, bool]:
        """Returns (job_id, joined) — joined is True when an identical job was already running."""
        spec_hash = spec.content_hash()
        with self._lock:
            self._prune()
            existing = self._inflight.get(spec_hash)
            if existing and existing in self._jobs and not self._jobs[existing].done.is_set():
                return existing, True
            job = _Job(id=uuid.uuid4().hex, spec_hash=spec_hash, name=spec.name, purpose=spec.purpose)
            self._jobs[job.id] = job
            self._inflight[spec_hash] = job.id
        db = self.session_factory()
        try:
            db.add(SynthesisJob(id=job.id, spec_hash=spec_hash, name=spec.name, purpose=spec.purpose,
                                status="queued", spec_json=json.dumps(spec.to_dict(), default=str)))
            db.commit()
        except Exception:  # noqa: BLE001 — memory is authoritative
            logger.exception("could not persist synthesis job %s", job.id)
        finally:
            db.close()
        self._emit(job, "queued", "queued")
        self._pool.submit(self._run, job, spec)
        return job.id, False

    def _run(self, job: _Job, spec: SynthesisSpec) -> None:
        self._set_status(job, "running")
        try:
            result = self.runner(spec, self.session_factory,
                                 emit=lambda stage, msg, data=None: self._emit(job, stage, msg, data),
                                 job_id=job.id)
        except Exception as e:  # noqa: BLE001
            logger.exception("synthesis job %s crashed", job.id)
            result = {"status": "failed", "tool_name": spec.name, "purpose": spec.purpose,
                      "message": f"job crashed: {type(e).__name__}: {e}", "fault": "harness"}
        status = result.get("status") if result.get("status") in TERMINAL else "failed"
        job.result = result
        self._emit(job, "done", result.get("message") or status, {"status": status})
        self._set_status(job, status, result=result, events=job.events[-_PERSISTED_EVENTS:])
        with self._lock:
            if self._inflight.get(job.spec_hash) == job.id:
                self._inflight.pop(job.spec_hash, None)
        job.done.set()

    def _emit(self, job: _Job, stage: str, message: str, data: Optional[dict] = None) -> None:
        with self._lock:
            event = {"seq": len(job.events) + 1, "ts": time.time(), "stage": stage, "message": message}
            if data:
                event["data"] = data
            job.events.append(event)

    def _set_status(self, job: _Job, status: str, result: Optional[dict] = None,
                    events: Optional[list] = None) -> None:
        job.status = status
        db = self.session_factory()
        try:
            row = db.get(SynthesisJob, job.id)
            if row is not None:
                row.status = status
                if result is not None:
                    row.result_json = json.dumps(result, default=str)
                if events is not None:
                    row.events_json = json.dumps(events, default=str)
                db.commit()
        except Exception:  # noqa: BLE001 — the in-memory job is authoritative
            logger.exception("could not persist status of synthesis job %s", job.id)
        finally:
            db.close()

    # ── reading ──

    def get(self, job_id: str) -> Optional[dict[str, Any]]:
        job = self._jobs.get(job_id)
        if job is not None:
            return job.view()
        db = self.session_factory()
        try:
            row = db.get(SynthesisJob, job_id)
            if row is None:
                return None
            return {
                "job_id": row.id,
                "status": row.status,
                "name": row.name,
                "purpose": row.purpose,
                "spec_hash": row.spec_hash,
                "result": json.loads(row.result_json) if row.result_json else None,
                "events": json.loads(row.events_json) if row.events_json else [],
                "done": row.status in TERMINAL,
            }
        finally:
            db.close()

    def events(self, job_id: str, since: int = 0) -> tuple[list[dict[str, Any]], bool]:
        job = self._jobs.get(job_id)
        if job is not None:
            with self._lock:
                return [e for e in job.events if e["seq"] > since], job.done.is_set()
        view = self.get(job_id)
        if view is None:
            return [], True
        return [e for e in view["events"] if e.get("seq", 0) > since], bool(view["done"])

    def wait(self, job_id: str, timeout: float) -> Optional[dict[str, Any]]:
        job = self._jobs.get(job_id)
        if job is not None:
            job.done.wait(timeout)
        return self.get(job_id)


_manager: Optional[JobManager] = None
_manager_lock = threading.Lock()


def get_manager() -> JobManager:
    global _manager
    with _manager_lock:
        if _manager is None:
            from app.database import SessionLocal

            _manager = JobManager(SessionLocal)
        return _manager


def set_manager(manager: Optional[JobManager]) -> None:
    """For tests."""
    global _manager
    with _manager_lock:
        _manager = manager
