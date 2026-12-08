"""G8 Review gate, G9 Register, G10 Publish.

The version hash uses the original request hash, so later identical requests
are reused even when G7 corrected the examples; the corrected examples are
returned to the caller so it can update its own copy of the spec.
"""
from __future__ import annotations

from app import metrics
from app.config import settings
from app.synthesis import registry
from app.synthesis.layers.base import Layer, Next, SynthesisContext
from app.synthesis.layers.build import report_of


class ReviewGateLayer(Layer):
    name = "review"
    label = "Decide on approval"

    def process(self, ctx: SynthesisContext, next: Next) -> None:  # noqa: A002
        ctx.review = ctx.profile.review(ctx.spec, ctx.verdict, ctx.plan,
                                        auto_approve_enabled=bool(settings.AUTO_APPROVE_DYNAMIC_TOOLS))
        if ctx.review.auto_approve:
            ctx.emit("review", f"auto-approved: {ctx.review.reason}")
        else:
            ctx.emit("review", f"held for review: {ctx.review.reason}")
        next(ctx)


class RegisterLayer(Layer):
    name = "register"
    label = "Register the version"

    def process(self, ctx: SynthesisContext, next: Next) -> None:  # noqa: A002
        status = "approved" if ctx.review.auto_approve else "pending_approval"
        report = report_of(ctx)
        report["review"] = ctx.review.to_dict()
        db = ctx.session_factory()
        try:
            record = registry.create_version(
                db, ctx.spec, ctx.best_code or "", status=status, report=report,
                test_plan=ctx.plan.to_dict() if ctx.plan else None,
                review_required=ctx.review.review_required, spec_hash=ctx.spec_hash,
            )
            ctx.registered = (record.id, record.version_no, record.status)
        except registry.RegistrationError as e:
            ctx.finish("failed", f"Verified, but registration failed: {e}", fault="harness",
                       best_code=ctx.best_code, report=report)
            return
        finally:
            db.close()
        ctx.emit("register", f"registered version {ctx.registered[1]} ({ctx.registered[2]})")
        next(ctx)


class PublishLayer(Layer):
    name = "publish"
    label = "Publish the result"

    def process(self, ctx: SynthesisContext, next: Next) -> None:  # noqa: A002
        tool_id, version_no, status = ctx.registered
        metrics.incr(f"synthesis.{ctx.spec.purpose}.{status}")
        full = report_of(ctx)
        slim = {k: full[k] for k in ("history", "model", "weak_plan", "elapsed_seconds", "warnings", "corrected_examples")}
        message = "Built, verified and approved" if status == "approved" else "Built and verified; awaiting approval"
        ctx.finish(
            status,
            message,
            tool_id=tool_id,
            version=version_no,
            review_required=bool(ctx.review.review_required),
            review_reason=ctx.review.reason,
            input_schema=ctx.spec.input_schema,
            output_schema=ctx.spec.output_schema,
            corrected_examples=list(ctx.corrections),
            examples=[e.to_dict() for e in ctx.spec.examples],
            report=slim,
        )
        next(ctx)
