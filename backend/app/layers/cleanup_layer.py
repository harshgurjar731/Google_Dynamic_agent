"""``CleanupLayer``: the outermost chat-pipeline layer. It deletes the dynamically created
agent once the whole pipeline has finished, when the request asked for ``cleanup_agent``.

Registered first, it wraps every other layer, so it runs last; ``timeline=False`` keeps
it off the planning timeline, where drawing it as step one would mislead.
"""
from __future__ import annotations

import asyncio
import logging

from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn

logger = logging.getLogger(__name__)


class CleanupLayer(Layer):
    name = "cleanup"
    label = "Reclaim the dynamic agent"
    detail = "Deletes the agent once the answer is delivered."
    timeline = False

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        try:
            ctx = await next(ctx)
            return ctx
        finally:
            if ctx.cleanup_agent and ctx.created_agent_id:
                agent_id = ctx.created_agent_id
                try:
                    await asyncio.to_thread(ctx.client.agents.delete, agent_id=agent_id)
                    logger.info("Cleaned up dynamic agent: %s", agent_id)
                    if isinstance(ctx.result, dict) and "agent_id" in ctx.result:
                        ctx.result["agent_id"] = None
                    ctx.created_agent_id = None
                except Exception as exc:  # noqa: BLE001 - cleanup never fails the request
                    logger.warning("Failed to cleanup agent: %s", exc)
