"""Progress plumbing: ``Op`` (one request's feed), ``OpRegistry`` (create, prune,
stream as SSE), a nested-range ``Meter`` so progress never goes backwards, the
context-variable binding and reporting functions, and log forwarding.

An op is created by whichever side arrives first, the request or the stream; most
quick actions never open a stream. Events may come from worker threads, hence the
lock and ``call_soon_threadsafe``. ``runs.manager.LiveRun`` implements the same
interface (``emit``, ``finished``, ``next_step``, ``meter``), so the same reporting
calls feed background runs.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional, Tuple

logger = logging.getLogger(__name__)

_OP_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_MAX_OPS = 500
_RETAIN_S = 120
_UNCLAIMED_S = 60
_MAX_EVENTS = 400
_MAX_LOGS = 150
_KEEPALIVE_S = 15
_CHATTER = ("log", "step")


class Meter:
    """Nested ranges: a range's value is the larger of its own report and the sum of
    its direct children's values. The reported value never decreases."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._own: Dict[Tuple[float, float], float] = {}
        self._best = 0.0

    def _value(self, lo: float, hi: float) -> float:
        own = self._own.get((lo, hi), 0.0) * (hi - lo)
        children = [(a, b) for (a, b) in self._own if lo <= a and b <= hi and (a, b) != (lo, hi)]
        direct = [c for c in children
                  if not any(o != c and o[0] <= c[0] and c[1] <= o[1] for o in children)]
        return max(own, sum(self._value(a, b) for a, b in direct))

    def measure(self, lo: float, hi: float, local: float) -> float:
        local = max(0.0, min(1.0, float(local)))
        with self._lock:
            key = (round(lo, 9), round(hi, 9))
            self._own[key] = max(self._own.get(key, 0.0), local)
            value = self._value(0.0, 1.0)
            self._best = max(self._best, min(1.0, value))
            return self._best


class Op:
    def __init__(self, op_id: str, label: str = "") -> None:
        self.id = op_id
        self.label = label
        self.created = time.time()
        self.started: Optional[float] = None
        self.ended: Optional[float] = None
        self.events: List[Dict[str, Any]] = []
        self.subscribers: List[Tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []
        self.lock = threading.Lock()
        self.logs = 0
        self.steps = 0
        self.meter = Meter()
        self._seq = 0

    @property
    def finished(self) -> bool:
        return self.ended is not None

    def next_step(self) -> int:
        with self.lock:
            self.steps += 1
            return self.steps

    def emit(self, event: str, data: Optional[Dict[str, Any]] = None) -> None:
        with self.lock:
            if self.ended is not None and event != "op_end":
                return
            if event in _CHATTER and len(self.events) >= _MAX_EVENTS:
                return
            if event == "log":
                if self.logs >= _MAX_LOGS:
                    return
                self.logs += 1
            self._seq += 1
            item = {"id": self._seq, "event": event, "data": data or {}, "at": time.time()}
            self.events.append(item)
            subs = list(self.subscribers)
        for loop, queue in subs:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, item)
            except RuntimeError:  # the watcher's loop is gone
                continue

    def end(self, data: Optional[Dict[str, Any]] = None) -> None:
        if self.ended is not None:
            return
        self.emit("op_end", data or {})
        with self.lock:
            self.ended = time.time()


class OpRegistry:
    def __init__(self) -> None:
        self._ops: Dict[str, Op] = {}
        self._lock = threading.Lock()

    @staticmethod
    def valid(op_id: Optional[str]) -> bool:
        return bool(op_id) and bool(_OP_ID.match(op_id))

    def _prune(self) -> None:
        now = time.time()
        for op_id, op in list(self._ops.items()):
            if op.ended is not None and now - op.ended > _RETAIN_S:
                self._ops.pop(op_id, None)
            elif op.started is None and now - op.created > _UNCLAIMED_S and not op.subscribers:
                self._ops.pop(op_id, None)
        if len(self._ops) > _MAX_OPS:
            finished = sorted((o for o in self._ops.values() if o.ended is not None), key=lambda o: o.ended)
            unclaimed = sorted((o for o in self._ops.values() if o.started is None), key=lambda o: o.created)
            for op in finished + unclaimed:
                if len(self._ops) <= _MAX_OPS:
                    break
                self._ops.pop(op.id, None)

    def get(self, op_id: str) -> Optional[Op]:
        with self._lock:
            return self._ops.get(op_id)

    def get_or_create(self, op_id: str, label: str = "") -> Optional[Op]:
        if not self.valid(op_id):
            return None
        with self._lock:
            self._prune()
            op = self._ops.get(op_id)
            if op is None:
                op = Op(op_id, label)
                self._ops[op_id] = op
            return op

    def begin(self, op_id: Optional[str], label: str = "") -> Optional[Op]:
        """Claim an op for a request; a reused id is refused."""
        if not self.valid(op_id):
            return None
        op = self.get_or_create(op_id, label)
        if op is None:
            return None
        with op.lock:
            if op.started is not None:
                return None
            op.started = time.time()
            op.label = label or op.label
        op.emit("op_start", {"label": op.label})
        return op

    async def stream(self, op_id: str, after: int = 0) -> AsyncIterator[str]:
        op = self.get_or_create(op_id)
        if op is None:
            yield _sse(0, "op_end", {"status": "unknown"})
            return
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        with op.lock:
            backlog = [e for e in op.events if e["id"] > after]
            op.subscribers.append((loop, queue))
        try:
            last = after
            for item in backlog:
                last = item["id"]
                yield _sse(item["id"], item["event"], item["data"])
                if item["event"] == "op_end":
                    return
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=_KEEPALIVE_S)
                except asyncio.TimeoutError:
                    if op.started is None and time.time() - op.created > _UNCLAIMED_S:
                        yield _sse(last + 1, "op_end", {"status": "unknown"})
                        return
                    yield ": keepalive\n\n"
                    continue
                if item["id"] <= last:
                    continue
                last = item["id"]
                yield _sse(item["id"], item["event"], item["data"])
                if item["event"] == "op_end":
                    return
        finally:
            with op.lock:
                op.subscribers = [s for s in op.subscribers if s[1] is not queue]


def _sse(seq: int, event: str, data: Dict[str, Any]) -> str:
    return f"id: {seq}\nevent: {event}\ndata: {json.dumps(data, default=str)}\n\n"


registry = OpRegistry()

_CURRENT: ContextVar[Any] = ContextVar("mdat_progress_op", default=None)
_RANGE: ContextVar[Tuple[float, float]] = ContextVar("mdat_progress_range", default=(0.0, 1.0))


def current() -> Any:
    return _CURRENT.get()


def bind(op: Any) -> Token:
    return _CURRENT.set(op)


def unbind(token: Token) -> None:
    try:
        _CURRENT.reset(token)
    except ValueError:  # reset from another context
        _CURRENT.set(None)


def detach() -> None:
    """Work that outlives its request stops reporting into it."""
    _CURRENT.set(None)
    _RANGE.set((0.0, 1.0))


def _emit(event: str, data: Dict[str, Any]) -> None:
    op = _CURRENT.get()
    if op is None or getattr(op, "finished", False):
        return
    try:
        op.emit(event, data)
    except Exception:  # noqa: BLE001 - progress never breaks the work
        pass


def report(label: str, done: Optional[float] = None, total: Optional[float] = None,
           detail: Optional[str] = None) -> None:
    op = _CURRENT.get()
    if op is None:
        return
    fraction = None
    if done is not None and total:
        lo, hi = _RANGE.get()
        meter = getattr(op, "meter", None)
        local = max(0.0, min(1.0, float(done) / float(total)))
        fraction = meter.measure(lo, hi, local) if meter is not None else lo + (hi - lo) * local
    _emit("stage", {"label": label, "total": total, "done": done, "fraction": fraction, "detail": detail})


@contextmanager
def part(index: int, count: int, label: Optional[str] = None) -> Iterator[None]:
    """Narrow the range to one equal share; it is marked complete at exit."""
    lo, hi = _RANGE.get()
    count = max(1, int(count))
    width = (hi - lo) / count
    sub = (lo + width * index, lo + width * (index + 1))
    token = _RANGE.set(sub)
    try:
        if label:
            report(label)
        yield
    finally:
        op = _CURRENT.get()
        meter = getattr(op, "meter", None) if op is not None else None
        if meter is not None:
            try:
                meter.measure(sub[0], sub[1], 1.0)
            except Exception:  # noqa: BLE001
                pass
        _RANGE.reset(token)


def note(text: str) -> None:
    _emit("note", {"text": str(text)[:2000]})


def step_begin(kind: str, name: str) -> Optional[Dict[str, Any]]:
    op = _CURRENT.get()
    if op is None:
        return None
    try:
        n = op.next_step()
    except Exception:  # noqa: BLE001
        n = 0
    handle = {"n": n, "kind": kind, "name": name, "t0": time.monotonic()}
    _emit("step", {"n": n, "kind": kind, "name": name, "state": "running"})
    return handle


def step_end(handle: Optional[Dict[str, Any]], error: Optional[str] = None) -> None:
    if not handle:
        return
    ms = int((time.monotonic() - handle["t0"]) * 1000)
    _emit("step", {"n": handle["n"], "kind": handle["kind"], "name": handle["name"],
                   "state": "failed" if error else "done", "ms": ms, **({"error": str(error)[:500]} if error else {})})


@contextmanager
def stage(label: str, kind: str = "stage") -> Iterator[None]:
    handle = step_begin(kind, label)
    try:
        yield
    except BaseException as exc:
        step_end(handle, str(exc) or type(exc).__name__)
        raise
    step_end(handle)


def pipeline_event(event: str, data: Optional[Dict[str, Any]] = None) -> None:
    _emit(event, dict(data or {}))


class _LogForwarder(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if _CURRENT.get() is None:
            return
        name = record.name or ""
        if name.startswith("app.progress"):
            return
        if not ((name.startswith("app.") and record.levelno >= logging.INFO) or record.levelno >= logging.WARNING):
            return
        try:
            _emit("log", {"level": record.levelname.lower(), "logger": name, "message": record.getMessage()[:1000]})
        except Exception:  # noqa: BLE001
            pass


_installed = False


def install_log_forwarding() -> None:
    global _installed
    if _installed:
        return
    logging.getLogger().addHandler(_LogForwarder(level=logging.INFO))
    _installed = True
