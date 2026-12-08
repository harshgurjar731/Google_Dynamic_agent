"""``Layer`` (a middleware-style pipeline step) and ``ParallelGroup``, which runs several
layers at once on snapshots of the context and merges them back in declared order.

A failing branch is contained: its decision is missing and later fallbacks fill it.
Branches emit to the shared context so progress is live, and each branch's summary is
read before merging because merging happens only after the whole group settles.
"""
from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable, Dict, List, Optional

from app.core.context import PipelineContext

logger = logging.getLogger(__name__)

NextFn = Callable[[PipelineContext], Awaitable[PipelineContext]]


class Layer(ABC):
    name: str = "layer"
    enabled: bool = True
    label: Optional[str] = None
    detail: Optional[str] = None
    timeline: bool = True

    def describe(self) -> Dict[str, Any]:
        return {"name": self.name, "label": self.label or self.name.replace("_", " ").title(),
                "detail": self.detail, "hidden": not self.timeline}

    @abstractmethod
    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        ...

    def should_run(self, ctx: PipelineContext) -> bool:
        return self.enabled


async def _noop_next(ctx: PipelineContext) -> PipelineContext:
    return ctx


class ParallelGroup(Layer):
    def __init__(self, name: str, layers: List[Layer], label: Optional[str] = None, detail: Optional[str] = None):
        self.name = name
        self.layers = list(layers)
        self.label = label
        self.detail = detail

    def describe(self) -> Dict[str, Any]:
        out = super().describe()
        out["concurrent"] = [child.describe() for child in self.layers]
        return out

    async def _run_one(self, layer: Layer, ctx: PipelineContext) -> Optional[PipelineContext]:
        from app.observability import tracing

        if not layer.should_run(ctx):
            ctx.emit_layer(layer.name, "skipped")
            return None
        ctx.emit_layer(layer.name, "active")
        branch = ctx.snapshot()
        branch.event_queue = ctx.event_queue
        started = time.monotonic()
        attrs = {"app.layer.name": layer.name, "app.layer.group": self.name,
                 "app.layer.label": layer.describe().get("label")}
        with tracing.span(f"layer {layer.name}", "layer", attrs=attrs, record_errors=False) as span:
            try:
                result = await layer.process(branch, _noop_next)
            except Exception as exc:  # noqa: BLE001 - a branch never fails the group
                logger.exception("Parallel layer %s failed", layer.name)
                ctx.emit_layer(layer.name, "failed", ms=int((time.monotonic() - started) * 1000), error=str(exc))
                tracing.mark_error(span, exc)
                return None
        result = result or branch
        summary = result.layer_summary(layer.name)
        ctx.emit_layer(layer.name, "completed", ms=int((time.monotonic() - started) * 1000), summary=summary)
        return result

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        started = time.monotonic()
        ctx.emit_layer(self.name, "active")
        results = await asyncio.gather(*(self._run_one(layer, ctx) for layer in self.layers))
        for res in results:
            if res is not None:
                ctx.merge(res)
        ctx.emit_layer(self.name, "completed", ms=int((time.monotonic() - started) * 1000))
        return await next(ctx)
