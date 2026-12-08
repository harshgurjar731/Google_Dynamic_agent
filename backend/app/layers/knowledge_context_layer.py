"""``KnowledgeContextLayer``: settles what a build knows before anything is decided — the
business process the request belongs to (process knowledge) and the build guidance in
scope. Each later decision layer gets its slice, and after the build it records which
elements were used.

The usage dicts are created before any concurrent group so branch snapshots share them.
A workflow build has no requirement analysis, so the facts the process document settles
stand in. A rolled-back build counts against the guidance that shaped it. When neither
source yields anything nothing is set, and every downstream prompt is unchanged.
Guidance never stops a build.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn

logger = logging.getLogger(__name__)


def _settings() -> Any:
    from app.config import settings

    return settings


def guidance_request(ctx: Any) -> Dict[str, Any]:
    req = getattr(ctx, "guidance_request", None)
    if isinstance(req, dict):
        return req
    pr = getattr(ctx, "process_request", None) or {}
    g = pr.get("guidance") if isinstance(pr, dict) else None
    return g if isinstance(g, dict) else {}


def view_min() -> int:
    s = _settings()
    size = max(1, int(getattr(s, "GUIDANCE_VIEW_SIZE", 6) or 6))
    return max(0, min(int(getattr(s, "GUIDANCE_VIEW_MIN", 3) or 0), size))


def derived_requirements(content: Any) -> Dict[str, str]:
    if not getattr(_settings(), "GUIDANCE_PROCESS_REQUIREMENTS", True):
        return {}
    from app.process import context as pcontext

    try:
        return pcontext.derived_requirements(content)
    except Exception:  # noqa: BLE001
        return {}


async def resolve_guidance(ctx: Any, goal: str, concept_ids: List[str], facts: Dict[str, Any], subject: str,
                           process: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Builds and attaches the guidance pack. Never raises."""
    from app.knowledge import embed, pipeline as kp, retrieval, store

    s = _settings()
    req = guidance_request(ctx)
    try:
        mode = str(req.get("mode") or getattr(s, "GUIDANCE_DEFAULT_MODE", "auto") or "auto").lower()
        item_ids = [int(i) for i in req.get("item_ids") or [] if str(i).isdigit()]
        if mode == "off" or (mode == "selected" and not item_ids):
            return None
        if mode == "auto" and not await asyncio.to_thread(store.has_active_guidance):
            return None
        items = await asyncio.to_thread(store.list_items, kind="guidance", status="active",
                                        audiences=("builder", "both"), ids=item_ids or None, embedding=True)
        process_text = ""
        stage_map: Dict[str, str] = {}
        if process:
            from app.process import context as pcontext

            if getattr(s, "GUIDANCE_PROCESS_RANKING", True):
                process_text = pcontext.query_text(process)
            if getattr(s, "GUIDANCE_STAGE_RANKING", True):
                stage_map = pcontext.stage_texts(process)
        qv = pv = None
        stage_vectors: Dict[str, List[float]] = {}
        client = getattr(ctx, "client", None)
        if client is not None and any(i.get("embedding") for i in items):
            qv = await embed.embed_query(client, goal[:4000])
            texts = ([process_text[:4000] or "-"] if process_text else []) + \
                [(t or "-")[:4000] for t in stage_map.values()]
            if texts:
                vecs = await embed.embed_texts(client, texts) or []
                if process_text and vecs:
                    pv = vecs[0]
                    vecs = vecs[1:]
                stage_vectors = {k: v for k, v in zip(stage_map, vecs) if v}
        if qv is None:
            items = [{k: v for k, v in i.items() if k != "embedding"} for i in items]
            stage_vectors = {}
        ranked = await asyncio.to_thread(
            retrieval.select, goal, concept_ids, facts, subject, item_ids or None, qv,
            max(1, int(getattr(s, "GUIDANCE_PACK_SIZE", 24) or 24)), items, process_text, pv, view_min(),
            bool(stage_vectors))
        stages = [{"key": k, "text": t, **({"vector": stage_vectors[k]} if k in stage_vectors else {})}
                  for k, t in stage_map.items()]
        pack = retrieval.build_pack(ranked, mode, stages=stages)
        ctx.metadata[kp.CONTEXT_KEY] = pack
        ctx.metadata[kp.USAGE_KEY] = {}
        return pack
    except Exception as exc:  # noqa: BLE001
        logger.warning("Guidance could not be resolved: %s", exc)
        return None


def _guidance_event(pack: Optional[Dict[str, Any]], mode: str) -> Dict[str, Any]:
    if not pack:
        return {"enabled": mode != "off", "mode": mode, "items": [], "message": "No build guidance in scope."}
    return {"enabled": True, "mode": pack.get("mode") or mode,
            "items": [{"id": i.get("id"), "title": i.get("title"), "strength": i.get("strength"),
                       "category": i.get("category"), "concept_id": i.get("concept_id"), "applies": i.get("applies"),
                       "score": i.get("score")} for i in pack.get("items") or []]}


class KnowledgeContextLayer(Layer):
    name = "knowledge_context"
    label = "Knowledge context"
    detail = "Find the business process and the build guidance this build should follow."

    def __init__(self, pipeline: str = "agent") -> None:
        self.pipeline = pipeline

    def should_run(self, ctx: Any) -> bool:
        if not self.enabled:
            return False
        if self.pipeline == "workflow":
            from app.layers.workflow.base import workflow_ready

            return workflow_ready(ctx)
        return not ctx.agent_id and not ctx.conversation_id

    def _goal_and_scope(self, ctx: PipelineContext) -> Tuple[str, Optional[Dict[str, Any]]]:
        if self.pipeline == "workflow":
            spec = ctx.workflow_spec
            inv = spec.inventory if isinstance(spec.inventory, dict) else {}
            return spec.goal or ctx.query or "", inv.get("scope")
        from app.layers.agent.inventory_layer import INVENTORY_KEY

        req = ctx.requirements
        goal = " ".join(x for x in (ctx.query, req.intent if req else "", req.domain if req else "") if x)
        return goal, (ctx.metadata.get(INVENTORY_KEY) or {}).get("scope")

    async def _resolve_process(self, ctx: PipelineContext, goal: str,
                               scope: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        from app.process import context as pcontext, pipeline as pk, resolver

        req = ctx.process_request if isinstance(ctx.process_request, dict) else {}
        if req and req.get("enabled") is False:
            ctx.emit("process_knowledge", pcontext.to_event(None, enabled=False,
                                                            message="Off — building without process knowledge."))
            return None
        ctx.emit("status", {"message": "Looking for process knowledge…"})
        try:
            res = await asyncio.to_thread(resolver.resolve, goal, scope, req.get("document_ids") or None)
        except Exception as exc:  # noqa: BLE001
            logger.warning("process knowledge failed: %s", exc)
            res = {"mode": "none", "documents": [], "message": "Process knowledge could not be loaded — continuing "
                                                               "without it."}
        docs = res.get("documents") or []
        pc = pcontext.build(docs, res.get("mode") or "none", res.get("message") or "", res.get("candidates"),
                            res.get("scope_label") or "")
        if docs:
            pc["facts"] = docs[0].get("content") or {}
            ctx.metadata[pk.CONTEXT_KEY] = pc
            ctx.metadata[pk.USAGE_KEY] = {}
        message = pcontext.summary_line(pc) if pc.get("enabled") else (res.get("message") or "")
        rejected = res.get("rejected") or []
        if rejected:
            message += f" {len(rejected)} attached document(s) were not valid and were skipped."
        ctx.emit("process_knowledge", pcontext.to_event(pc, message=message))
        ctx.metadata["_process_summary"] = message
        return pc if pc.get("enabled") else None

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.knowledge import retrieval

        goal, scope = self._goal_and_scope(ctx)
        pc = await self._resolve_process(ctx, goal, scope)
        requirements = ctx.requirements if self.pipeline == "agent" else derived_requirements((pc or {}).get("facts"))
        facts = retrieval.facts_from((pc or {}).get("facts"), requirements)
        process_concepts = [d.get("concept_id") for d in (pc or {}).get("documents") or [] if d.get("concept_id")]
        mode = str(guidance_request(ctx).get("mode") or getattr(_settings(), "GUIDANCE_DEFAULT_MODE", "auto"))
        pack = await resolve_guidance(ctx, goal, retrieval.scope_ids(scope, process_concepts), facts,
                                      "agent" if self.pipeline == "agent" else "both", pc)
        ctx.emit("guidance", _guidance_event(pack, mode))
        g_summary = retrieval.summary_line(pack) if pack else ("Guidance off." if mode == "off"
                                                               else "No build guidance in scope.")
        ctx.set_layer_summary(self.name, f"{ctx.metadata.get('_process_summary') or ''} {g_summary}".strip())
        result = await next(ctx)
        self._persist(result or ctx)
        return result

    def _persist(self, ctx: PipelineContext) -> None:
        from app.knowledge import pipeline as kp, store
        from app.process import pipeline as pk

        if not (pk.active(ctx) or kp.active(ctx)):
            return
        try:
            used = kp.used_item_ids(ctx)
            if self.pipeline == "agent":
                agent_id = ctx.created_agent_id
                if agent_id:
                    name = getattr(ctx.agent_spec, "agent_name", None)
                    pk.persist(ctx, "agent", agent_id, name)
                    kp.persist(ctx, "agent", agent_id, name)
                    store.record_outcome(used, accepted=True)
                subject = {"type": "agent", "id": agent_id}
            else:
                from app.layers.workflow import plan_control

                spec = ctx.workflow_spec
                name = getattr(spec, "workflow_name", None)
                subject = {"type": "workflow", "id": name}
                if ctx.metadata.get(plan_control.ROLLED_BACK_KEY):
                    flagged = store.record_outcome(used, accepted=False)
                    if flagged:
                        ctx.emit("guidance_flagged", {"ids": flagged})
                else:
                    pk.persist(ctx, "workflow", name, name)
                    kp.persist(ctx, "workflow", name, name)
                    for cid, rec in (spec.provisioned_agents or {}).items():
                        if rec.get("reused") or not rec.get("agent_id"):
                            continue
                        pk.persist(ctx, "agent", rec["agent_id"], rec.get("agent_name"), target=cid)
                        kp.persist(ctx, "agent", rec["agent_id"], rec.get("agent_name"), target=cid)
                    store.record_outcome(used, accepted=True)
            pc = pk.active(ctx)
            ctx.emit("process_knowledge_applied", {"usage": pk.all_usage(ctx), "subject": subject,
                                                   **({"documents": pc.get("documents")} if pc else {})})
            ctx.emit("guidance_applied", {"usage": kp.all_usage(ctx), "subject": subject})
        except Exception as exc:  # noqa: BLE001
            logger.warning("knowledge usage not persisted: %s", exc)
