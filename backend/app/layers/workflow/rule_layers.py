"""The planner's two rule-selection layers. ``WorkflowAgentRulesLayer`` picks optional agent
rules for every new agent (before provisioning, so they are enforced at creation);
``WorkflowRuleSelectionLayer`` picks optional workflow rules for the assembled workflow,
using the guardrail review (missing gates, data exposure) as evidence. Both choose only
from rules people defined.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List

from app.core.context import PipelineContext
from app.core.layer import NextFn
from app.layers.workflow.base import WorkflowStepLayer

logger = logging.getLogger(__name__)


def _extra(ctx: PipelineContext, process_view: str, guidance_view: str, industry_view: str, focus: Any) -> str:
    from app.knowledge import industry_pipeline, pipeline as knowledge_pipeline
    from app.process import pipeline as process_pipeline

    out = ""
    for fn in (lambda: process_pipeline.block(ctx, process_view, focus=focus),
               lambda: knowledge_pipeline.block(ctx, guidance_view, focus=focus),
               lambda: industry_pipeline.block(ctx, industry_view, focus=focus)):
        try:
            out += fn() or ""
        except Exception as exc:  # noqa: BLE001
            logger.debug("rule context block skipped: %s", exc)
    return out


def _record(ctx: PipelineContext, layer: str, result: Dict[str, Any], target: Any = None) -> None:
    from app.knowledge import industry_pipeline, pipeline as knowledge_pipeline
    from app.process import pipeline as process_pipeline

    for mod in (process_pipeline, knowledge_pipeline, industry_pipeline):
        try:
            mod.record_refs(ctx, layer, result, target=target)
        except Exception:  # noqa: BLE001
            pass


class WorkflowAgentRulesLayer(WorkflowStepLayer):
    name = "agent_rule_selection"
    label = "Choose agent rules"
    detail = "Pick the optional rules each new agent must follow."

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.config import settings
        from app.rules import select, store

        targets = [c for c in ctx.workflow_spec.capabilities or []
                   if c.kind == "agent" and not c.reuse_agent_id and getattr(c, "spec", None) is not None]
        try:
            selectable = store.selectable_rules("agent")
        except Exception:  # noqa: BLE001
            selectable = []
        if not targets or not selectable:
            for c in targets:
                c.spec.rules = []
            ctx.set_layer_summary(self.name, "Only always-on agent rules apply.")
            return await next(ctx)
        ctx.emit("status", {"message": f"Choosing rules for {len(targets)} agent(s)…"})
        gate = asyncio.Semaphore(max(1, int(getattr(settings, "RULE_SELECTION_CONCURRENCY", 4) or 4)))
        req = ctx.requirements

        async def one(cap: Any) -> None:
            spec = cap.spec
            async with gate:
                try:
                    stage = getattr(cap, "process_stage", None) or f"{cap.name} {cap.purpose}"
                    subject = select.agent_subject(
                        name=spec.agent_name, description=spec.description, tier=spec.tier, model=spec.model,
                        domain=getattr(req, "domain", None) if req else None, tools=spec.tools,
                        connectors=spec.connectors, document_libraries=spec.document_library_ids,
                        instructions=spec.agent_instructions, requirements=cap.purpose)
                    result = await select.select_rules(
                        ctx.client, "agent", subject, phase=f"rule selection ({cap.id})",
                        extra=_extra(ctx, "rules", "agent_rules", "agent_rules", stage))
                    _record(ctx, self.name, result, target=cap.id)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("agent rule selection for %s failed: %s", cap.id, exc)
                    result = {"selected": [], "reasoning": "Rule selection failed.", "decided": False}
                spec.rules = list(result.get("selected") or [])
                ctx.emit("agent_rules_selected", {"capability": cap.id, "agent_name": spec.agent_name,
                                                  "selected": spec.rules, "reasoning": result.get("reasoning"),
                                                  "decided": result.get("decided")})

        await asyncio.gather(*(one(c) for c in targets))
        n = sum(len(c.spec.rules or []) for c in targets)
        ctx.set_layer_summary(self.name, f"{n} optional rule(s) across {len(targets)} agent(s).")
        return await next(ctx)


class WorkflowRuleSelectionLayer(WorkflowStepLayer):
    name = "workflow_rule_selection"
    label = "Choose workflow rules"
    detail = "Pick the optional rules the workflow must follow."
    rewindable = True

    def should_run(self, ctx: Any) -> bool:
        return super().should_run(ctx) and bool(getattr(ctx.workflow_spec, "dag", None))

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.rules import select, store

        spec = ctx.workflow_spec
        dag = spec.dag
        review = spec.guardrails if isinstance(spec.guardrails, dict) else None
        subject = select.workflow_subject(dag, spec.goal, guardrail_review=review)
        result = await select.select_rules(ctx.client, "workflow", subject, phase="workflow rule selection",
                                           extra=_extra(ctx, "rules", "rules", "rules", spec.goal))
        _record(ctx, self.name, result)
        selected: List[Dict[str, Any]] = []
        for s in result.get("selected") or []:
            rid = s.get("rule_id") if isinstance(s, dict) else s
            if rid:
                selected.append({"rule_id": rid, "source": "ai",
                                 "reason": (s.get("reason") if isinstance(s, dict) else "") or ""})
        dag["rules"] = selected
        spec.rationale = {**(spec.rationale or {}), "rules": str(result.get("reasoning") or "")[:1000]}
        try:
            always = [{"rule_id": r.get("id"), "name": r.get("name")} for r in store.always_on_rules("workflow")]
        except Exception:  # noqa: BLE001
            always = []
        ctx.emit("workflow_rules_selected", {"scope": "workflow", "selected": selected, "always_on": always,
                                             "reasoning": result.get("reasoning"), "decided": result.get("decided")})
        ctx.set_layer_summary(self.name, f"{len(selected)} optional workflow rule(s); {len(always)} always on.")
        return await next(ctx)
