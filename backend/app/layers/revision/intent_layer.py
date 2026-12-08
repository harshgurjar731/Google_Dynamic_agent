"""``RevisionIntentLayer``: the single LLM decision in a revision. It turns the
instruction into edit operations and code fixes, or into one clarifying question. It
never produces a definition: a model that regenerates the whole graph to change one step
eventually changes three others.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Tuple

from app.core.context import PipelineContext
from app.layers.revision.base import RevisionDecisionLayer

logger = logging.getLogger(__name__)

_TEXT_BUDGET = 1200
_MAX_OPERATIONS = 25
_DEFAULT_QUESTION = "I could not tell what to change from that. Which step should change, and how?"


def _trim(value: Any) -> Any:
    if isinstance(value, str):
        return value if len(value) <= _TEXT_BUDGET else value[: _TEXT_BUDGET - 1] + "…"
    if isinstance(value, dict):
        return {k: _trim(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_trim(v) for v in value]
    return value


def prompt_definition(base: Dict[str, Any]) -> Dict[str, Any]:
    return _trim({k: (base or {}).get(k) for k in ("name", "description", "entry_step", "input_schema", "variables",
                                                    "steps")})


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


class RevisionIntentLayer(RevisionDecisionLayer):
    name = "revision_intent"
    label = "Understand the change"
    phase = "revision_intent"
    route = "workflow_revision"
    process_view = "revision"
    status_message = "Working out what to change…"

    def should_run(self, ctx: Any) -> bool:
        return super().should_run(ctx) and not ctx.revision_spec.operations_given

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.prompts_decisions import REVISION_INTENT_SYSTEM_PROMPT, REVISION_INTENT_USER_PROMPT
        from app.workflow_revisions import fix_plan

        spec = ctx.revision_spec
        cat = spec.catalog or {}
        issues = [{k: i.get(k) for k in ("severity", "code", "step_id", "message")} for i in spec.base_issues or []]
        user = REVISION_INTENT_USER_PROMPT.format(
            definition=_dump(prompt_definition(spec.base or {})), issues=_dump(issues) if issues else "(none)",
            agents=_dump(cat.get("agents") or []), activities=_dump(cat.get("activities") or []),
            connectors=cat.get("connectors") or "(none available)",
            history=_dump(spec.history) if spec.history else "(this is the first turn)",
            focus=", ".join(spec.focus_step_ids) if spec.focus_step_ids else "(none — the whole workflow)",
            diagnosis=fix_plan.diagnosis_for_prompt(spec.diagnosis), instruction=spec.instruction)
        return REVISION_INTENT_SYSTEM_PROMPT, user

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        from app.workflow_revisions import fix_plan
        from app.workflow_revisions.operations import validate_operation_shape

        spec = ctx.revision_spec
        ops = []
        for op in data.get("operations") or []:
            problem = validate_operation_shape(op)
            if problem:
                logger.info("dropped malformed operation: %s", problem)
                continue
            ops.append(op)
        spec.operations = ops[:_MAX_OPERATIONS]
        spec.code_fixes = fix_plan.clean_code_fixes(data.get("code_fixes"), spec.base)
        spec.summary = str(data.get("summary") or "")[:600] or spec.summary
        spec.reasoning = str(data.get("reasoning") or "")[:1200]
        question = data.get("question") or data.get("clarification")
        if (not spec.operations and not spec.code_fixes) or data.get("understood") is False:
            spec.status = "needs_clarification"
            spec.clarification = str(question or _DEFAULT_QUESTION)[:600]

    def fallback(self, ctx: PipelineContext) -> None:
        spec = ctx.revision_spec
        spec.status = "failed"
        ctx.set_error("The request could not be interpreted right now — the model did not answer. Try again in a "
                      "moment.")
