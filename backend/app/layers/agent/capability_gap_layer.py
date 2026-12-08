"""``CapabilityGapLayer``: decides whether the platform lacks a tool this request needs
and, if it does, builds it through the code-requirement pipeline before tool selection
runs (so the new tool is selectable).

It reads the requirement spec, not just the wording. A failure is announced out loud: an
agent quietly missing a tool looks like one that works but answers badly.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from app.core.context import PipelineContext
from app.core.decision import AgentDecisionLayer, decide, parse_json
from app.core.layer import Layer, NextFn

logger = logging.getLogger(__name__)

_RELAY_STAGES = ("reuse", "author", "submit", "build", "credentials")


async def _industry_items(ctx: PipelineContext, text: str) -> List[Dict[str, Any]]:
    from app.knowledge import industry, industry_pipeline

    if not industry.setting("INDUSTRY_IN_CODEGEN", True):
        return []
    try:
        if not industry_pipeline.active(ctx):
            from app.catalog import match

            req = ctx.requirements
            goal = f"{req.domain} {req.intent}" if req is not None and req.domain not in ("", "general") \
                else ctx.query
            scope = match.scope_for_goal(goal or "")
            await industry_pipeline.ensure(ctx, goal or "", [d.get("id") for d in scope.get("domains") or []
                                                             if isinstance(d, dict) and d.get("id")])
        return industry_pipeline.code_items(ctx, text)
    except Exception as exc:  # noqa: BLE001
        logger.debug("industry knowledge for the tool skipped: %s", exc)
        return []


class CapabilityGapLayer(Layer):
    name = "capability_gap"
    label = "Check for a missing capability"
    detail = "Build a tool the agent needs that the platform does not have yet."

    def should_run(self, ctx: Any) -> bool:
        return AgentDecisionLayer.should_run(self, ctx)  # a new agent only

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app import llm_routes
        from app.build_prereqs import guidance as prerequisites
        from app.build_prereqs.code_check import CodeCheck
        from app.core.specs import CodeNeed
        from app.layers.codegen import resolve_code_need
        from app.prompts import SYNTHESIS_CHECK_SYSTEM_PROMPT, SYNTHESIS_CHECK_USER_PROMPT
        from app.safety import apply as safety
        from app.services import tool_registry

        ctx.emit("status", {"message": "Checking for missing capabilities…"})
        try:
            query_block = ctx.query or ""
            if ctx.requirements is not None:
                query_block += "\n\nSTRUCTURED REQUIREMENT ANALYSIS:\n" + ctx.requirements.as_prompt_block()
            raw = await decide(ctx.client, llm_routes.route_for("capability_gap"),
                               safety.apply(SYNTHESIS_CHECK_SYSTEM_PROMPT, "capability_gap"),
                               SYNTHESIS_CHECK_USER_PROMPT.format(tool_descriptions=tool_registry.get_tool_descriptions(),
                                                                  user_query=query_block + prerequisites.block(ctx)),
                               phase="capability_gap")
            data = parse_json(raw) or {}
            if not isinstance(data, dict) or not data.get("needs_new_tool"):
                ctx.synthesis_result = False
                return await next(ctx)
            name = str(data.get("tool_name") or data.get("name") or "new_tool")
            description = str(data.get("tool_description") or data.get("description") or ctx.query or "")
            ctx.emit("status", {"message": f"Building capability: {name}…"})
            need = CodeNeed(purpose="tool", origin="chat", intent=description, name_hint=name, goal=ctx.query,
                            draft={"name": name, "description": description,
                                   "parameters": data.get("parameters") or {}, "required": data.get("required") or [],
                                   "api_details": data.get("api_details"),
                                   "expected_output_shape": data.get("expected_output_shape")},
                            guidance="\n".join(prerequisites.code_guidance(ctx)) or None,
                            industry_knowledge=await _industry_items(ctx, f"{name} {description}"))

            def relay(event: Dict[str, Any]) -> None:
                if isinstance(event, dict) and event.get("stage") in _RELAY_STAGES and event.get("message"):
                    ctx.emit("status", {"message": str(event["message"])[:200]})

            res = await resolve_code_need(need, client=ctx.client, on_event=relay, code_check=CodeCheck(ctx))
            tool = res.name or name
            if res.status == "blocked":
                ctx.emit("status", {"message": f"Not building '{tool}': {res.message}"})
            elif res.status == "failed":
                ctx.emit("status", {"message": f"Could not build '{tool}' — the agent is created without it. "
                                               f"{str(res.message or '')[:240]}"})
            elif res.status == "built":
                ctx.emit("tool_new", {"tool_name": tool, "status": "approved", "version": res.version})
            if res.requirement is not None and getattr(res.requirement, "industry_refs", None):
                try:
                    from app.knowledge import industry_pipeline

                    industry_pipeline.record_items(ctx, self.name, res.requirement.industry_refs)
                except Exception:  # noqa: BLE001
                    pass
            ctx.synthesis_result = res.usable
        except Exception as exc:  # noqa: BLE001
            logger.warning("capability gap check failed: %s", exc)
            ctx.synthesis_result = False
        return await next(ctx)
