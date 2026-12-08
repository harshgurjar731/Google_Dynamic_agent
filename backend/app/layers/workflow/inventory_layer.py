"""``ResourceInventoryLayer``: the first workflow-planning layer, with no model call.

It creates the ``WorkflowSpec`` and gathers, scoped by the catalog ontology, everything
the planner may draw on: tools and activities, agents by tier, existing workflows,
connectors and libraries. Agent instructions are summarised to 400 chars: full
instructions once put about 16k tokens into one request and hung the planner.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List

from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn
from app.core.specs import WorkflowSpec

logger = logging.getLogger(__name__)

_INSTRUCTION_BUDGET = 400


def summarise_instructions(text: Any) -> str:
    text = str(text or "").strip()
    if len(text) <= _INSTRUCTION_BUDGET:
        return text
    head = text[:_INSTRUCTION_BUDGET]
    cut = max(head.rfind(". "), head.rfind("\n"))
    if cut > _INSTRUCTION_BUDGET // 2:
        return head[:cut + 1].strip()
    return head.rstrip() + "…"


async def _fetch_workflows() -> List[str]:
    try:
        from app.services import remote_workflows

        rows = await asyncio.wait_for(asyncio.to_thread(remote_workflows.list_remote_workflows, None, 5.0), 15)
        return [r.get("name") or r.get("workflow_name") for r in rows or [] if isinstance(r, dict)
                and (r.get("name") or r.get("workflow_name"))]
    except Exception as exc:  # noqa: BLE001
        logger.info("existing workflows unavailable: %s", exc)
        return []


class ResourceInventoryLayer(Layer):
    name = "resource_inventory"
    label = "Take inventory"
    detail = "Tools, activities, agents, workflows, connectors and libraries the plan may use."

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.catalog import match, vocab
        from app.rag import inventory as library_inventory
        from app.services import agent_service, connector_service, tool_registry
        from app.services.tool_resolver import tool_resolver

        goal = ctx.query
        spec = WorkflowSpec(goal=goal)
        ctx.workflow_spec = spec
        ctx.emit("status", {"message": "Taking inventory of available resources…"})
        scope = await asyncio.to_thread(match.scope_for_goal, goal)

        tools, agents_page, workflows, connectors, libraries = await asyncio.gather(
            tool_resolver.list_tools(), agent_service.list_agents(ctx.client, page_size=100), _fetch_workflows(),
            connector_service.describe_for_prompt(scope), library_inventory.describe_for_prompt(scope))
        connector_text, connector_ids = connectors
        library_text, library_ids = libraries

        activities = [{"name": t.get("name"), "description": t.get("description") or "",
                       "parameters": t.get("parameters") or {}, "required": t.get("required") or
                       list(((t.get("parameters") or {}).get("required")) or []),
                       "output_schema": t.get("output_schema"), "version": t.get("version")}
                      for t in tools or [] if (t.get("purpose") or "tool") == "activity" and t.get("name")]
        agents = [{"id": a.get("id"), "name": a.get("name"), "tier": vocab.coerce_tier(a.get("tier")),
                   "description": a.get("description") or "",
                   "instructions": summarise_instructions(a.get("instructions")),
                   "connectors": a.get("connectors") or []}
                  for a in (agents_page or {}).get("items") or [] if a.get("id")]
        foundation_ids = [a["id"] for a in agents if a["tier"] == "foundation"]
        keep = set(match.filter_subjects("agent", [a["id"] for a in agents], scope,
                                         vocab.Predicate.SERVES_DOMAIN.value, always_include=foundation_ids))
        scoped = [a for a in agents if a["id"] in keep]
        scope_text = match.describe_scope(scope)
        if len(scoped) < len(agents):
            ctx.emit("status", {"message": f"Scoped to {scope_text} — {len(scoped)} of {len(agents)} agents in play"})

        spec.inventory = {
            "scope": scope, "scope_description": scope_text, "system_domain": vocab.SYSTEM_DOMAIN,
            "all_agents": agents, "scoped_agents": scoped,
            "foundation_agents": [a for a in scoped if a["tier"] == "foundation"],
            "domain_agents": [a for a in scoped if a["tier"] == "domain"],
            "usecase_agents": [a for a in scoped if a["tier"] == "use_case"],
            "existing_tools": tools or [], "existing_tool_names": [t.get("name") for t in tools or [] if t.get("name")],
            "activities": activities, "existing_workflows": workflows,
            "tool_descriptions": tool_registry.get_tool_descriptions(),
            "tool_keys": list(tool_registry.AVAILABLE_TOOL_KEYS),
            "connector_descriptions": connector_text, "connector_ids": list(connector_ids or []),
            "library_descriptions": library_text, "library_ids": list(library_ids or []),
        }
        ctx.set_layer_summary(self.name, f"{len(scoped)} agents, {len(activities)} activities, "
                                         f"{len(connector_ids or [])} connectors, {len(library_ids or [])} libraries, "
                                         f"{len(workflows)} workflows — {scope_text}.")
        return await next(ctx)
