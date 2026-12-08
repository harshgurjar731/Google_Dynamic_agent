"""``PipelineContext``: the mutable state passed through every layer of an
orchestration pipeline (agent chat, agent design, workflow planning, workflow revision),
and the emitter of the SSE and progress events the UI timeline draws.

``agent_config`` is a legacy flat shape still read by routes, SSE payloads and the
ontology auto-tagger, so ``AgentSpec.to_config()`` must keep producing it. ``snapshot``
deep-copies ``agent_spec``: a plain copy would make every parallel branch share one
spec and ``merge`` would have nothing to reconcile.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.core.events import SSEEvent
from app.core.specs import AgentSpec, RequirementSpec


@dataclass
class ImageData:
    base64: str
    mime: str = "image/png"


@dataclass
class PipelineContext:
    # request input
    query: str = ""
    agent_id: Optional[str] = None
    conversation_id: Optional[str] = None
    image: Optional[ImageData] = None
    attachments: List[Dict[str, Any]] = field(default_factory=list)
    tier: Optional[str] = None
    cleanup_agent: bool = False
    stream: bool = False
    process_request: Optional[Dict[str, Any]] = None
    guidance_request: Optional[Dict[str, Any]] = None
    # state built up by layers
    agent_config: Optional[Dict[str, Any]] = None
    created_agent_id: Optional[str] = None
    synthesis_result: Optional[Dict[str, Any]] = None
    response_text: Optional[str] = None
    # decision specs
    requirements: Optional[RequirementSpec] = None
    agent_spec: AgentSpec = field(default_factory=AgentSpec)
    workflow_spec: Any = None
    revision_spec: Any = None
    # outputs
    events: List[SSEEvent] = field(default_factory=list)
    result: Any = None
    error: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    client: Any = None
    event_queue: Any = None

    def emit(self, event: str, data: Any) -> None:
        ev = SSEEvent(event=event, data=data)
        self.events.append(ev)
        if self.event_queue is not None:
            self.event_queue.put_nowait(ev)
            return
        try:
            from app import progress

            progress.pipeline_event(event, data if isinstance(data, dict) else {"value": data})
        except Exception:  # noqa: BLE001 - progress never breaks a pipeline
            pass

    def set_layer_summary(self, name: str, summary: Optional[str]) -> None:
        if summary:
            self.metadata.setdefault("_layer_summaries", {})[name] = summary

    def layer_summary(self, name: str) -> Optional[str]:
        return (self.metadata.get("_layer_summaries") or {}).get(name)

    def emit_layer(self, name: str, state: str, ms: Optional[int] = None, summary: Optional[str] = None,
                   error: Optional[str] = None) -> None:
        data: Dict[str, Any] = {"name": name, "state": state}
        if ms is not None:
            data["ms"] = ms
        if summary:
            data["summary"] = summary
        if error:
            data["error"] = error
        if state == "completed":
            usage = (self.metadata.get("_process_usage") or {}).get(name)
            if usage:
                data["process"] = usage
        self.emit("layer", data)

    def set_error(self, msg: str) -> None:
        self.error = msg
        self.emit("error", {"message": msg})

    def snapshot(self) -> "PipelineContext":
        branch = copy.copy(self)
        branch.events = []
        branch.metadata = dict(self.metadata)
        branch.agent_spec = copy.deepcopy(self.agent_spec) if self.agent_spec is not None else AgentSpec()
        return branch

    def merge(self, other: "PipelineContext") -> None:
        if other is None:
            return
        if other.agent_spec is not None:
            if self.agent_spec is None:
                self.agent_spec = AgentSpec()
            self.agent_spec.merge_from(other.agent_spec)
        for name in ("requirements", "workflow_spec", "revision_spec", "agent_config", "created_agent_id",
                     "synthesis_result", "response_text", "error"):
            value = getattr(other, name)
            if value is not None:
                setattr(self, name, value)
        self.events.extend(other.events)
        self.metadata.update(other.metadata)
