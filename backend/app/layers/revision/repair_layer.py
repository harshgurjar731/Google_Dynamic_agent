"""``RevisionRepairLayer``: fixes what the model's edits broke before the user sees them.
Failed operations and newly introduced errors go back to the editor for at most
``MAX_ROUNDS`` rounds; a repair is kept only when strictly better — fewer introduced
errors, or as many with fewer failed operations — and still applies something. Edits
chosen directly in the UI are never second-guessed.
"""
from __future__ import annotations

import copy
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.layer import NextFn
from app.layers.revision.base import RevisionStepLayer

logger = logging.getLogger(__name__)

MAX_ROUNDS = 2
_MAX_OPERATIONS = 25


def _introduced_errors(validation: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [i for i in (validation or {}).get("introduced") or [] if i.get("severity") == "error"]


def _score(outcomes: List[Dict[str, Any]], validation: Optional[Dict[str, Any]]) -> Tuple[int, int]:
    return len(_introduced_errors(validation)), sum(1 for o in outcomes or [] if not o.get("ok"))


def finalise_inputs(proposed: Dict[str, Any]) -> List[str]:
    """Brings the run inputs in line with the steps; returns a note when they changed."""
    from app.workflow_inputs import designer

    try:
        before = copy.deepcopy(proposed.get("input_schema") or [])
        after = designer.finalise_input_schema(before, proposed.get("steps") or [], proposed.get("entry_step"),
                                               proposed.get("variables") or {}, catalogue=designer.registry_catalogue())
        if after == (proposed.get("input_schema") or []):
            return []
        proposed["input_schema"] = after
        added = sorted({f.get("name") for f in after} - {f.get("name") for f in before})
        return ["Run inputs updated to match the edited steps" + (f" (added: {', '.join(added)})" if added else "")
                + "."]
    except Exception as exc:  # noqa: BLE001
        logger.info("run inputs not finalised: %s", exc)
        return []


def prepare(base: Dict[str, Any], operations: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[Dict[str, Any]],
                                                                           List[str], int]:
    from app.workflow_revisions import operations as ops

    res = ops.apply_operations(copy.deepcopy(base), operations, repair=False)
    proposed = res.definition
    notes = ops.normalise(proposed) + [d["message"] for d in ops.dangling_references(proposed)]
    notes += finalise_inputs(proposed)
    return proposed, res.outcomes, notes, len(res.applied)


class RevisionRepairLayer(RevisionStepLayer):
    name = "revision_repair"
    label = "Fix what the edits broke"
    detail = "Send failed edits and new errors back to the editor."

    def should_run(self, ctx: Any) -> bool:
        spec = getattr(ctx, "revision_spec", None)
        return super().should_run(ctx) and not spec.operations_given and spec.proposed is not None

    async def _ask(self, ctx: PipelineContext, outcomes: List[Dict[str, Any]],
                   validation: Optional[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], str]:
        from app import llm_routes
        from app.core.decision import decide, parse_json
        from app.layers.revision.intent_layer import RevisionIntentLayer
        from app.prompts_decisions import REVISION_REPAIR_ADDENDUM
        from app.workflow_revisions.operations import validate_operation_shape

        spec = ctx.revision_spec
        try:
            system, user = RevisionIntentLayer().build_prompt(ctx)
            user += "\n\nYOUR PREVIOUS ATTEMPT AND WHAT WENT WRONG:\n" + json.dumps({
                "your_operations": spec.operations, "what_happened_to_each": outcomes,
                "new_errors": _introduced_errors(validation)}, ensure_ascii=False, default=str)[:12000]
            raw = await decide(ctx.client, llm_routes.route_for("workflow_revision"), system + REVISION_REPAIR_ADDENDUM,
                               user, phase="revision_repair")
            data = parse_json(raw) or {}
            ops = [o for o in data.get("operations") or [] if not validate_operation_shape(o)][:_MAX_OPERATIONS]
            return ops, str(data.get("summary") or "")
        except Exception as exc:  # noqa: BLE001
            logger.info("revision repair call failed: %s", exc)
            return [], ""

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.layers.revision.review_layers import validation_of

        spec = ctx.revision_spec
        validation = await validation_of(spec.base_issues, spec.proposed, ctx.client)
        start = best = _score(spec.outcomes or [], validation)
        if best == (0, 0):
            ctx.set_layer_summary(self.name, "Nothing to repair.")
            return await next(ctx)
        rounds = 0
        for n in range(1, MAX_ROUNDS + 1):
            ctx.emit("status", {"message": f"Fixing what the edits broke (round {n})…"})
            ops, summary = await self._ask(ctx, spec.outcomes or [], validation)
            if not ops:
                break
            proposed, outcomes, notes, applied = prepare(spec.base, ops)
            if not applied:
                break
            new_validation = await validation_of(spec.base_issues, proposed, ctx.client)
            score = _score(outcomes, new_validation)
            if score >= best:
                break
            best, rounds = score, n
            spec.operations, spec.proposed, spec.outcomes, validation = ops, proposed, outcomes, new_validation
            spec.notes = list(notes)
            if summary:
                spec.summary = summary[:600]
            if best == (0, 0):
                break
        if rounds:
            ctx.set_layer_summary(self.name, f"Repaired in {rounds} round(s): {start[0]} → {best[0]} new error(s), "
                                             f"{start[1]} → {best[1]} failed edit(s).")
        else:
            ctx.set_layer_summary(self.name, "Nothing could be improved.")
        return await next(ctx)
