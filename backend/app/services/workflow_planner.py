"""Stream workflow planning as SSE.

Runs ``app.layers.workflow_pipeline`` on a ``PipelineContext`` built from the goal and
yields each event as it is emitted. On this path a client disconnect cancels the
planning; the ``/runs`` path exists so planning can outlive the connection.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterator, Dict, Optional

from app.core.context import PipelineContext
from app.core.events import SSEEvent

logger = logging.getLogger(__name__)


async def plan_workflow_stream(client: Any, goal: str,
                               process_knowledge: Optional[Dict[str, Any]] = None) -> AsyncIterator[str]:
    from app.layers import workflow_pipeline

    queue: asyncio.Queue = asyncio.Queue()
    ctx = PipelineContext(query=goal, stream=True, client=client, process_request=process_knowledge)
    ctx.event_queue = queue

    async def produce() -> None:
        try:
            await workflow_pipeline.execute(ctx)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Workflow planning failed")
            await queue.put(SSEEvent("error", {"message": f"Workflow planning failed: {exc}"}))
        finally:
            await queue.put(None)

    task = asyncio.create_task(produce())
    try:
        while True:
            event = await queue.get()
            if event is None:
                break
            yield event.serialize()
    finally:
        if not task.done():
            task.cancel()
