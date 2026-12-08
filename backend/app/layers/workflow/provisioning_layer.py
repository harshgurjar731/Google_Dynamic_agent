"""``AgentProvisioningLayer``: creates the designed agents in the agent registry (no LLM
call) and collects the reused agents into the same ``provisioned_agents`` map (keyed by
capability id) the later layers bind to. It also provisions requested libraries, checks
the chosen model is responding, applies the rules gate, retries failures, asks the user,
and wires handoffs.

A model that is not responding would fail every run of the step, so it is checked before
the agent is created on it. A half-made agent is deleted, so a retry leaves no duplicate.
A library is created once per capability across retries. Reuse never re-attaches
connectors: the record shows what the agent already has.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.layer import NextFn
from app.core.stages import emit_sublayer
from app.layers.workflow import plan_control
from app.layers.workflow.base import WorkflowStepLayer

logger = logging.getLogger(__name__)

_GUIDANCE_HEADING = "## Additional guidance from the user"
_LIBRARIES_KEY = "provisioned_libraries"  # capability id -> library id (or None), once per build


def _agent_name(cap: Any) -> str:
    spec = getattr(cap, "spec", None)
    return (getattr(spec, "agent_name", None) or f"{cap.id}_agent")[:100]


def _add_guidance(cap: Any, message: str) -> None:
    spec = getattr(cap, "spec", None)
    if spec is None or not message:
        return
    text = spec.agent_instructions or ""
    spec.agent_instructions = (text + f"\n\n{_GUIDANCE_HEADING}\n" + message.strip()).strip()


def _plain(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    for attr in ("model_dump", "dict"):
        fn = getattr(obj, attr, None)
        if callable(fn):
            try:
                return fn()
            except Exception:  # noqa: BLE001
                pass
    return dict(getattr(obj, "__dict__", {}) or {})


async def _provision_library(cap: Any, ctx: PipelineContext) -> Optional[str]:
    from app.services import library_service

    req = getattr(cap.spec, "requested_library", None) or {}
    name = str(req.get("name") or "").strip()
    if not name:
        return None
    try:
        lib = await library_service.create_library(name, req.get("description") or "")
        lib_id = str(lib.get("id") or "") or None
    except Exception as exc:  # noqa: BLE001
        logger.warning("library for %s not created: %s", cap.id, exc)
        ctx.emit("library_provisioned", {"capability": cap.id, "name": name, "created": False,
                                         "error": str(exc)[:300]})
        return None
    ctx.emit("library_provisioned", {"capability": cap.id, "name": name, "created": bool(lib_id),
                                     "library_id": lib_id})
    return lib_id


async def _responsive_model(ctx: PipelineContext, model: str) -> Tuple[str, str]:
    from app.config import settings

    if not getattr(settings, "AGENT_MODEL_HEALTH_CHECK", True) or not model:
        return model, ""
    try:
        from app.core.model_speed import responsive_model

        return await responsive_model(ctx.client, model, candidates=[settings.AGENT_FALLBACK_MODEL,
                                                                     settings.AGENT_MODEL_MEDIUM,
                                                                     settings.AGENT_MODEL_SMALL])
    except Exception as exc:  # noqa: BLE001
        logger.info("model health check skipped: %s", exc)
        return model, ""


class AgentProvisioningLayer(WorkflowStepLayer):
    name = "agent_provisioning"
    label = "Create agents"
    detail = "Create every designed agent and collect the reused ones."

    # ------------------------------------------------------------------ reused
    def _reused_record(self, ctx: PipelineContext, cap: Any, agents: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        contracts = ctx.metadata.get("output_contracts", {}).get(cap.id, {})
        agent = agents.get(cap.reuse_agent_id) or {}
        record = {"capability_id": cap.id, "agent_id": cap.reuse_agent_id,
                  "agent_name": agent.get("name") or cap.name, "model": "",
                  "tier": agent.get("tier") or cap.tier, "tools": [], "why_agent": cap.mode_rationale,
                  "connectors": list(agent.get("connectors") or []),
                  "description": agent.get("description") or cap.purpose,
                  "output_contract": contracts.get("output_contract") or ", ".join(cap.outputs or []),
                  "output_contract_detail": contracts.get("output_contract_detail"), "reused": True}
        ctx.emit("agent_exists", {"capability": cap.id, "agent_id": cap.reuse_agent_id,
                                  "agent_name": record["agent_name"], "reason": cap.reuse_reason})
        return record

    # ------------------------------------------------------------------ create
    async def _create(self, ctx: PipelineContext, cap: Any) -> Dict[str, Any]:
        from app.catalog import tagging
        from app.layers.agent import archetype
        from app.rag import rag_tools
        from app.rules import apply as rules_apply
        from app.services import agent_service
        from app.services.tool_registry import get_tools

        spec = cap.spec
        libraries: Dict[str, Optional[str]] = ctx.metadata.setdefault(_LIBRARIES_KEY, {})
        if cap.id not in libraries and getattr(spec, "requested_library", None):
            lib_id = await _provision_library(cap, ctx)
            libraries[cap.id] = lib_id
            if lib_id:
                plan_control.record_created(ctx, "library", lib_id, spec.requested_library.get("name") or "",
                                            capability_id=cap.id)
        lib_id = libraries.get(cap.id)
        if lib_id and lib_id not in (spec.document_library_ids or []):
            spec.document_library_ids = list(spec.document_library_ids or []) + [lib_id]

        config = spec.to_config()
        model = archetype.model_for(cap.archetype, config["model"]) or config["model"]
        model, note = await _responsive_model(ctx, model)
        if note:
            ctx.emit("status", {"message": f"{cap.name}: {note}"})
        guardrail = spec.guardrails.as_request() if spec.guardrails and spec.guardrails.enabled else None
        prepared = await asyncio.to_thread(rules_apply.prepare_agent, model, config["instructions"], config["tools"],
                                           [c if isinstance(c, str) else (c.get("id") or c.get("connector_id"))
                                            for c in config["connectors"]],
                                           guardrail, spec.rules, "pipeline")
        if prepared.blocked:
            raise RuntimeError("Blocked by a platform rule: " + prepared.block_message())
        model = prepared.model or model
        keys = [k for k in prepared.tool_keys if isinstance(k, str)]
        connectors = prepared.filter_connector_refs(config["connectors"])
        lib_ids = list(config["document_library_ids"])
        keys = rag_tools.with_rag_tools(keys, lib_ids, bool(config["knowledge_graph"]))
        tools = get_tools(keys, lib_ids, connectors)
        guardrails = [prepared.guardrails] if prepared.guardrails else ([guardrail] if guardrail else [])
        archetype_dict = cap.archetype if isinstance(cap.archetype, dict) else None
        metadata = {"workflow_goal": (ctx.workflow_spec.goal or "")[:200], "source": "workflow_planner",
                    "tier": config["tier"]}
        if archetype_dict and archetype_dict.get("primary_type"):
            metadata["agent_type"] = archetype_dict["primary_type"]
        create_kwargs: Dict[str, Any] = {
            "model": model, "name": _agent_name(cap), "instructions": config["instructions"],
            "description": config["description"], "metadata": metadata, "tools": tools,
            "completion_args": agent_service._completion_args({"temperature": config["temperature"]}),
            "guardrails": agent_service.build_guardrails(guardrails)}
        agent = _plain(await ctx.client.agents.create_async(**create_kwargs))
        agent_id = agent.get("id")
        if not agent_id:
            raise RuntimeError("the agent registry returned no id")
        try:
            await asyncio.to_thread(tagging.annotate_agent, agent_id, create_kwargs["name"], config["description"],
                                    config["instructions"], config["tier"], ctx.workflow_spec.goal, "pipeline")
            outcomes = await asyncio.to_thread(rules_apply.finish_agent, agent_id, prepared, spec.rules, "pipeline")
            archetype.tag("agent", agent_id, cap.archetype)
        except Exception:
            try:
                await agent_service.delete_agent(ctx.client, agent_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("half-made agent %s not deleted: %s", agent_id, exc)
            raise
        spec.agent_id = agent_id
        contracts = ctx.metadata.get("output_contracts", {}).get(cap.id, {})
        rationale = ctx.metadata.get("tool_rationale", {}).get(cap.id) or []
        return {"rules_applied": outcomes, "capability_id": cap.id, "agent_id": agent_id,
                "agent_name": create_kwargs["name"], "model": model, "tier": config["tier"], "tools": keys,
                "tool_rationale": [r for r in rationale if r.get("tool") in keys], "why_agent": cap.mode_rationale,
                "connectors": connectors, "description": config["description"],
                "output_contract": contracts.get("output_contract"),
                "output_contract_detail": contracts.get("output_contract_detail"),
                "guardrails": spec.guardrails.describe() if spec.guardrails else None,
                "guardrails_applied": bool(guardrails), "document_library_ids": lib_ids, "reused": False}

    async def _create_all(self, ctx: PipelineContext, caps: List[Any]) -> Tuple[Dict[str, Dict[str, Any]],
                                                                                 Dict[str, str]]:
        from app import progress
        from app.config import settings

        gate = asyncio.Semaphore(max(1, int(getattr(settings, "AGENT_CREATION_CONCURRENCY", 5) or 5)))
        done: Dict[str, Dict[str, Any]] = {}
        failed: Dict[str, str] = {}

        async def one(i: int, cap: Any) -> None:
            async with gate:
                emit_sublayer(ctx, self.name, f"create:{cap.id}", "active", label=f"Create {_agent_name(cap)}")
                try:
                    with progress.part(i, len(caps), f"Creating agent {_agent_name(cap)}"):
                        done[cap.id] = await self._create(ctx, cap)
                    emit_sublayer(ctx, self.name, f"create:{cap.id}", "completed", summary=done[cap.id]["agent_id"])
                except Exception as exc:  # noqa: BLE001
                    failed[cap.id] = f"{type(exc).__name__}: {exc}"[:600]
                    logger.warning("agent for %s not created: %s", cap.id, exc)
                    emit_sublayer(ctx, self.name, f"create:{cap.id}", "failed", error=failed[cap.id])

        await asyncio.gather(*(one(i, c) for i, c in enumerate(caps)))
        return done, failed

    # ------------------------------------------------------------------ process
    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        spec = ctx.workflow_spec
        agent_caps = [c for c in spec.capabilities or [] if c.kind == "agent"]
        inv = spec.inventory if isinstance(spec.inventory, dict) else {}
        known = {a.get("id"): a for a in inv.get("all_agents") or [] if isinstance(a, dict)}
        provisioned: Dict[str, Dict[str, Any]] = dict(spec.provisioned_agents or {})
        for cap in agent_caps:
            if cap.reuse_agent_id:
                provisioned[cap.id] = self._reused_record(ctx, cap, known)
        new = [c for c in agent_caps if not c.reuse_agent_id and getattr(c, "spec", None) is not None
               and c.id not in provisioned]
        if new:
            ctx.emit("status", {"message": f"Creating {len(new)} agent(s)…"})
            todo = list(new)
            attempts = 0
            while todo:
                attempts += 1
                done, failed = await self._create_all(ctx, todo)
                for cid, record in done.items():
                    provisioned[cid] = record
                    plan_control.record_created(ctx, "agent", record["agent_id"], record["agent_name"],
                                                capability_id=cid)
                    ctx.emit("agent_new", record)
                todo = [c for c in todo if c.id in failed]
                if not todo:
                    break
                if attempts == 1:
                    ctx.emit("status", {"message": f"Retrying {len(todo)} agent(s) that could not be created…"})
                    continue
                if not plan_control.can_ask(ctx):
                    self._give_up(ctx, todo, failed)
                    break
                rows = [{"id": c.id, "name": _agent_name(c), "step": c.id, "error": failed[c.id]} for c in todo]
                answer = await plan_control.ask_build_failed(ctx, "agent", rows, attempts)
                choice = answer.get("choice")
                if choice == "retry":
                    for c in todo:
                        _add_guidance(c, answer.get("message") or "")
                    continue
                if choice == "rollback":
                    await plan_control.roll_back_plan(ctx, "agents could not be created")
                    spec.provisioned_agents = provisioned
                    return await next(ctx)
                self._give_up(ctx, todo, failed)
                break
        spec.provisioned_agents = provisioned
        await self._wire(ctx)
        ctx.set_layer_summary(self.name, f"{sum(1 for r in provisioned.values() if r.get('reused'))} reused, "
                                         f"{sum(1 for r in provisioned.values() if not r.get('reused'))} created.")
        return await next(ctx)

    def _give_up(self, ctx: PipelineContext, caps: List[Any], failed: Dict[str, str]) -> None:
        issues = ctx.metadata.setdefault("build_issues", [])
        for c in caps:
            issues.append({"severity": "error", "code": "agent.unbuilt", "step_id": c.id,
                           "message": f"No agent could be created for '{c.name}': {failed.get(c.id)}. Choose or "
                                      f"create an agent for this step in the builder, then register the workflow."})
        ctx.emit("agents_failed", {"failures": [{"capability": c.id, "name": _agent_name(c), "error": failed.get(c.id)}
                                                for c in caps]})

    async def _wire(self, ctx: PipelineContext) -> None:
        from app.layers.workflow.pattern_expansion_layer import children_of, wire_handoffs

        spec = ctx.workflow_spec
        parents = [c.id for c in spec.capabilities or [] if children_of(spec, c.id)]
        if not parents:
            return
        await wire_handoffs(ctx)
        ctx.emit("handoffs", {"parents": parents})


__all__ = ["AgentProvisioningLayer", "_provision_library", "_responsive_model"]
