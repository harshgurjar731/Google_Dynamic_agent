"""``Pipeline``: chains layers onion-style, announces the manifest and each layer's
state to the UI, traces the run, groups layers into stages and supports bounded
backtracking (a "rewind" to an earlier, side-effect-free layer).

A layer counts as finished at handoff (when it calls ``next``), not when ``process``
returns: a wrapping layer returns only after the whole rest of the pipeline ran. Layer
spans are detached children of the pipeline span, so traces read as a sequence.
Closures capture ``layer`` and ``chain`` through a factory to avoid late binding.
"""
from __future__ import annotations

import copy
import logging
import time
from typing import Any, Callable, Dict, List, Optional, Union

from opentelemetry import context as otel_context
from opentelemetry import trace as otel_trace

from app.core import stages
from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn
from app.core.stages import MAX_REWINDS, REPAIR_ISSUES_KEY, REWIND_COUNT_KEY, REWIND_KEY, Stage

logger = logging.getLogger(__name__)


class Pipeline:
    def __init__(self, name: str = "pipeline", layers: Optional[List[Union[Layer, Stage]]] = None):
        self.name = name
        self.layers: List[Layer] = []
        self.stages: List[Stage] = []
        self._entries: List[Union[Layer, Stage]] = []
        for item in layers or []:
            self.add(item)

    # ------------------------------------------------------------------ registration
    def _index(self, name: str) -> int:
        for i, layer in enumerate(self.layers):
            if layer.name == name:
                return i
        return -1

    def _stage_of(self, name: str) -> Optional[Stage]:
        for st in self.stages:
            if any(layer.name == name for layer in st.layers):
                return st
        return None

    def add(self, item: Union[Layer, Stage], before: Optional[str] = None, after: Optional[str] = None) -> "Pipeline":
        anchor = before or after
        if isinstance(item, Stage):
            self.stages.append(item)
            self._entries.append(item)
            self.layers.extend(item.layers)
            return self
        if anchor:
            idx = self._index(anchor)
            if idx < 0:
                logger.warning("Pipeline %s: anchor %s not found; appending %s", self.name, anchor, item.name)
            else:
                pos = idx if before else idx + 1
                self.layers.insert(pos, item)
                st = self._stage_of(anchor)
                if st is not None:
                    spos = next(i for i, l in enumerate(st.layers) if l.name == anchor)
                    st.layers.insert(spos if before else spos + 1, item)
                else:
                    eidx = next((i for i, e in enumerate(self._entries) if getattr(e, "name", None) == anchor),
                                len(self._entries) - 1)
                    self._entries.insert(eidx if before else eidx + 1, item)
                return self
        self.layers.append(item)
        self._entries.append(item)
        return self

    def remove(self, name: str) -> "Pipeline":
        self.layers = [l for l in self.layers if l.name != name]
        for st in self.stages:
            st.layers = [l for l in st.layers if l.name != name]
        self._entries = [e for e in self._entries if getattr(e, "name", None) != name]
        return self

    def manifest(self) -> List[Dict[str, Any]]:
        return [e.describe() for e in self._entries]

    def flat_manifest(self) -> List[Dict[str, Any]]:
        return [l.describe() for l in self.layers]

    # ------------------------------------------------------------------ execution
    async def execute(self, ctx: PipelineContext) -> PipelineContext:
        from app.observability import tracing

        attrs = {"app.pipeline.name": self.name, "app.pipeline.layers": [l.name for l in self.layers],
                 "app.query": ctx.query, "app.tier": ctx.tier, "app.agent_id": ctx.agent_id,
                 "app.conversation_id": ctx.conversation_id, "app.stream": bool(ctx.stream)}
        with tracing.rule_tally() as tally:
            with tracing.span(f"pipeline {self.name}", "pipeline",
                              attrs={k: v for k, v in attrs.items() if v is not None}) as span:
                result = await self._execute(ctx, span)
                out = {"app.created_agent_id": result.created_agent_id, "app.response": result.response_text,
                       "app.result": result.result, "app.error": result.error,
                       "app.workflow_spec": result.workflow_spec, **tracing.tally_attrs(tally)}
                tracing.set_attrs(span, {k: v for k, v in out.items() if v is not None})
                if result.error:
                    tracing.mark_error(span, result.error, error_type="pipeline_failed")
                return result

    async def _execute(self, ctx: PipelineContext, pipeline_span: Any = None) -> PipelineContext:
        from app.observability import tracing

        ctx.emit("pipeline", {"layers": self.manifest()})
        layers = list(self.layers)
        stage_of = {l.name: st for st in self.stages for l in st.layers}
        stage_runs: Dict[str, Dict[str, Any]] = {}
        snapshots: Dict[str, Dict[str, Any]] = {}

        def stage_start(name: str) -> None:
            st = stage_of.get(name)
            if st is None:
                return
            run = stage_runs.get(st.name)
            if run is None:
                stage_runs[st.name] = {"t0": time.monotonic(), "settled": set(), "failed": False}
                ctx.emit_layer(st.name, "active")

        def stage_settle(name: str, state: str) -> None:
            st = stage_of.get(name)
            if st is None:
                return
            run = stage_runs.setdefault(st.name, {"t0": time.monotonic(), "settled": set(), "failed": False})
            run["settled"].add(name)
            if state == "failed":
                run["failed"] = True
            if all(l.name in run["settled"] for l in st.layers) and not run.get("done"):
                run["done"] = True
                ctx.emit_layer(st.name, "failed" if run["failed"] else "completed",
                               ms=int((time.monotonic() - run["t0"]) * 1000))

        def reset_stages(from_index: int) -> None:
            names = {l.name for l in layers[from_index:]}
            for st in self.stages:
                if any(l.name in names for l in st.layers):
                    stage_runs.pop(st.name, None)

        def snapshot(layer: Layer, c: PipelineContext) -> None:
            try:
                meta = copy.deepcopy(c.metadata)
            except Exception:  # noqa: BLE001 - values that cannot be copied are kept by reference
                meta = dict(c.metadata)
            try:
                spec = copy.deepcopy(c.workflow_spec)
            except Exception:  # noqa: BLE001
                spec = c.workflow_spec
            snapshots[layer.name] = {"workflow_spec": spec, "metadata": meta}

        def restore(name: str, c: PipelineContext) -> None:
            snap = snapshots[name]
            keep = {k: c.metadata.get(k) for k in (REPAIR_ISSUES_KEY, REWIND_COUNT_KEY) if k in c.metadata}
            try:
                c.workflow_spec = copy.deepcopy(snap["workflow_spec"])
            except Exception:  # noqa: BLE001
                c.workflow_spec = snap["workflow_spec"]
            try:
                c.metadata = copy.deepcopy(snap["metadata"])
            except Exception:  # noqa: BLE001
                c.metadata = dict(snap["metadata"])
            c.metadata.update(keep)

        async def rewind(c: PipelineContext, current: str) -> Optional[PipelineContext]:
            request = c.metadata.pop(REWIND_KEY, None) or {}
            issues: Dict[str, List[str]] = request.get("issues") or {}
            candidates = [i for i, l in enumerate(layers) if l.name in issues and l.name in snapshots]
            if not candidates:
                return None
            count = int(c.metadata.get(REWIND_COUNT_KEY) or 0)
            if count >= MAX_REWINDS:
                return None
            target = min(candidates)
            target_name = layers[target].name
            restore(target_name, c)
            c.metadata[REWIND_COUNT_KEY] = count + 1
            repair = c.metadata.setdefault(REPAIR_ISSUES_KEY, {})
            for lname, lissues in issues.items():
                repair.setdefault(lname, [])
                repair[lname] = list(dict.fromkeys(repair[lname] + list(lissues)))
            reset = [l.name for l in layers[target:]]
            reset_stages(target)
            total = sum(len(v) for v in issues.values())
            c.emit("rewind", {"to": target_name, "from": request.get("from") or current, "round": count + 1,
                              "reason": request.get("reason") or "",
                              "issues": {k: list(v)[:10] for k, v in issues.items()}, "reset": reset})
            c.emit("status", {"message": f"Going back to fix {total} problem(s) found by the checks "
                                         f"(round {count + 1} of {MAX_REWINDS})…"})
            return await chain[target](c)

        async def terminal(c: PipelineContext) -> PipelineContext:
            return c

        chain: List[NextFn] = [terminal] * (len(layers) + 1)

        def make_next(i: int) -> NextFn:
            layer = layers[i]

            async def _next(c: PipelineContext) -> PipelineContext:
                downstream = chain[i + 1]
                if not layer.should_run(c):
                    c.emit_layer(layer.name, "skipped")
                    stage_settle(layer.name, "skipped")
                    tracing.event_span(f"layer {layer.name}", "layer", {"app.layer.name": layer.name,
                                                                         "app.layer.state": "skipped"})
                    return await downstream(c)
                if getattr(layer, "rewindable", False):
                    snapshot(layer, c)
                stage_start(layer.name)
                c.emit_layer(layer.name, "active")
                started = time.monotonic()
                span = tracing.start_detached(f"layer {layer.name}", "layer",
                                              {"app.layer.name": layer.name,
                                               "app.layer.stage": getattr(stage_of.get(layer.name), "name", None)},
                                              parent_span=pipeline_span)
                token = otel_context.attach(otel_trace.set_span_in_context(span))
                logs = tracing.begin_logs()
                settled = {"done": False}

                def settle(state: str, error: Optional[str] = None) -> None:
                    if settled["done"]:
                        return
                    settled["done"] = True
                    ms = int((time.monotonic() - started) * 1000)
                    summary = c.layer_summary(layer.name)
                    c.emit_layer(layer.name, state, ms=ms, summary=summary, error=error)
                    stage_settle(layer.name, state)
                    tracing.set_attrs(span, {"app.layer.state": state, "app.layer.summary": summary,
                                             "app.duration_ms": ms})
                    if state == "failed":
                        tracing.mark_error(span, error or "layer failed", error_type="layer_failed")
                    tracing.finish_logs(span, logs)
                    try:
                        span.end()
                    except Exception:  # noqa: BLE001
                        pass

                async def handoff(inner: PipelineContext) -> PipelineContext:
                    settle("completed")
                    detach()
                    ptoken = (otel_context.attach(otel_trace.set_span_in_context(pipeline_span))
                              if pipeline_span is not None else None)
                    try:
                        if inner.metadata.get(REWIND_KEY, {}).get("from") == layer.name:
                            rewound = await rewind(inner, layer.name)
                            if rewound is not None:
                                return rewound
                        return await downstream(inner)
                    finally:
                        if ptoken is not None:
                            otel_context.detach(ptoken)

                detached = {"done": False}

                def detach() -> None:
                    if not detached["done"]:
                        detached["done"] = True
                        try:
                            otel_context.detach(token)
                        except Exception:  # noqa: BLE001
                            pass

                try:
                    result = await layer.process(c, handoff)
                except Exception as exc:
                    settle("failed", str(exc) or type(exc).__name__)
                    detach()
                    raise
                result = result if result is not None else c
                handed_off = settled["done"]
                settle("completed")
                detach()
                if not handed_off and result.metadata.get(REWIND_KEY, {}).get("from") == layer.name:
                    rewound = await rewind(result, layer.name)
                    if rewound is not None:
                        return rewound
                return result

            return _next

        for i in range(len(layers) - 1, -1, -1):
            chain[i] = make_next(i)
        return await chain[0](ctx)
