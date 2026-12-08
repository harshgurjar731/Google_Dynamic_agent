"""Two deterministic layers. ``RevisionApplyLayer`` carries the edit operations out on a
copy of the base; ``RevisionNormaliseLayer`` then repairs the invariants the edits left
inconsistent and refreshes the run inputs. Applying does what was asked; normalising
guarantees the planned-workflow invariants whatever was asked — separate promises, so
separate layers.
"""
from __future__ import annotations

import copy
import logging
from typing import Any

from app.core.context import PipelineContext
from app.core.layer import NextFn
from app.layers.revision.base import RevisionStepLayer

logger = logging.getLogger(__name__)


class RevisionApplyLayer(RevisionStepLayer):
    name = "revision_apply"
    label = "Make the edits"
    detail = "Carry out the edit operations on a copy of the workflow."

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.workflow_revisions import operations as ops

        spec = ctx.revision_spec
        operations = spec.operations or []
        res = ops.apply_operations(copy.deepcopy(spec.base), operations, repair=False)
        spec.proposed = res.definition
        spec.outcomes = res.outcomes
        ok = res.applied
        bad = res.failed
        if not spec.summary:
            spec.summary = "; ".join(str(o.get("note") or "") for o in ok if o.get("note"))[:600]
        code_only = bool(spec.code_fixes) and not operations
        if not ok and not code_only:
            reasons = "; ".join(str(o.get("note") or "") for o in bad) or "there was nothing to apply"
            spec.status = "failed"
            ctx.set_error(f"None of the edits could be made: {reasons}")
            return await next(ctx)
        summary = f"{len(ok)} of {len(operations)} edit(s) applied"
        if bad:
            summary += f" — {len(bad)} could not be: " + "; ".join(str(o.get("note") or "") for o in bad)[:300]
        ctx.set_layer_summary(self.name, summary)
        return await next(ctx)


class RevisionNormaliseLayer(RevisionStepLayer):
    name = "revision_normalise"
    label = "Keep the graph whole"
    detail = "Repair links, groups and the entry step; refresh the run inputs."

    def should_run(self, ctx: Any) -> bool:
        return super().should_run(ctx) and ctx.revision_spec.proposed is not None

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.layers.revision.repair_layer import finalise_inputs
        from app.workflow_revisions import operations as ops

        spec = ctx.revision_spec
        notes = ops.normalise(spec.proposed) + [d["message"] for d in ops.dangling_references(spec.proposed)]
        notes += finalise_inputs(spec.proposed)
        spec.notes = list(spec.notes or []) + notes
        ctx.set_layer_summary(self.name, "; ".join(notes)[:500] if notes else "Nothing needed repairing.")
        return await next(ctx)
