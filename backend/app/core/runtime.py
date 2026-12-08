"""Process-wide concurrency plumbing: I/O thread-pool sizing, background tasks that
cannot be garbage-collected mid-flight, and fair FIFO queues per Google credentials.

Python's default pool is ``min(32, CPUs+4)`` threads — six on a 2-vCPU VM — so the
seventh concurrent model call would wait. ``asyncio.create_task`` keeps only a weak
reference, hence ``spawn``. Semaphores are keyed by event loop too, because an asyncio
Semaphore belongs to the loop that first awaits it (tests and the worker run other loops).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Coroutine, Dict, Optional, Set, Tuple

logger = logging.getLogger(__name__)

_configured = False
_TASKS: Set[asyncio.Task] = set()
_gates: Dict[Tuple[int, str, str], Tuple[int, asyncio.Semaphore]] = {}


def thread_count() -> int:
    raw = (os.environ.get("WORKER_THREADS") or "").strip()
    if raw:
        try:
            return max(1, min(512, int(raw)))
        except ValueError:
            pass
    cpus = os.cpu_count() or 2
    return max(32, min(256, cpus * 8))


def configure_threads() -> int:
    global _configured
    n = thread_count()
    if _configured:
        return n
    loop = asyncio.get_running_loop()
    loop.set_default_executor(ThreadPoolExecutor(n, thread_name_prefix="io"))
    try:
        import anyio.to_thread

        anyio.to_thread.current_default_thread_limiter().total_tokens = n
    except Exception as exc:  # noqa: BLE001
        logger.debug("anyio thread limiter not resized: %s", exc)
    _configured = True
    logger.info("I/O thread pool: %d threads", n)
    return n


def _done(task: asyncio.Task) -> None:
    _TASKS.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("Background task %s failed: %s", task.get_name(), exc, exc_info=exc)


def spawn(coro: Coroutine[Any, Any, Any], name: Optional[str] = None) -> asyncio.Task:
    task = asyncio.ensure_future(coro)
    if name:
        try:
            task.set_name(name)
        except Exception:  # noqa: BLE001
            pass
    _TASKS.add(task)
    task.add_done_callback(_done)
    return task


def background_tasks() -> Set[asyncio.Task]:
    return {t for t in _TASKS if not t.done()}


async def drain(timeout: float = 10) -> None:
    pending = background_tasks()
    if not pending:
        return
    done, still = await asyncio.wait(pending, timeout=timeout)
    for t in still:
        t.cancel()
    if still:
        await asyncio.gather(*still, return_exceptions=True)


def current_key_id() -> str:
    """First 12 hex chars of the caller's credential fingerprint, or "platform"."""
    try:
        from app.auth.context import current_workspace_id

        if not current_workspace_id() and not os.getenv("APP_WORKSPACE_ID"):
            return "platform"
        from app.providers.context import current_context

        fp = getattr(current_context(), "fingerprint", "") or ""
        if not fp:
            return "platform"
        if len(fp) < 12:
            fp = hashlib.sha256(fp.encode("utf-8")).hexdigest()
        return fp[:12]
    except Exception:  # noqa: BLE001 - a missing workspace key
        return "platform"


def key_gate(name: str, limit: int, key_id: Optional[str] = None) -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    key = (id(loop), name, key_id or current_key_id())
    limit = max(1, int(limit or 1))
    hit = _gates.get(key)
    if hit is None or hit[0] != limit:
        hit = (limit, asyncio.Semaphore(limit))
        _gates[key] = hit
    return hit[1]
