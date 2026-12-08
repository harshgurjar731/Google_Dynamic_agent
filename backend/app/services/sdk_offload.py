"""Run synchronous SDK calls from async code without blocking the event loop.

Streaming especially: every chunk pull blocks, so each pull runs in a thread.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterator, Callable

logger = logging.getLogger(__name__)

# Identity sentinel: StopIteration raised from a thread into a coroutine is swallowed
# and surfaces as a confusing RuntimeError, so the end of the stream is signalled here.
_EXHAUSTED = object()


async def iter_sync_stream(open_stream: Callable[[], Any]) -> AsyncIterator[Any]:
    stream = await asyncio.to_thread(open_stream)
    iterator = iter(stream)
    try:
        while True:
            item = await asyncio.to_thread(next, iterator, _EXHAUSTED)
            if item is _EXHAUSTED:
                break
            yield item
    finally:
        closer = getattr(stream, "__exit__", None)
        try:
            if callable(closer):
                await asyncio.to_thread(closer, None, None, None)
            elif callable(getattr(stream, "close", None)):
                await asyncio.to_thread(stream.close)
        except Exception as exc:  # noqa: BLE001
            logger.debug("closing a stream failed: %s", exc)


async def call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """``asyncio.to_thread`` under a name that says why."""
    return await asyncio.to_thread(fn, *args, **kwargs)
