"""Provider-neutral interfaces and value types.

Every adapter implements these Protocols and returns these dataclasses, so business
code never depends on Google SDK types. ``ToolCall.arguments`` stays a JSON
*string* (the chat loop and execution layer ``json.loads`` it). ``ChatResult.content``
may be a chunk list when thinking is present; never flatten it here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional, Protocol, Union, runtime_checkable

Content = Union[str, List[Dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON string


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: str
    content: Content = ""
    name: Optional[str] = None
    tool_call_id: Optional[str] = None
    tool_calls: Optional[List[ToolCall]] = None


@dataclass(frozen=True, slots=True)
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True, slots=True)
class ChatResult:
    id: str
    model: str
    content: Content = ""
    thinking: str = ""
    tool_calls: List[ToolCall] = field(default_factory=list)
    finish_reason: str = "stop"
    usage: Usage = field(default_factory=Usage)
    server_entries: List[Dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ToolCallDelta:
    index: int
    id: Optional[str] = None
    name: Optional[str] = None
    arguments: str = ""


@dataclass(frozen=True, slots=True)
class ChatChunk:
    content_delta: str = ""
    thinking_delta: str = ""
    tool_call_deltas: List[ToolCallDelta] = field(default_factory=list)
    finish_reason: Optional[str] = None
    usage: Optional[Usage] = None
    server_entry: Optional[Dict[str, Any]] = None


@dataclass(frozen=True, slots=True)
class OcrPage:
    index: int
    markdown: str
    width: Optional[float] = None
    height: Optional[float] = None


@dataclass(frozen=True, slots=True)
class OcrResult:
    pages: List[OcrPage]
    model: str
    pages_processed: int = 0
    doc_size_bytes: int = 0


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    language: Optional[str] = None
    segments: List[Dict[str, Any]] = field(default_factory=list)
    model: str = ""


@dataclass(frozen=True, slots=True)
class ModerationVerdict:
    blocked: bool
    scores: Dict[str, float] = field(default_factory=dict)
    categories_hit: List[str] = field(default_factory=list)
    source: str = "gemini"


@dataclass(frozen=True, slots=True)
class SpanRecord:
    trace_id: str
    span_id: str
    name: str
    start_ns: int = 0
    end_ns: int = 0
    parent_span_id: Optional[str] = None
    status: str = "OK"
    attributes: Dict[str, Any] = field(default_factory=dict)
    events: List[Dict[str, Any]] = field(default_factory=list)
    logs: List[Dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class TraceSummary:
    trace_id: str
    name: str
    start_ns: int = 0
    end_ns: int = 0
    status: str = "OK"
    attributes: Dict[str, Any] = field(default_factory=dict)
    span_count: int = 0


# --------------------------------------------------------------------------- protocols
@runtime_checkable
class LLMPort(Protocol):
    async def complete(self, ctx: Any, request: Dict[str, Any]) -> ChatResult: ...

    def stream(self, ctx: Any, request: Dict[str, Any]) -> AsyncIterator[ChatChunk]: ...


@runtime_checkable
class AgentRegistryPort(Protocol):
    def create(self, ctx: Any, **fields: Any) -> Dict[str, Any]: ...

    def get(self, ctx: Any, agent_id: str) -> Dict[str, Any]: ...

    def update(self, ctx: Any, agent_id: str, **fields: Any) -> Dict[str, Any]: ...

    def delete(self, ctx: Any, agent_id: str) -> None: ...

    def list(self, ctx: Any, page: int = 0, page_size: int = 100) -> List[Dict[str, Any]]: ...


@runtime_checkable
class AgentRuntimePort(Protocol):
    async def run_turn(self, ctx: Any, agent: Dict[str, Any], messages: List[Dict[str, Any]], **overrides: Any) -> ChatResult: ...

    def stream_turn(self, ctx: Any, agent: Dict[str, Any], messages: List[Dict[str, Any]], **overrides: Any) -> AsyncIterator[ChatChunk]: ...


@runtime_checkable
class ConversationPort(Protocol):
    async def start(self, ctx: Any, **kwargs: Any) -> Dict[str, Any]: ...

    async def append(self, ctx: Any, conversation_id: str, inputs: Any, **kwargs: Any) -> Dict[str, Any]: ...

    def get_history(self, ctx: Any, conversation_id: str) -> Dict[str, Any]: ...


@runtime_checkable
class LibraryPort(Protocol):
    async def create_library(self, ctx: Any, name: str, description: str = "") -> Dict[str, Any]: ...

    async def upload_document(self, ctx: Any, library_id: str, filename: str, content: bytes, mime: str) -> Dict[str, Any]: ...

    async def retrieve(self, ctx: Any, library_ids: List[str], query: str, top_k: Optional[int] = None) -> List[Dict[str, Any]]: ...


@runtime_checkable
class EmbeddingPort(Protocol):
    async def embed(self, ctx: Any, inputs: List[str], task: Optional[str] = None) -> List[List[float]]: ...


@runtime_checkable
class OcrPort(Protocol):
    async def process(self, ctx: Any, content: bytes, mime: str) -> OcrResult: ...


@runtime_checkable
class TranscriptionPort(Protocol):
    async def transcribe(self, ctx: Any, content: bytes, mime: str, language: Optional[str] = None) -> Transcript: ...


@runtime_checkable
class ModerationPort(Protocol):
    async def screen(self, ctx: Any, guardrails: List[Dict[str, Any]], text: str, direction: str) -> ModerationVerdict: ...


@runtime_checkable
class ConnectorPort(Protocol):
    async def list_tools(self, ctx: Any, connector_id: str) -> List[Dict[str, Any]]: ...

    async def call_tool(self, ctx: Any, connector_id: str, tool: str, args: Dict[str, Any], credentials_name: Optional[str] = None) -> Any: ...


@runtime_checkable
class ModelCatalogPort(Protocol):
    def list_models(self, ctx: Any) -> List[Dict[str, Any]]: ...


@runtime_checkable
class TraceReaderPort(Protocol):
    async def list_traces(self, ctx: Any, **filters: Any) -> List[TraceSummary]: ...

    async def get_trace(self, ctx: Any, trace_id: str) -> List[SpanRecord]: ...


@runtime_checkable
class WorkflowRuntimePort(Protocol):
    async def start(self, workflow_name: str, input: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]: ...

    async def get(self, execution_id: str) -> Dict[str, Any]: ...

    async def cancel(self, execution_id: str) -> None: ...
