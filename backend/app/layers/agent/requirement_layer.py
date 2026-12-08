"""``RequirementAnalysisLayer``: the first agent decision. It turns the raw query into a
structured ``RequirementSpec`` every later layer reads instead of the query.

``_str_list`` guards against a bare string (a layer iterating a string goes character by
character). The image fact overrides the model, which does not always notice the
attachment. The fallback always produces a spec, so later layers never check for None.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Tuple

from app.core.context import PipelineContext
from app.core.decision import AgentDecisionLayer
from app.core.specs import RequirementSpec

logger = logging.getLogger(__name__)

_TASK_TYPES = ("lookup", "analysis", "generation", "transformation", "conversation")
_COMPLEXITY = ("simple", "moderate", "complex")
_MODALITY = ("text", "image", "mixed")
_IMAGE_NOTE = ("The request includes an attached image. Treat the modality as 'image' or 'mixed' and account for "
               "visual content in the deliverable.")


def _one_of(value: Any, allowed: Tuple[str, ...], default: str) -> str:
    v = str(value or "").strip().lower()
    return v if v in allowed else default


def _str_list(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if v is not None and str(v).strip()]
    return []


class RequirementAnalysisLayer(AgentDecisionLayer):
    name = "requirement_analysis"
    label = "Understand the request"
    phase = "requirement analysis"
    status_message = "Understanding what you need…"

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.prompts_decisions import REQUIREMENT_ANALYSIS_SYSTEM_PROMPT, REQUIREMENT_ANALYSIS_USER_PROMPT

        return REQUIREMENT_ANALYSIS_SYSTEM_PROMPT, REQUIREMENT_ANALYSIS_USER_PROMPT.format(
            user_query=ctx.query, image_note=_IMAGE_NOTE if ctx.image is not None else "")

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        has_image = ctx.image is not None
        spec = RequirementSpec(
            intent=str(data.get("intent") or ctx.query or "")[:1000],
            task_type=_one_of(data.get("task_type"), _TASK_TYPES, "conversation"),
            domain=str(data.get("domain") or "general")[:200],
            deliverable=str(data.get("deliverable") or "")[:1000],
            complexity=_one_of(data.get("complexity"), _COMPLEXITY, "moderate"),
            modality=_one_of(data.get("modality"), _MODALITY, "image" if has_image else "text"),
            needs_tools=bool(data.get("needs_tools")), needs_connectors=bool(data.get("needs_connectors")),
            needs_documents=bool(data.get("needs_documents")), needs_code=bool(data.get("needs_code")),
            needs_web=bool(data.get("needs_web")),
            success_criteria=_str_list(data.get("success_criteria")), constraints=_str_list(data.get("constraints")),
            risk_factors=_str_list(data.get("risk_factors")), unknowns=_str_list(data.get("unknowns")))
        if has_image and spec.modality == "text":
            spec.modality = "mixed"
        ctx.requirements = spec
        reasoning = str(data.get("reasoning") or "")[:1000]
        ctx.agent_spec.rationale = {**(ctx.agent_spec.rationale or {}), "requirements": reasoning}
        ctx.emit("requirements", {"intent": spec.intent, "task_type": spec.task_type, "domain": spec.domain,
                                  "deliverable": spec.deliverable, "complexity": spec.complexity,
                                  "success_criteria": spec.success_criteria, "risk_factors": spec.risk_factors,
                                  "reasoning": reasoning})

    def fallback(self, ctx: PipelineContext) -> None:
        ctx.requirements = RequirementSpec(intent=ctx.query or "", task_type="conversation", domain="general",
                                           deliverable="A helpful, accurate answer to the request.",
                                           complexity="moderate", modality="mixed" if ctx.image is not None else "text")
