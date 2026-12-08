"""Owns background runs for the lifetime of the process.

A ``LiveRun`` is both the pipeline's event sink (``put_nowait``/``emit``) and a replayable
stream. It supports user decisions with deadlines, per-workspace admission slots with a
FIFO queue, live and persisted progress, cancellation, reports and SSE streaming with
replay after a given sequence number. It implements the progress-op interface
(``emit``, ``finished``, ``next_step``, ``meter``) so ``progress`` reports feed runs too.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Set

from app.config import settings
from app.runs import store

logger = logging.getLogger(__name__)

_FLUSH_INTERVAL_S = 0.75
_RETAIN_FINISHED_S = 600
_KEEPALIVE_S = 15
_MAX_LOGS = 300

DECISION_TIMEOUT_S = 6 * 3600
DECISION_EXTEND_S = 300
DECISION_MAX_WAIT_S = 6 * 3600


def decision_timeout() -> int:
    value = int(getattr(settings, "RUN_DECISION_TIMEOUT_SECONDS", 120) or 0)
    return value if value > 0 else DECISION_TIMEOUT_S


def frame(seq: int, event: str, data: Any) -> str:
    payload = data if isinstance(data, str) else json.dumps(data, default=str)
    lines = "\n".join(f"data: {line}" for line in payload.split("\n"))
    return f"id: {seq}\nevent: {event}\n{lines}\n\n"


def _coalesce(batch: List[List[Any]]) -> List[List[Any]]:
    """Merge consecutive text chunks, stored under the seq of the last chunk."""
    out: List[List[Any]] = []
    for item in batch:
        seq, event, data = item[0], item[1], item[2]
        if (event == "text_chunk" and out and out[-1][1] == "text_chunk"
                and isinstance(data, dict) and isinstance(out[-1][2], dict)):
            prev = out[-1]
            merged = dict(prev[2])
            merged["content"] = str(prev[2].get("content") or "") + str(data.get("content") or "")
            out[-1] = [seq, event, merged] + list(item[3:])
            continue
        out.append(list(item))
    return out


def _iso_now() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z"


@dataclass
class RunOutcome:
    status: str = "completed"  # completed | failed
    result: Any = None
    error: Optional[str] = None


@dataclass
class LiveRun:
    id: str
    kind: str
    title: str = ""
    request: Any = None
    workspace_id: Optional[str] = None
    status: str = "running"
    result: Any = None
    error: Optional[str] = None
    created_at: str = field(default_factory=_iso_now)
    started: float = field(default_factory=time.monotonic)
    ended_at: Optional[float] = None
    events: List[Dict[str, Any]] = field(default_factory=list)
    subscribers: List[asyncio.Queue] = field(default_factory=list)
    last_payloads: Dict[str, Any] = field(default_factory=dict)
    task: Optional[asyncio.Task] = None
    _pending: List[List[Any]] = field(default_factory=list)
    _flushed_seq: int = 0
    _decisions: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    _logs: int = 0
    _steps: int = 0
    _visible: List[str] = field(default_factory=list)
    _done: Set[str] = field(default_factory=set)
    _label: str = ""
    _note: str = ""
    _sub: float = 0.0
    meter: Any = None

    def __post_init__(self) -> None:
        if self.meter is None:
            try:
                from app.progress.tracker import Meter

                self.meter = Meter()
            except Exception:  # noqa: BLE001
                self.meter = None

    # ------------------------------------------------------------------ sink
    @property
    def finished(self) -> bool:
        return self.status != "running"

    def put_nowait(self, sse: Any) -> None:
        event = getattr(sse, "event", None)
        if event is None and isinstance(sse, dict):
            self.emit(sse.get("event", "message"), sse.get("data"))
            return
        self.emit(event or "message", getattr(sse, "data", None))

    def emit(self, event: str, data: Any = None) -> int:
        if self.finished and event != "run_end":
            return 0
        if event == "log":
            if self._logs >= _MAX_LOGS:
                return 0
            self._logs += 1
        seq = len(self.events) + 1
        at = int(time.time() * 1000)
        item = {"seq": seq, "event": event, "data": data, "at": at}
        self.events.append(item)
        self._pending.append([seq, event, data, at])
        self.last_payloads[event] = data
        try:
            self._track(event, data)
        except Exception:  # noqa: BLE001
            pass
        for q in list(self.subscribers):
            try:
                q.put_nowait(item)
            except Exception:  # noqa: BLE001
                pass
        return seq

    def next_step(self) -> int:
        self._steps += 1
        return self._steps

    def saw(self, event: str) -> bool:
        return event in self.last_payloads

    def payload(self, event: str) -> Any:
        return self.last_payloads.get(event)

    # ------------------------------------------------------------------ decisions
    async def ask(self, kind: str, question: Dict[str, Any], options: List[str], default: str,
                  timeout: Optional[float] = None) -> Dict[str, Any]:
        decision_id = uuid.uuid4().hex[:12]
        timeout = float(timeout if timeout is not None else decision_timeout())
        now = time.time()
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        entry = {"id": decision_id, "kind": kind, "options": list(options), "default": default, "future": fut,
                 "deadline": now + timeout, "latest": now + DECISION_MAX_WAIT_S}
        self._decisions[decision_id] = entry
        self.emit("decision_required", {"id": decision_id, "kind": kind, "options": list(options), "default": default,
                                        "recommended": default, "deadline": int(entry["deadline"] * 1000),
                                        "timeout_s": int(timeout), **(question or {})})
        title = (question or {}).get("title") or (question or {}).get("question") or kind
        self._note = f"Waiting for your decision: {title}"
        self.emit("status", {"message": self._note})
        by = "user"
        try:
            while True:
                remaining = entry["deadline"] - time.time()
                if remaining <= 0:
                    by = "timeout"
                    answer = {"choice": default}
                    break
                try:
                    answer = await asyncio.wait_for(asyncio.shield(fut), timeout=min(5.0, remaining))
                    break
                except asyncio.TimeoutError:
                    continue
        finally:
            self._decisions.pop(decision_id, None)
            self._note = ""
        self.emit("decision_made", {"id": decision_id, "kind": kind, "by": by, **answer})
        return {"by": by, **answer}

    def extend(self, decision_id: str, seconds: Optional[float] = None) -> Dict[str, Any]:
        entry = self._decisions.get(decision_id)
        if entry is None:
            raise LookupError("This question is no longer waiting for an answer.")
        seconds = max(30.0, min(float(seconds or DECISION_EXTEND_S), 3600.0))
        entry["deadline"] = min(max(entry["deadline"], time.time()) + seconds, entry["latest"])
        data = {"id": decision_id, "deadline": int(entry["deadline"] * 1000),
                "timeout_s": int(max(0, entry["deadline"] - time.time()))}
        self.emit("decision_extended", data)
        return data

    def answer(self, decision_id: str, choice: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        entry = self._decisions.get(decision_id)
        if entry is None or entry["future"].done():
            raise LookupError("This question is no longer waiting for an answer.")
        if choice not in entry["options"]:
            raise ValueError(f"'{choice}' is not one of: {', '.join(entry['options'])}")
        entry["future"].set_result({"choice": choice, **({"data": data} if data else {})})
        return {"id": decision_id, "choice": choice}

    def pending_decisions(self) -> List[str]:
        return list(self._decisions)

    # ------------------------------------------------------------------ progress
    def _track(self, event: str, data: Any) -> None:
        if not isinstance(data, dict):
            return
        if event == "pipeline":
            names: List[str] = []

            def walk(entries: List[Dict[str, Any]]) -> None:
                for e in entries or []:
                    if e.get("stage"):
                        walk(e.get("children") or [])
                    elif not e.get("hidden"):
                        names.append(e.get("name"))

            walk(data.get("layers") or [])
            for n in names:
                if n not in self._visible:
                    self._visible.append(n)
        elif event == "layer":
            name, state = data.get("name"), data.get("state")
            if state == "active":
                self._label = data.get("label") or str(name or "").replace("_", " ").capitalize()
                self._sub = 0.0
                self._done.discard(name)
            elif state in ("completed", "skipped", "failed"):
                self._done.add(name)
                self._sub = 0.0
        elif event == "status":
            msg = data.get("message") or data.get("text")
            if msg:
                self._note = str(msg)[:500]
        elif event == "stage":
            frac = data.get("fraction")
            if isinstance(frac, (int, float)):
                self._sub = max(0.0, min(1.0, float(frac)))
            if data.get("label"):
                self._note = str(data["label"])[:500]

    def progress(self) -> Dict[str, Any]:
        total = len(self._visible)
        done = len([n for n in self._visible if n in self._done])
        if self.status == "completed":
            fraction = 1.0
        elif total:
            fraction = min((done + self._sub) / total, 0.99)
        else:
            fraction = min(self._sub, 0.99)
        return {"total": total, "done": done, "fraction": round(fraction, 4), "label": self._label,
                "note": self._note}

    def snapshot(self) -> Dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "title": self.title, "status": self.status,
                "request": self.request, "result": self.result, "error": self.error, "progress": self.progress(),
                "last_seq": len(self.events), "created_at": self.created_at, "updated_at": _iso_now(),
                "finished_at": _iso_now() if self.finished else None, "live": True,
                "pending_decisions": self.pending_decisions()}

    async def flush(self, final: bool = False) -> None:
        batch, self._pending = self._pending, []
        if not batch and not final:
            return
        prog = self.progress()
        fields: Dict[str, Any] = {"layers_total": prog["total"], "layers_done": prog["done"],
                                  "current_label": prog["label"][:500], "note": prog["note"],
                                  "last_seq": len(self.events)}
        if final:
            fields.update({"status": self.status, "result": self.result, "error": self.error,
                           "finished_at": datetime.now(timezone.utc)})
        try:
            await asyncio.to_thread(store.write_batch, self.id, _coalesce(batch), fields)
        except Exception as exc:  # noqa: BLE001 - persistence never stops a run
            logger.warning("Run %s flush failed: %s", self.id, exc)

    async def _flush_loop(self) -> None:
        try:
            while not self.finished:
                await asyncio.sleep(_FLUSH_INTERVAL_S)
                await self.flush()
        except asyncio.CancelledError:
            pass


Runner = Callable[[LiveRun], Awaitable[RunOutcome]]


class RunManager:
    def __init__(self) -> None:
        self._runs: Dict[str, LiveRun] = {}
        self._waiting: Dict[str, List[str]] = {}
        self._shutting_down = False

    # ------------------------------------------------------------------ admission
    async def _slot(self, run: LiveRun) -> Any:
        from app.core.runtime import key_gate

        key = run.workspace_id or "default"
        gate = key_gate("run", int(getattr(settings, "RUN_CONCURRENCY", 4) or 4), key_id=key)
        line = self._waiting.setdefault(key, [])
        line.append(run.id)
        try:
            announced: Optional[int] = None
            while True:
                ahead = line.index(run.id)
                if ahead == 0 and not gate.locked():
                    await gate.acquire()
                    break
                if ahead != announced:
                    announced = ahead
                    msg = (f"Waiting for a free slot — {ahead} ahead of you" if ahead
                           else "Waiting for a free slot — you're next")
                    run.emit("status", {"message": msg})
                if ahead == 0:
                    await gate.acquire()
                    break
                await asyncio.sleep(0.5)
        finally:
            if run.id in line:
                line.remove(run.id)
        run.emit("status", {"message": "Starting"})
        return gate

    # ------------------------------------------------------------------ start
    async def start(self, kind: str, title: str, request: Any, runner: Runner) -> Dict[str, Any]:
        from app.auth.context import current_workspace_id

        run_id = uuid.uuid4().hex
        run = LiveRun(id=run_id, kind=kind, title=(title or "")[:500], request=request,
                      workspace_id=current_workspace_id())
        await asyncio.to_thread(store.create_run, run_id, kind, run.title, request)
        self._runs[run_id] = run
        run.task = asyncio.create_task(self._drive(run, runner), name=f"run:{kind}:{run_id}")
        return run.snapshot()

    async def _drive(self, run: LiveRun, runner: Runner) -> None:
        from app import progress
        from app.observability import tracing

        try:
            progress.tracker.bind(run)
        except Exception:  # noqa: BLE001
            pass
        span_cm = None
        try:
            span_cm = tracing._span(f"run {run.kind}", "run", attrs={"app.run.id": run.id, "app.run.kind": run.kind,
                                                                     "app.run.title": run.title},
                                    root=True, link_current=True)
            span = span_cm.__enter__()
        except Exception:  # noqa: BLE001
            span_cm, span = None, None
        try:
            await self._drive_run(run, runner)
        finally:
            if span is not None and run.status in ("failed", "interrupted"):
                try:
                    tracing.mark_error(span, run.error or run.status)
                except Exception:  # noqa: BLE001
                    pass
            if span_cm is not None:
                try:
                    span_cm.__exit__(None, None, None)
                except Exception:  # noqa: BLE001
                    pass
            try:
                await asyncio.to_thread(tracing.flush)
            except Exception:  # noqa: BLE001
                pass

    async def _drive_run(self, run: LiveRun, runner: Runner) -> None:
        flusher = asyncio.create_task(run._flush_loop())
        gate = None
        t0 = time.monotonic()
        try:
            gate = await self._slot(run)
            outcome = await runner(run)
            if not isinstance(outcome, RunOutcome):
                outcome = RunOutcome(result=outcome)
            run.status = outcome.status if outcome.status in ("completed", "failed", "cancelled") else "completed"
            run.result, run.error = outcome.result, outcome.error
        except asyncio.CancelledError:
            if self._shutting_down:
                run.status, run.error = "interrupted", store.INTERRUPTED_MESSAGE
            else:
                run.status, run.error = "cancelled", "Stopped before it finished."
        except Exception as exc:  # noqa: BLE001
            logger.exception("Run %s (%s) failed", run.id, run.kind)
            run.status, run.error = "failed", str(exc) or type(exc).__name__
            run.emit("error", {"message": run.error})
        finally:
            if gate is not None:
                gate.release()
            run.ended_at = time.monotonic()
            status = run.status
            run.status = "running"  # let run_end through emit's guard
            run.emit("run_end", {"status": status, "result": run.result, "error": run.error,
                                 "ms": int((time.monotonic() - t0) * 1000)})
            run.status = status
            for q in list(run.subscribers):
                try:
                    q.put_nowait(None)
                except Exception:  # noqa: BLE001
                    pass
            flusher.cancel()
            try:
                await asyncio.shield(run.flush(final=True))
            except BaseException:  # noqa: BLE001
                pass
            try:
                asyncio.get_running_loop().call_later(_RETAIN_FINISHED_S, self._runs.pop, run.id, None)
            except RuntimeError:
                self._runs.pop(run.id, None)

    # ------------------------------------------------------------------ control
    def live(self, run_id: str) -> Optional[LiveRun]:
        return self._runs.get(run_id)

    def active(self) -> List[LiveRun]:
        return [r for r in self._runs.values() if not r.finished]

    def extend(self, run_id: str, decision_id: str, seconds: Optional[float] = None) -> Dict[str, Any]:
        run = self._runs.get(run_id)
        if run is None or run.finished:
            raise LookupError("This question is no longer waiting for an answer.")
        return run.extend(decision_id, seconds)

    def answer(self, run_id: str, decision_id: str, choice: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        run = self._runs.get(run_id)
        if run is None or run.finished:
            raise LookupError("This question is no longer waiting for an answer.")
        return run.answer(decision_id, choice, data)

    def cancel(self, run_id: str) -> bool:
        run = self._runs.get(run_id)
        if run is None or run.finished or run.task is None:
            return False
        run.task.cancel()
        return True

    async def shutdown(self) -> None:
        self._shutting_down = True
        tasks = [r.task for r in self._runs.values() if r.task is not None and not r.task.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # ------------------------------------------------------------------ reads
    async def get(self, run_id: str) -> Optional[Dict[str, Any]]:
        run = self._runs.get(run_id)
        if run is not None:
            return run.snapshot()
        return await asyncio.to_thread(store.get_run, run_id)

    async def report(self, run_id: str) -> Optional[Dict[str, Any]]:
        from app.runs.report import build_report

        run = self._runs.get(run_id)
        if run is not None:
            return build_report(run.snapshot(), [dict(e) for e in run.events])
        summary = await asyncio.to_thread(store.get_run, run_id)
        if summary is None:
            return None
        events = await asyncio.to_thread(store.events_with_times, run_id)
        return build_report(summary, events)

    async def list_runs(self, status: Optional[str] = None, kind: Optional[str] = None,
                        limit: int = 50) -> List[Dict[str, Any]]:
        rows = await asyncio.to_thread(store.list_runs, status, kind, limit)
        out = []
        for row in rows:
            run = self._runs.get(row["id"])
            out.append(run.snapshot() if run is not None else row)
        return out

    async def stream(self, run_id: str, after: int = 0) -> AsyncIterator[str]:
        run = self._runs.get(run_id)
        if run is not None:
            queue: asyncio.Queue = asyncio.Queue()
            run.subscribers.append(queue)
            try:
                last = after
                for item in list(run.events):
                    if item["seq"] > last:
                        last = item["seq"]
                        yield frame(item["seq"], item["event"], item["data"])
                if run.finished and run.events and run.events[-1]["event"] == "run_end":
                    return
                while True:
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=_KEEPALIVE_S)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    if item is None:
                        return
                    if item["seq"] <= last:
                        continue
                    last = item["seq"]
                    yield frame(item["seq"], item["event"], item["data"])
                    if item["event"] == "run_end":
                        return
            finally:
                if queue in run.subscribers:
                    run.subscribers.remove(queue)
            return

        summary = await asyncio.to_thread(store.get_run, run_id)
        if summary is None:
            yield frame(after + 1, "error", {"message": "That run was not found."})
            return
        events = await asyncio.to_thread(store.events_after, run_id, after)
        last = after
        saw_end = False
        for ev in events:
            last = ev["seq"]
            saw_end = saw_end or ev["event"] == "run_end"
            yield frame(ev["seq"], ev["event"], ev["data"])
        if not saw_end:
            status, error = summary["status"], summary.get("error")
            if status == "running":  # this process does not own it: it was interrupted
                status, error = "interrupted", store.INTERRUPTED_MESSAGE
            yield frame(last + 1, "run_end", {"status": status, "result": summary.get("result"), "error": error})


manager = RunManager()
