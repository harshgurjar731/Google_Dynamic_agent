"""``AgentInventoryLayer``: fetches, without an LLM call, everything a new agent could be
given — tools, scoped connectors, scoped libraries and library names — once, so the five
concurrent facet layers share one inventory instead of each repeating the round trips.

The analysed domain scopes better than the raw query ("my numbers look wrong" scopes
poorly; "financial reporting" scopes well).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict

from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn

logger = logging.getLogger(__name__)

INVENTORY_KEY = "inventory"


class AgentInventoryLayer(Layer):
    name = "agent_inventory"
    label = "Take inventory"
    detail = "Collect the tools, connectors and libraries a new agent could use."

    def should_run(self, ctx: Any) -> bool:
        return self.enabled and not ctx.agent_id and not ctx.conversation_id

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.catalog import match
        from app.rag import inventory as rag_inventory
        from app.services import connector_service, library_service, tool_registry

        req = ctx.requirements
        if req is not None and (req.domain or "").strip().lower() not in ("", "general"):
            scope_text = f"{req.domain} {req.intent}"
        else:
            scope_text = ctx.query or ""
        scope = match.scope_for_goal(scope_text)
        (conn_text, conn_ids), (lib_text, lib_ids) = await asyncio.gather(
            connector_service.describe_for_prompt(scope), rag_inventory.describe_for_prompt(scope))
        names: Dict[str, str] = {}
        try:
            names = {lib["id"]: lib.get("name") or lib["id"] for lib in await library_service.list_libraries()
                     if lib.get("id")}
        except Exception as exc:  # noqa: BLE001
            logger.debug("library names unavailable: %s", exc)
        ctx.metadata[INVENTORY_KEY] = {
            "scope": scope, "library_names": names, "scope_description": match.describe_scope(scope),
            "tool_descriptions": tool_registry.get_tool_descriptions(),
            "tool_keys": list(tool_registry.AVAILABLE_TOOL_KEYS),
            "connector_descriptions": conn_text, "connector_ids": list(conn_ids or []),
            "library_descriptions": lib_text, "library_ids": list(lib_ids or []),
        }
        ctx.set_layer_summary(self.name, f"{len(conn_ids or [])} connectors, {len(lib_ids or [])} libraries — "
                                         f"{match.describe_scope(scope)}.")
        return await next(ctx)
