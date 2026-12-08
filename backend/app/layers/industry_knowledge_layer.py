"""``IndustryKnowledgeLayer``: resolves the run's industry knowledge next to process
knowledge, so every later decision and every generated tool or activity reads one
industry pack.

A rolled-back plan says nothing about whether a regulation is true, so unlike guidance
the items are never sent back to review; only ``rolled_back_builds`` is bumped.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn
from app.layers.knowledge_context_layer import KnowledgeContextLayer

logger = logging.getLogger(__name__)


def run_concepts(scope: Optional[Dict[str, Any]], process: Optional[Dict[str, Any]]) -> List[str]:
    ids = [d["id"] for d in (scope or {}).get("domains") or [] if isinstance(d, dict) and d.get("id")] \
        if (scope or {}).get("scoped") else []
    for d in (process or {}).get("documents") or []:
        cid = d.get("concept_id") if isinstance(d, dict) else None
        if cid and cid not in ids:
            ids.append(cid)
    return ids


class IndustryKnowledgeLayer(Layer):
    name = "industry_knowledge"
    label = "Industry knowledge"
    detail = "Find the regulations, standards and rules of the industry this build serves."

    def __init__(self, pipeline: str = "agent") -> None:
        self.pipeline = pipeline
        self._ctx_helper = KnowledgeContextLayer(pipeline)

    def should_run(self, ctx: Any) -> bool:
        return self.enabled and self._ctx_helper.should_run(ctx)

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.knowledge import industry, industry_pipeline
        from app.process import context as pcontext, pipeline as pk

        goal, scope = self._ctx_helper._goal_and_scope(ctx)
        pc = pk.active(ctx)
        mode = industry_pipeline.industry_request(ctx).get("mode")
        process = {"text": pcontext.query_text(pc)} if pc else None
        pack = await industry.resolve(ctx.client, goal, run_concepts(scope, pc), process=process, mode=mode)
        industry_pipeline.attach(ctx, pack)
        ctx.emit("industry_knowledge", industry.to_event(pack))
        effective = str(mode or industry.setting("INDUSTRY_KNOWLEDGE_MODE", "auto") or "auto").lower()
        if effective == "off":
            summary = "Off — building without industry knowledge."
        elif pack and pack.get("items"):
            summary = industry.summary_line(pack)
        elif not run_concepts(scope, pc):
            summary = "No industry matched the request."
        else:
            summary = "No approved industry knowledge for this industry yet."
        ctx.set_layer_summary(self.name, summary)
        result = await next(ctx)
        self._persist(result or ctx)
        return result

    def _persist(self, ctx: PipelineContext) -> None:
        from app.knowledge import industry_pipeline as ip, store

        if not ip.active(ctx):
            return
        try:
            used = ip.used_item_ids(ctx)
            if self.pipeline == "agent":
                if ctx.created_agent_id:
                    ip.persist(ctx, "agent", ctx.created_agent_id, getattr(ctx.agent_spec, "agent_name", None))
                    store.bump_stats(used, "accepted_builds")
                subject = {"type": "agent", "id": ctx.created_agent_id}
            else:
                from app.layers.workflow import plan_control

                spec = ctx.workflow_spec
                name = getattr(spec, "workflow_name", None)
                subject = {"type": "workflow", "id": name}
                if ctx.metadata.get(plan_control.ROLLED_BACK_KEY):
                    store.bump_stats(used, "rolled_back_builds")
                else:
                    ip.persist(ctx, "workflow", name, name)
                    for cid, rec in (spec.provisioned_agents or {}).items():
                        if not rec.get("reused") and rec.get("agent_id"):
                            ip.persist(ctx, "agent", rec["agent_id"], rec.get("agent_name"), target=cid)
                    store.bump_stats(used, "accepted_builds")
            ctx.emit("industry_knowledge_applied", {"usage": ip.all_usage(ctx), "subject": subject})
        except Exception as exc:  # noqa: BLE001
            logger.warning("industry usage not persisted: %s", exc)
