"""``RevisionContextLayer``: the first revision layer (no LLM call). It loads the stored
definition (the base), its current issues, the earlier revision turns and — when there is
an instruction to interpret — the bindable catalogue and any process, guidance and
industry knowledge.

The base gets the same input tidy as the proposal, so the diff shows only what the edits
changed. Process knowledge is loaded only for workflows that carry an
``implements_process`` annotation.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List

from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn

logger = logging.getLogger(__name__)

_HISTORY_TURNS = 8


def definition_payload(definition: Any) -> Dict[str, Any]:
    data = definition.model_dump(mode="json", exclude={"created_at", "updated_at"})
    data.pop("has_unpublished_changes", None)
    return data


async def _catalog(ctx: PipelineContext) -> Dict[str, Any]:
    from app.layers.workflow.inventory_layer import summarise_instructions
    from app.services import agent_service, connector_service
    from app.services.tool_resolver import tool_resolver

    tools, agents, conns = await asyncio.gather(tool_resolver.list_tools(),
                                                agent_service.list_agents(ctx.client, page_size=100),
                                                connector_service.describe_for_prompt(None), return_exceptions=True)
    activities: List[Dict[str, Any]] = []
    if not isinstance(tools, BaseException):
        for t in tools or []:
            if not isinstance(t, dict) or (t.get("purpose") or "activity") != "activity":
                continue
            schema = t.get("schema") or t.get("parameters") or {}
            activities.append({"name": t.get("name"), "description": t.get("description"),
                               "parameters": schema.get("properties") if isinstance(schema, dict) else None,
                               "required": schema.get("required") if isinstance(schema, dict) else None,
                               "output_schema": t.get("output_schema")})
    agent_rows: List[Dict[str, Any]] = []
    if not isinstance(agents, BaseException):
        for a in (agents or {}).get("items") or []:
            agent_rows.append({"id": a.get("id"), "name": a.get("name"), "description": a.get("description"),
                               "instructions": summarise_instructions(a.get("instructions") or "")})
    connectors = "(none available)"
    if not isinstance(conns, BaseException) and conns and conns[0]:
        connectors = conns[0]
    return {"activities": activities, "agents": agent_rows, "connectors": connectors}


class RevisionContextLayer(Layer):
    name = "revision_context"
    label = "Read the workflow"
    detail = "Load the workflow, its issues and the earlier turns."

    def should_run(self, ctx: Any) -> bool:
        return self.enabled and getattr(ctx, "revision_spec", None) is not None and ctx.error is None

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.layers.revision.repair_layer import finalise_inputs
        from app.services.workflow_engine import engine
        from app.services.workflow_engine.validation import validate_workflow
        from app.workflow_revisions import store

        spec = ctx.revision_spec
        name = spec.workflow_name
        definition = await asyncio.to_thread(engine.get_workflow, name)
        if definition is None:
            ctx.set_error(f"Workflow '{name}' not found.")
            spec.status = "failed"
            return await next(ctx)
        if not definition.steps:
            ctx.set_error("This workflow exists only on the workflow server — there is no local definition to "
                          "revise.")
            spec.status = "failed"
            return await next(ctx)
        spec.base = definition_payload(definition)
        spec.base_hash = definition.semantic_hash()
        finalise_inputs(spec.base)
        spec.base_issues = [i.model_dump() for i in validate_workflow(definition).issues]
        try:
            spec.history = [{k: r.get(k) for k in ("instruction", "status", "summary", "clarification")}
                            for r in await asyncio.to_thread(store.list_revisions, name, _HISTORY_TURNS)]
        except Exception as exc:  # noqa: BLE001
            logger.debug("revision history unavailable: %s", exc)
            spec.history = []
        ids = {s["id"] for s in spec.base.get("steps") or []}
        spec.focus_step_ids = [s for s in spec.focus_step_ids or [] if s in ids]
        if not spec.operations_given:
            spec.catalog = await _catalog(ctx)
            await self._load_knowledge(ctx, name)
        summary = f"{len(ids)} steps, {sum(1 for i in spec.base_issues if i.get('severity') == 'error')} open issue(s)"
        if spec.focus_step_ids:
            summary += f", focused on {', '.join(spec.focus_step_ids)}"
        ctx.set_layer_summary(self.name, summary)
        return await next(ctx)

    async def _load_knowledge(self, ctx: PipelineContext, name: str) -> None:
        from app.knowledge import industry, industry_pipeline, retrieval
        from app.layers.knowledge_context_layer import derived_requirements, resolve_guidance
        from app.process import context as pcontext, pipeline as pk, resolver

        spec = ctx.revision_spec
        pc = None
        try:
            docs = await asyncio.to_thread(resolver.documents_for_subject, "workflow", name)
            if docs:
                pc = pcontext.build(docs, "linked", "Process documents linked to this workflow.")
                pc["facts"] = docs[0].get("content") or {}
                ctx.metadata[pk.CONTEXT_KEY] = pc
                ctx.metadata[pk.USAGE_KEY] = {}
        except Exception as exc:  # noqa: BLE001
            logger.debug("process knowledge for %s unavailable: %s", name, exc)
        concepts = [d.get("concept_id") for d in (pc or {}).get("documents") or [] if d.get("concept_id")]
        try:
            from app.catalog import store as cstore
            from app.catalog.vocab import Predicate

            ann = cstore.annotations_for("workflow", name) or {}
            concepts += [c for c in ann.get(Predicate.SERVES_DOMAIN.value) or [] if c not in concepts]
        except Exception:  # noqa: BLE001
            pass
        goal = f"{spec.instruction} {(spec.base or {}).get('description') or ''}".strip()
        facts = retrieval.facts_from((pc or {}).get("facts"), derived_requirements((pc or {}).get("facts")))
        await resolve_guidance(ctx, goal, concepts, facts, "workflow", pc)
        try:
            pack = await industry.resolve(ctx.client, goal, concepts,
                                          process={"text": pcontext.query_text(pc)} if pc else None)
            industry_pipeline.attach(ctx, pack)
        except Exception as exc:  # noqa: BLE001
            logger.debug("industry knowledge for the revision unavailable: %s", exc)
