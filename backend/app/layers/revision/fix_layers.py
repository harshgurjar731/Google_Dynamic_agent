"""The layers that turn a Refine-with-AI turn into a planned fix: read the failed run,
publish the fix plan, then rebuild each activity whose code is at fault and pin the
proposal to the fixed versions.

Workflows are not re-pinned here, only the proposal (``update_workflows=False``);
applying it adopts the new version. The code-fix layer runs after the edits are applied
and repaired, so the pins land on the final proposal. A failed fix never loses the
proposal.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional

from app.core.context import PipelineContext
from app.core.layer import NextFn
from app.layers.revision.base import RevisionStepLayer

logger = logging.getLogger(__name__)


class RevisionDiagnosisLayer(RevisionStepLayer):
    name = "revision_diagnosis"
    label = "Read the failed run"
    detail = "Find where the last run failed and why."

    def should_run(self, ctx: Any) -> bool:
        return super().should_run(ctx) and not ctx.revision_spec.operations_given

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.workflow_revisions import fix_plan

        spec = ctx.revision_spec
        ctx.emit("status", {"message": "Reading the last run…"})
        spec.diagnosis = await fix_plan.diagnose(spec.workflow_name, spec.base, spec.execution_id)
        d = spec.diagnosis or {}
        if d.get("execution_id") and d.get("failed_steps"):
            ids = ", ".join(s.get("step_id") for s in d["failed_steps"])
            ctx.set_layer_summary(self.name, f"Run failed at {ids}: {str(d.get('error') or '')[:160]}")
        else:
            ctx.set_layer_summary(self.name, "No failed run to fix — working from the instruction.")
        return await next(ctx)


class RevisionPlanLayer(RevisionStepLayer):
    name = "revision_plan"
    label = "Plan the fix"
    detail = "List the workflow edits and code fixes this turn will make."

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.workflow_revisions import fix_plan

        spec = ctx.revision_spec
        items = fix_plan.build_plan(spec)
        spec.plan_items = items  # type: ignore[attr-defined]
        spec.plan = {"items": items}
        fix_plan.publish(ctx, spec)
        n_ops, n_fix = len(spec.operations or []), len(spec.code_fixes or [])
        ctx.set_layer_summary(self.name, f"{n_ops} workflow edit(s) and {n_fix} code fix(es)" if n_ops or n_fix
                              else "Nothing to change.")
        return await next(ctx)


def _parse_input(preview: Any) -> Optional[Dict[str, Any]]:
    try:
        value = json.loads(preview) if isinstance(preview, str) else preview
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def pin_version(proposed: Dict[str, Any], tool_name: str, version: Any) -> List[str]:
    changed = []
    for s in (proposed or {}).get("steps") or []:
        cfg = s.get("config") or {}
        if s.get("type") == "tool" and cfg.get("tool_name") == tool_name:
            cfg["tool_version"] = version
            s["config"] = cfg
            changed.append(s.get("id"))
    return changed


class RevisionCodeFixLayer(RevisionStepLayer):
    name = "revision_code_fix"
    label = "Fix activity code"
    detail = "Rebuild and test each activity whose code is at fault."

    async def _rebuild(self, ctx: PipelineContext, spec: Any, fix: Dict[str, Any]) -> Dict[str, Any]:
        from app.services import code_rebuild
        from app.workflow_revisions import fix_plan

        name = fix["tool_name"]
        failed = next((s for s in (spec.diagnosis or {}).get("failed_steps") or []
                       if s.get("tool_name") == name or s.get("step_id") == fix.get("step_id")), {})
        tool_id = failed.get("tool_id")
        if not tool_id:
            version = next((((s.get("config") or {}).get("tool_version")) for s in (spec.proposed or {}).get("steps")
                            or [] if (s.get("config") or {}).get("tool_name") == name), None)
            rec = await fix_plan._activity_record(name, version)
            tool_id = (rec or {}).get("id")
        if not tool_id:
            return {"ok": False, "note": f"Activity '{name}' was not found on the tool service."}
        comment = str(fix.get("change") or "") + (f"\n\nWhy: {fix['problem']}" if fix.get("problem") else "")
        last = [0.0]

        def on_event(event: Dict[str, Any]) -> None:
            now = time.monotonic()
            if isinstance(event, dict) and event.get("message") and now - last[0] >= 0.5:
                last[0] = now
                ctx.emit("status", {"message": f"{name}: {str(event['message'])[:200]}"})

        try:
            res = await code_rebuild.rebuild_from_failure(tool_id, failed.get("error"), comment,
                                                          _parse_input(failed.get("input_preview")),
                                                          update_workflows=False, on_event=on_event)
        except code_rebuild.RebuildError as exc:
            return {"ok": False, "note": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "note": f"{type(exc).__name__}: {exc}"[:400]}
        status = (res or {}).get("status")
        if status in ("approved", "pending_approval"):
            steps = pin_version(spec.proposed, name, res.get("version"))
            fix.update({"tool_id": res.get("tool_id"), "version": res.get("version"), "created": True})
            note = f"Version v{res.get('version')} built and tested"
            if status == "pending_approval":
                note += " (waiting for approval before it can run)"
            note += f"; {', '.join(steps) or 'its steps'} will use it when you apply."
            return {"ok": True, "note": note}
        return {"ok": False, "note": str((res or {}).get("message") or "The rebuild did not pass its checks.")}

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.layers.revision.review_layers import validation_of
        from app.workflow_revisions import fix_plan

        spec = ctx.revision_spec
        for o in spec.outcomes or []:
            item = fix_plan.item_for(spec, op_index=o.get("index"))
            if item:
                fix_plan.mark(ctx, spec, item, "completed" if o.get("ok") else "failed", o.get("note"))
        for it in getattr(spec, "plan_items", None) or []:
            if it.get("kind") == "edit" and it.get("status") == "pending":
                fix_plan.mark(ctx, spec, it["id"], "completed")
        fixes = spec.code_fixes or []
        if not fixes:
            ctx.set_layer_summary(self.name, "No activity code needed changing.")
            return await next(ctx)
        if spec.proposed is None:
            import copy

            spec.proposed = copy.deepcopy(spec.base)
        built, problems = 0, []
        for i, fix in enumerate(fixes):
            item = fix_plan.item_for(spec, fix_index=i)
            fix_plan.mark(ctx, spec, item, "in_progress", "Revising the specification and rebuilding…")
            r = await self._rebuild(ctx, spec, fix)
            fix_plan.mark(ctx, spec, item, "completed" if r["ok"] else "failed", r["note"])
            if r["ok"]:
                built += 1
            else:
                problems.append(f"{fix.get('tool_name')}: {r['note']}")
        if built:
            spec.validation = await validation_of(spec.base_issues, spec.proposed, ctx.client)
        elif not spec.operations:
            spec.status = "failed"
            ctx.set_error("The activity code could not be fixed: " + "; ".join(problems)[:600])
        spec.plan = {**(spec.plan or {}), "code_fixes": [f for f in fixes if f.get("created")]}
        ctx.set_layer_summary(self.name, f"{built} of {len(fixes)} activity fix(es) built and tested.")
        return await next(ctx)
