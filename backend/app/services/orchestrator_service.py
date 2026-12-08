"""Adapter for the agent chat and design pipeline (``app.layers.chat_pipeline``).

Turns route parameters into a ``PipelineContext`` and returns the JSON result or a
live SSE stream. New features are Layers registered in ``app/layers/__init__.py``.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterator, Dict, List, Optional

from app.core.context import ImageData, PipelineContext
from app.core.events import SSEEvent
from app.exceptions import ProviderAPIError

logger = logging.getLogger(__name__)


def _build_context(client: Any, query: str, agent_id: Optional[str] = None,
                   conversation_id: Optional[str] = None, cleanup_agent: bool = False,
                   tier: Optional[str] = None, image_base64: Optional[str] = None,
                   image_mime: Optional[str] = None, attachments: Optional[List[Any]] = None,
                   process_knowledge: Optional[Dict[str, Any]] = None, stream: bool = False) -> PipelineContext:
    image = ImageData(base64=image_base64, mime=image_mime) if image_base64 and image_mime else None
    kept = [a for a in attachments or [] if isinstance(a, dict) and a.get("upload_id")]
    return PipelineContext(query=query or "", agent_id=agent_id, conversation_id=conversation_id, image=image,
                           attachments=kept, tier=tier, cleanup_agent=cleanup_agent, stream=stream, client=client,
                           process_request=process_knowledge)


async def orchestrate(client: Any, query: str, **kw: Any) -> Any:
    from app.layers import chat_pipeline

    ctx = _build_context(client, query, stream=False, **kw)
    try:
        await chat_pipeline.execute(ctx)
    except ProviderAPIError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("Orchestration failed")
        raise ProviderAPIError(f"Orchestration failed: {exc}", 502) from exc
    if ctx.error:
        raise ProviderAPIError(ctx.error, 502)
    return ctx.result


async def orchestrate_stream(client: Any, query: str, **kw: Any) -> AsyncIterator[str]:
    from app.layers import chat_pipeline

    queue: asyncio.Queue = asyncio.Queue()
    ctx = _build_context(client, query, stream=True, **kw)
    ctx.event_queue = queue

    async def produce() -> None:
        try:
            await chat_pipeline.execute(ctx)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Orchestration failed")
            await queue.put(SSEEvent("error", {"message": f"Orchestration failed: {exc}"}))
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
