"""G1 Intake and G2 Identity.

Intake rejects an unimplementable spec before any model call: a contradictory
spec sent into the repair loop makes the model "fix" code against a target
that cannot be hit, which then reads as a code defect.

Identity reuses a version built from this exact spec. It matches the stored
spec's hash or the report's `request_hash` (the hash before G7 corrections),
so a spec whose examples G7 corrected is still recognised.
"""
from __future__ import annotations

import json

from app.config import settings
from app.synthesis import registry
from app.synthesis.layers.base import Layer, Next, SynthesisContext


def _request_hash(record) -> str | None:
    try:
        report = json.loads(record.report_json or "{}")
    except ValueError:
        return None
    return report.get("request_hash") if isinstance(report, dict) else None


class IntakeLayer(Layer):
    name = "intake"
    label = "Validate the specification"

    def process(self, ctx: SynthesisContext, next: Next) -> None:  # noqa: A002
        issues, warnings = ctx.profile.validate_spec(ctx.spec, strict=bool(settings.STRICT_ACTIVITY_SPEC))
        for w in warnings:
            ctx.warnings.append(w)
            ctx.emit("warning", w)
        if issues:
            ctx.finish(
                "spec_invalid",
                "The specification cannot be implemented as written: " + "; ".join(issues),
                fault="spec",
                issues=issues,
            )
            return
        next(ctx)


class IdentityLayer(Layer):
    name = "identity"
    label = "Check for an existing build"

    def process(self, ctx: SynthesisContext, next: Next) -> None:  # noqa: A002
        ctx.spec_hash = ctx.spec.content_hash()
        db = ctx.session_factory()
        try:
            for row in registry.versions_of(db, ctx.spec.name):
                stored = registry.spec_of(row)
                if stored.content_hash() != ctx.spec_hash and _request_hash(row) != ctx.spec_hash:
                    continue
                if row.status == "approved":
                    if not row.is_active:
                        registry.activate(db, row)
                    ctx.registered = (row.id, row.version_no, row.status)
                    ctx.emit("identity", f"reusing version {row.version_no}")
                    ctx.finish("approved", "Already built from this specification", reused=True,
                               tool_id=row.id, version=row.version_no)
                    return
                if row.status == "pending_approval":
                    ctx.registered = (row.id, row.version_no, row.status)
                    ctx.finish("pending_approval", "Built from this specification and awaiting approval",
                               reused=True, tool_id=row.id, version=row.version_no,
                               review_required=bool(row.review_required))
                    return
                # rejected: rebuild
        finally:
            db.close()
        next(ctx)
