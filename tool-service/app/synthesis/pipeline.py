"""Assemble the code-generation pipeline (G1–G10) and run one job.

The layers are shared by tools and activities; every difference lives in the
profile. `run_synthesis` never raises.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Optional

from app.config import settings
from app.synthesis.layers import (
    BuildLoopLayer,
    IdentityLayer,
    IntakeLayer,
    Pipeline,
    PublishLayer,
    RegisterLayer,
    ReviewGateLayer,
    SynthesisContext,
    TestPlanLayer,
)
from app.synthesis.profiles import get_profile
from app.synthesis.spec import SynthesisSpec

logger = logging.getLogger(__name__)


def code_pipeline() -> Pipeline:
    return Pipeline([
        IntakeLayer(),       # G1
        IdentityLayer(),     # G2
        TestPlanLayer(),     # G3
        BuildLoopLayer(),    # G4–G7
        ReviewGateLayer(),   # G8
        RegisterLayer(),     # G9
        PublishLayer(),      # G10
    ])


def run_synthesis(
    spec: SynthesisSpec,
    session_factory: Callable[[], Any],
    emit: Optional[Callable[[str, str, Optional[dict]], None]] = None,
    job_id: Optional[str] = None,
) -> dict[str, Any]:
    started = time.monotonic()
    ctx = SynthesisContext(
        spec=spec,
        profile=get_profile(spec.purpose),
        session_factory=session_factory,
        emit_fn=emit,
        job_id=job_id,
        started=started,
        deadline=started + float(settings.SYNTHESIS_WALL_CLOCK_SECONDS),
    )
    try:
        code_pipeline().run(ctx)
    except Exception as e:  # noqa: BLE001 — a job result, never an exception
        logger.exception("synthesis job %s crashed", job_id)
        return {
            "status": "failed",
            "tool_name": spec.name,
            "purpose": spec.purpose,
            "message": f"Synthesis error: {type(e).__name__}: {e}",
            "fault": "harness",
            "warnings": list(ctx.warnings),
        }
    if ctx.result is None:
        return {
            "status": "failed",
            "tool_name": spec.name,
            "purpose": spec.purpose,
            "message": "The pipeline ended without a result",
            "fault": "harness",
            "warnings": list(ctx.warnings),
        }
    return ctx.result
