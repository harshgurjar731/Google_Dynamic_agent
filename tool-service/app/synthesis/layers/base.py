"""Layer framework for the synthesis pipeline.

The same shape as the backend's ``core/layer.py`` but synchronous on purpose:
a job runs on a worker thread, and every step (a model call, a sandbox
process) blocks anyway. Continuation-passing: each layer calls ``next(ctx)``
or finishes by setting ``ctx.result``.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from app.synthesis.spec import Candidate, SynthesisSpec, Verdict
from app.synthesis.testplan import TestPlan

logger = logging.getLogger(__name__)

EmitFn = Callable[[str, str, Optional[dict]], None]


@dataclass
class SynthesisContext:
    # job inputs
    spec: SynthesisSpec
    profile: Any
    session_factory: Callable[[], Any]
    emit_fn: Optional[EmitFn] = None
    job_id: Optional[str] = None
    started: float = field(default_factory=time.monotonic)
    deadline: Optional[float] = None
    # built up by the layers
    spec_hash: str = ""
    warnings: list[str] = field(default_factory=list)
    plan: Optional[TestPlan] = None
    candidate: Optional[Candidate] = None
    verdict: Optional[Verdict] = None
    best_code: Optional[str] = None
    best_verdict: Optional[Verdict] = None
    arbitration: list[dict[str, Any]] = field(default_factory=list)
    reference_outputs: Optional[dict[str, Any]] = None
    corrections: list[dict[str, Any]] = field(default_factory=list)  # [{case_id, was, now}]
    review: Any = None
    registered: Optional[tuple[int, int, str]] = None  # (tool_id, version_no, status)
    result: Optional[dict[str, Any]] = None

    def emit(self, stage: str, message: str, data: Optional[dict] = None) -> None:
        logger.info("[synth %s] %s: %s", self.job_id or "-", stage, message)
        if self.emit_fn is None:
            return
        try:
            self.emit_fn(stage, message, data)
        except Exception:  # noqa: BLE001 — progress must never break the job
            logger.debug("progress emit failed", exc_info=True)

    def seconds_left(self) -> float:
        if self.deadline is None:
            return float("inf")
        return self.deadline - time.monotonic()

    def finish(self, status: str, message: str, **extra: Any) -> dict[str, Any]:
        self.result = {
            "status": status,
            "tool_name": self.spec.name,
            "purpose": self.spec.purpose,
            "message": message,
            "warnings": list(self.warnings),
            **extra,
        }
        return self.result


Next = Callable[[SynthesisContext], None]


class Layer:
    name = "layer"
    label = "Layer"

    def process(self, ctx: SynthesisContext, next: Next) -> None:  # noqa: A002
        next(ctx)


class Pipeline:
    def __init__(self, layers: list[Layer]):
        self.layers = list(layers)

    def run(self, ctx: SynthesisContext) -> SynthesisContext:
        def step(i: int) -> Next:
            def _next(c: SynthesisContext) -> None:
                if c.result is not None or i >= len(self.layers):
                    return
                layer = self.layers[i]
                c.emit("layer", layer.label, {"layer": layer.name})
                layer.process(c, step(i + 1))

            return _next

        step(0)(ctx)
        return ctx
