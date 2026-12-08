"""``AgentAssemblyLayer``: turns the accumulated ``agent_spec`` into a live agent without
an LLM call — publishes ``agent_config``, applies the rules creation gate, builds the
tool definitions and guardrails, creates the agent, applies its rules and tags it.

It is the only layer that calls the agent-creation API. The config is published before
creation, so the UI shows the decisions even when creation fails. Guardrails go through
the same ``build_guardrails`` helper as the agents API, and are never rendered into the
instructions. The archetype can only narrow the round budget. The rules gate runs before
the tool definitions are built, so a stripped tool never reaches the create call.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List

from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS_KEY = "max_tool_rounds"


def _plain(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(getattr(obj, "__dict__", {}) or {})


class AgentAssemblyLayer(Layer):
    name = "agent_assembly"
    label = "Assemble the agent"
    detail = "Create the agent from every decision, under the platform rules."

    def should_run(self, ctx: Any) -> bool:
        return self.enabled and not ctx.agent_id and not ctx.conversation_id

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.catalog import tagging
        from app.config import map_model_name
        from app.layers.agent import archetype
        from app.layers.agent.inventory_layer import INVENTORY_KEY
        from app.rag import rag_tools
        from app.rules import apply as rules_apply
        from app.services import agent_service
        from app.services.tool_registry import get_tools

        spec = ctx.agent_spec
        config = spec.to_config()
        inv = ctx.metadata.get(INVENTORY_KEY) or {}
        names = inv.get("library_names") or {}
        created_libs = set(ctx.metadata.get("created_library_ids") or [])
        libraries = [{"id": lid, "name": names.get(lid) or lid, "created": lid in created_libs}
                     for lid in config["document_library_ids"]]
        ctx.agent_config = config
        ctx.emit("agent_config", {
            "agent_name": config["name"], "description": config["description"], "model": config["model"],
            "temperature": config["temperature"], "tools": config["tools"], "connectors": config["connectors"],
            "document_library_ids": config["document_library_ids"], "libraries": libraries,
            "knowledge_graph": config["knowledge_graph"], "tier": config["tier"], "archetype": config["archetype"],
            "guardrails": spec.guardrails.describe() if spec.guardrails else None, "rationale": config["rationale"]})
        rounds = int(getattr(spec.guardrails, "max_tool_rounds", None) or 5)
        ctx.metadata[MAX_TOOL_ROUNDS_KEY] = archetype.tool_rounds(spec.archetype, rounds)
        model = archetype.model_for(spec.archetype, config["model"]) or config["model"]
        ctx.emit("status", {"message": f"Creating {config['name']}…"})
        instructions = config["instructions"]
        if not instructions.strip():
            ctx.set_error("Agent instructions were never authored — cannot create agent")
            return await next(ctx)
        guardrail = spec.guardrails.as_request() if spec.guardrails and spec.guardrails.enabled else None
        connector_ids = [c if isinstance(c, str) else (c.get("connector_id") or c.get("id"))
                         for c in config["connectors"]]
        prepared = await asyncio.to_thread(rules_apply.prepare_agent, model, instructions, config["tools"],
                                           connector_ids, guardrail, config["rules"], "pipeline")
        if prepared.blocked:
            ctx.set_error("Blocked by a platform rule: " + prepared.block_message())
            return await next(ctx)
        model = prepared.model or model
        keys = [k for k in prepared.tool_keys if isinstance(k, str)]
        lib_ids = list(config["document_library_ids"])
        keys = rag_tools.with_rag_tools(keys, lib_ids, bool(config["knowledge_graph"]))
        connectors: List[Dict[str, Any]] = [{"connector_id": c} for c in prepared.connector_ids]
        tools = get_tools(keys, lib_ids or None, connectors=connectors)
        metadata = {"dynamic": "true", "source_query": (ctx.query or "")[:200], "tier": config["tier"]}
        arch = config.get("archetype") or {}
        if arch.get("primary_type") and arch["primary_type"] != "none":
            metadata["agent_type"] = arch["primary_type"]
        kwargs: Dict[str, Any] = {"model": map_model_name(model), "name": config["name"], "instructions": instructions,
                                  "description": config["description"], "metadata": metadata,
                                  "completion_args": {"temperature": config["temperature"]},
                                  "guardrails": agent_service.build_guardrails(
                                      [prepared.guardrails] if prepared.guardrails else [])}
        if tools:
            kwargs["tools"] = tools
        agent = _plain(await ctx.client.agents.create_async(**kwargs))
        agent_id = agent.get("id")
        ctx.created_agent_id = agent_id
        spec.agent_id = agent_id
        outcomes = await asyncio.to_thread(rules_apply.finish_agent, agent_id, prepared, config["rules"], "ai")
        ctx.metadata["agent_rules"] = prepared.rules
        ctx.emit("rules_applied", {"scope": "agent", "agent_id": agent_id, "outcomes": outcomes})
        req = ctx.requirements
        await asyncio.to_thread(tagging.annotate_agent, agent_id, config["name"], config["description"], instructions,
                                config["tier"], (req.intent if req else ctx.query) or "", "pipeline")
        await asyncio.to_thread(archetype.tag, "agent", agent_id, spec.archetype)
        ctx.set_layer_summary(self.name, f"Created {config['name']} ({agent_id}).")
        return await next(ctx)
