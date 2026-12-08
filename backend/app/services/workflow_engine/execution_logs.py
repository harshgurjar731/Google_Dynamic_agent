"""Log lines per execution.

Every ``logging`` record emitted under the ``app`` logger tree during a workflow run
is copied into that run's in-memory ring buffer, keyed by a context variable, so the
execution console can show the engine's narration live. No call site needs to
change. Records arrive from worker threads (``asyncio.to_thread`` copies the context
variables), so the buffer uses a lock, not asyncio primitives; readers poll.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict, deque
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from typing import Any, Deque, Dict, List, Optional

MAX_RECORDS = 2000
MAX_EXECUTIONS = 50

CURRENT_EXECUTION: ContextVar[Optional[str]] = ContextVar("current_execution", default=None)
CURRENT_STEP: ContextVar[Optional[str]] = ContextVar("current_step", default=None)


@dataclass(frozen=True)
class LogRecord:
    seq: int
    timestamp: float
    level: str
    logger: str
    message: str
    step_id: Optional[str]


class _ExecutionLog:
    def __init__(self) -> None:
        self._records: Deque[LogRecord] = deque(maxlen=MAX_RECORDS)
        self._seq = 0
        self._lock = threading.Lock()

    def append(self, level: str, logger_name: str, message: str, step_id: Optional[str]) -> LogRecord:
        with self._lock:
            self._seq += 1
            rec = LogRecord(self._seq, time.time(), level, logger_name, message, step_id)
            self._records.append(rec)
            return rec

    def since(self, seq: int) -> List[LogRecord]:
        with self._lock:
            return [r for r in self._records if r.seq > seq]

    def all(self, limit: Optional[int] = None) -> List[LogRecord]:
        with self._lock:
            items = list(self._records)
        return items[-limit:] if limit else items

    @property
    def next_seq(self) -> int:
        with self._lock:
            return self._seq + 1


_buffers: "OrderedDict[str, _ExecutionLog]" = OrderedDict()
_buffers_lock = threading.Lock()
_installed: set = set()


def _buffer(execution_id: str, create: bool = True) -> Optional[_ExecutionLog]:
    with _buffers_lock:
        buf = _buffers.get(execution_id)
        if buf is None and create:
            while len(_buffers) >= MAX_EXECUTIONS:
                _buffers.popitem(last=False)
            buf = _ExecutionLog()
            _buffers[execution_id] = buf
        return buf


class _ExecutionLogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            execution_id = CURRENT_EXECUTION.get()
            if not execution_id:
                return
            buf = _buffer(execution_id)
            if buf is not None:
                buf.append(record.levelname, record.name, record.getMessage(), CURRENT_STEP.get())
        except Exception:  # noqa: BLE001
            self.handleError(record)


def install(logger_name: str = "app") -> None:
    if logger_name in _installed:
        return
    log = logging.getLogger(logger_name)
    handler = _ExecutionLogHandler(level=logging.INFO)
    log.addHandler(handler)
    if log.level == logging.NOTSET or log.level > logging.INFO:
        log.setLevel(logging.INFO)
    _installed.add(logger_name)


def record(execution_id: str, level: str, message: str, step_id: Optional[str] = None) -> None:
    buf = _buffer(execution_id)
    if buf is not None:
        buf.append(level.upper(), "workflow", message, step_id)


def get(execution_id: str, since: int = 0, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    buf = _buffer(execution_id, create=False)
    if buf is None:
        return []
    items = buf.since(since) if since else buf.all()
    if limit:
        items = items[:limit] if since else items[-limit:]
    return [asdict(r) for r in items]


def next_seq(execution_id: str) -> int:
    buf = _buffer(execution_id, create=False)
    return buf.next_seq if buf is not None else 1


def has_logs(execution_id: str) -> bool:
    return _buffer(execution_id, create=False) is not None


def clear(execution_id: str) -> None:
    with _buffers_lock:
        _buffers.pop(execution_id, None)
