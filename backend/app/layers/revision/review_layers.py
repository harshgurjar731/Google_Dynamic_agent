"""What the user reviews before anything is saved. ``RevisionValidationLayer`` runs the
publish-time checks and says what the change fixes and introduces; ``RevisionDiffLayer``
computes the semantic diff; ``RevisionProposalLayer`` always records the turn — including
clarifications and failures, so the user always learns what happened. Issue identity is
the pair (code, step_id).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn
from app.layers.revision.base import RevisionStepLayer

logger = logging.getLogger(__name__)


def _issue_key(issue: Dict[str, Any]) -> Tuple[Any, Any]:
    return issue.get("code"), issue.get("step_id")


async def validation_of(base_issues: Optional[List[Dict[str, Any]]], proposed: Optional[Dict[str, Any]],
                        client: Any = None) -> Dict[str, Any]:
    from pydantic import ValidationError

    from app.services.workflow_engine.models import WorkflowDefinition
    from app.services.workflow_engine.rule_validation import validate_with_rules

    try:
        definition = WorkflowDefinition.model_validate(proposed or {})
    except ValidationError as exc:
        err = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(p) for p in err.get("loc") or [])
        issue = {"severity": "error", "code": "workflow.malformed",
                 "message": f"The edited workflow is malformed — {loc}: {err.get('msg')}"}
        return {"valid": False, "malformed": True, "issues": [issue], "error_count": 1, "warning_count": 0,
                "introduced": [issue], "resolved": []}
    res = await validate_with_rules(definition, client)
    issues = [i.model_dump() for i in res.issues]
    base_keys = {_issue_key(i) for i in base_issues or []}
    new_keys = {_issue_key(i) for i in issues}
    return {"valid": res.valid, "issues": issues, "error_count": res.error_count, "warning_count": res.warning_count,
            "introduced": [i for i in issues if _issue_key(i) not in base_keys],
            "resolved": [i for i in base_issues or [] if _issue_key(i) not in new_keys]}


class RevisionValidationLayer(RevisionStepLayer):
    name = "revision_validation"
    label = "Check it still runs"
    detail = "Run the publish-time checks on the proposal."

    def should_run(self, ctx: Any) -> bool:
        return super().should_run(ctx) and ctx.revision_spec.proposed is not None

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        spec = ctx.revision_spec
        v = await validation_of(spec.base_issues, spec.proposed, ctx.client)
        spec.validation = v
        if v.get("malformed"):
            ctx.set_layer_summary(self.name, "The edits produced a malformed workflow.")
            return await next(ctx)
        fixed = sum(1 for i in v["resolved"] if i.get("severity") == "error")
        added = sum(1 for i in v["introduced"] if i.get("severity") == "error")
        summary = "Valid" if v["valid"] else f"{v['error_count']} error(s)"
        summary += f", {v['warning_count']} warning(s)"
        if fixed:
            summary += f" — fixes {fixed} error(s)"
        if added:
            summary += f" — introduces {added} error(s)"
        ctx.set_layer_summary(self.name, summary)
        return await next(ctx)


class RevisionDiffLayer(RevisionStepLayer):
    name = "revision_diff"
    label = "Compare"
    detail = "Show what the change does to the workflow."

    def should_run(self, ctx: Any) -> bool:
        return super().should_run(ctx) and ctx.revision_spec.proposed is not None

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.workflow_revisions.diff import diff_definitions

        spec = ctx.revision_spec
        spec.diff = diff_definitions(spec.base, spec.proposed)
        if not spec.diff.get("changed"):
            spec.status = "failed"
            ctx.set_error("That would not change the workflow — it already works that way.")
            return await next(ctx)
        st = spec.diff.get("stats") or {}
        parts = [f"{st[k]} {label}" for k, label in (("added", "added"), ("removed", "removed"),
                                                      ("modified", "modified"), ("edges", "link change(s)"),
                                                      ("inputs", "input change(s)")) if st.get(k)]
        ctx.set_layer_summary(self.name, ", ".join(parts) or "Changed.")
        return await next(ctx)


def _plan_record(spec: Any) -> Dict[str, Any]:
    items = [{k: v for k, v in it.items() if k not in ("op_index", "fix_index")}
             for it in getattr(spec, "plan_items", None) or []]
    fixes = [{"tool_name": f.get("tool_name"), "version": f.get("version"), "tool_id": f.get("tool_id"),
              "created": bool(f.get("created"))} for f in spec.code_fixes or []]
    return {"items": items, "code_fixes": fixes}


class RevisionProposalLayer(Layer):
    name = "revision_proposal"
    label = "Prepare the proposal"
    detail = "Record this turn for your review."

    def should_run(self, ctx: Any) -> bool:
        spec = getattr(ctx, "revision_spec", None)
        return self.enabled and spec is not None and spec.base is not None

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.workflow_revisions import fix_plan, store

        spec = ctx.revision_spec
        if ctx.error and spec.status == "proposed":
            spec.status = "failed"
        items = getattr(spec, "plan_items", None) or []
        try:
            if spec.status == "proposed":
                v = spec.validation or {}
                if any(it["id"] == "validate" for it in items):
                    fix_plan.mark(ctx, spec, "validate", "completed", "Valid." if v.get("valid") else
                                  f"{v.get('error_count', 0)} error(s) remain — see the issues.")
                    fix_plan.mark(ctx, spec, "propose", "completed", "Ready for your review.")
            else:
                for it in items:
                    if it.get("status") in ("pending", "in_progress") and it["id"] != "propose":
                        fix_plan.mark(ctx, spec, it["id"], "skipped")
                if any(it["id"] == "propose" for it in items):
                    fix_plan.mark(ctx, spec, "propose", "failed", ctx.error or spec.clarification)
        except Exception as exc:  # noqa: BLE001
            logger.debug("plan marks skipped: %s", exc)
        notes = [str(o.get("note")) for o in spec.outcomes or [] if not o.get("ok")] + list(spec.notes or [])
        rec = await asyncio.to_thread(
            store.create_revision, spec.workflow_name, spec.instruction, spec.origin, spec.focus_step_ids,
            status=spec.status, base_hash=spec.base_hash, summary=spec.summary or "",
            clarification=spec.clarification, reasoning=spec.reasoning, operations=spec.operations, notes=notes,
            diff=spec.diff, validation=spec.validation,
            proposed_definition=spec.proposed if spec.status == "proposed" else None,
            error=ctx.error if spec.status == "failed" else None, plan=_plan_record(spec))
        spec.revision_id = rec.get("id")
        ctx.emit("revision_proposed", {"id": spec.revision_id, "status": spec.status})
        ctx.set_layer_summary(self.name, {"proposed": "Ready for your review.",
                                          "needs_clarification": "Asked a clarifying question."}.get(
            spec.status, "Could not produce a change."))
        return await next(ctx)
