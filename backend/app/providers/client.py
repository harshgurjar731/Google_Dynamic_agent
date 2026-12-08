"""The platform's AI client (``AIClient``): the one object business code uses for
models, agents, conversations, libraries, OCR, transcription, embeddings, the model
list, workflow executions and traces, bound to one workspace's Google project and
credentials (a ``ProviderContext``).

Sync methods run the async adapter on a private background event-loop thread
(``_run``); ``*_async`` methods await directly. Streams are sync iterators (fed from
the background loop) or async iterators. Results are ``Obj`` values (attribute
access, ``model_dump()``, ``model_dump_json()``, ``[]``, ``get``). Errors surface as
``ProviderSDKError`` (a ``ProviderError``) whose ``str()`` is JSON with a
``"message"``. Unknown keyword arguments are ignored with a debug log.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import queue
import threading
import time
from typing import Any, AsyncIterator, Callable, Dict, Iterator, List, Optional

from app.providers.errors import InvalidRequest, ProviderError, from_google_exception
from app.providers.ports import ChatChunk, ChatResult, ToolCall

logger = logging.getLogger(__name__)

SAFE_PROMPT = (
    "Always assist with care, respect, and truth. Respond with utmost utility yet securely. "
    "Avoid harmful, unethical, prejudiced, or negative content. Ensure replies promote fairness and positivity."
)
CHAT_KEYS = ("tools", "tool_choice", "response_format", "temperature", "top_p", "max_tokens", "random_seed", "stop",
             "reasoning_effort", "timeout_ms", "want_thinking", "guardrails", "parallel_tool_calls", "prompt_mode")


# --------------------------------------------------------------------------- Obj
def _plain(value: Any) -> Any:
    if isinstance(value, Obj):
        return value.model_dump()
    if hasattr(value, "model_dump") and callable(value.model_dump):
        try:
            return _plain(value.model_dump(exclude_none=True))
        except TypeError:
            return _plain(value.model_dump())
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


class Obj:
    """A read-mostly view of a dict with attribute and item access."""

    __slots__ = ("_d",)

    def __init__(self, data: Optional[Dict[str, Any]] = None) -> None:
        object.__setattr__(self, "_d", dict(data or {}))

    @staticmethod
    def wrap(value: Any) -> Any:
        if isinstance(value, Obj):
            return value
        if isinstance(value, dict):
            return Obj(value)
        if isinstance(value, list):
            return [Obj.wrap(v) for v in value]
        return value

    def __getattr__(self, name: str) -> Any:
        d = object.__getattribute__(self, "_d")
        if name in d:
            return Obj.wrap(d[name])
        if name.startswith("__"):
            raise AttributeError(name)
        return None

    def __setattr__(self, name: str, value: Any) -> None:
        self._d[name] = _plain(value)

    def __getitem__(self, key: Any) -> Any:
        return Obj.wrap(self._d[key])

    def __setitem__(self, key: str, value: Any) -> None:
        self._d[key] = _plain(value)

    def __contains__(self, key: Any) -> bool:
        return key in self._d

    def __iter__(self):
        return iter(self._d)

    def __len__(self) -> int:
        return len(self._d)

    def __eq__(self, other: Any) -> bool:
        return self.model_dump() == (_plain(other) if not isinstance(other, dict) else other)

    def get(self, key: str, default: Any = None) -> Any:
        return Obj.wrap(self._d.get(key, default))

    def keys(self):
        return self._d.keys()

    def items(self):
        return [(k, Obj.wrap(v)) for k, v in self._d.items()]

    def model_dump(self, **_: Any) -> Dict[str, Any]:
        return _plain(dict(self._d))

    def model_dump_json(self, **kw: Any) -> str:
        return json.dumps(self.model_dump(), default=str, indent=kw.get("indent"))

    def __repr__(self) -> str:
        return f"Obj({self._d!r})"


# --------------------------------------------------------------------------- errors
class ProviderSDKError(ProviderError):
    """Client-facing error: ``status_code``, ``body`` and a JSON ``str()``."""

    def __init__(self, message: str, status_code: int = 502, body: Optional[Dict[str, Any]] = None, cause: Optional[ProviderError] = None) -> None:
        super().__init__(status=status_code, code=getattr(cause, "code", "provider_error"), message=message,
                         retryable=getattr(cause, "retryable", None), details=getattr(cause, "details", None))
        self.status_code = int(status_code)
        self.body = body or {"message": message, "code": self.code}
        self.cause = cause

    def __str__(self) -> str:
        return json.dumps({"object": "error", "message": self.message, "type": self.code, "status_code": self.status_code})


def _translate(exc: BaseException) -> ProviderSDKError:
    if isinstance(exc, ProviderSDKError):
        return exc
    err = exc if isinstance(exc, ProviderError) else from_google_exception(exc)
    return ProviderSDKError(err.message, err.status, {"message": err.message, "code": err.code, "details": err.details}, cause=err)


# --------------------------------------------------------------------------- background loop
_loop: Optional[asyncio.AbstractEventLoop] = None
_loop_thread: Optional[threading.Thread] = None
_loop_lock = threading.Lock()


def _background_loop() -> asyncio.AbstractEventLoop:
    global _loop, _loop_thread
    with _loop_lock:
        if _loop is None or not _loop.is_running():
            loop = asyncio.new_event_loop()
            ready = threading.Event()

            def runner() -> None:
                asyncio.set_event_loop(loop)
                loop.call_soon(ready.set)
                loop.run_forever()

            t = threading.Thread(target=runner, name="ai-client-loop", daemon=True)
            t.start()
            ready.wait(5)
            _loop, _loop_thread = loop, t
        return _loop


def _run(coro: Any, timeout: Optional[float] = None) -> Any:
    """Run ``coro`` to completion from synchronous code."""
    loop = _background_loop()
    if threading.current_thread() is _loop_thread:
        coro.close()
        raise RuntimeError("A synchronous AI client call was made on the client's own event loop; use the *_async method.")
    future = asyncio.run_coroutine_threadsafe(_with_context(coro, contextvars.copy_context()), loop)
    try:
        return future.result(timeout)
    except ProviderSDKError:
        raise
    except Exception as exc:
        raise _translate(exc) from exc


def _adopt(snapshot: "contextvars.Context") -> None:
    """Copy the caller's context variables (workspace, principal) into this task."""
    for var, value in snapshot.items():
        try:
            var.set(value)
        except Exception:
            pass


async def _with_context(coro: Any, snapshot: "contextvars.Context") -> Any:
    _adopt(snapshot)
    return await coro


def _sync_iter(agen_factory: Callable[[], AsyncIterator[Any]]) -> Iterator[Any]:
    """Consume an async iterator on the background loop as a sync iterator."""
    loop = _background_loop()
    q: "queue.Queue" = queue.Queue(maxsize=256)
    done = object()
    stop = threading.Event()
    snapshot = contextvars.copy_context()

    async def pump() -> None:
        _adopt(snapshot)
        try:
            async for item in agen_factory():
                if stop.is_set():
                    break
                q.put(("item", item))
        except BaseException as exc:  # noqa: BLE001
            q.put(("error", exc))
        finally:
            q.put(("done", done))

    asyncio.run_coroutine_threadsafe(pump(), loop)
    try:
        while True:
            kind, value = q.get()
            if kind == "item":
                yield value
            elif kind == "error":
                raise _translate(value) from value
            else:
                return
    finally:
        stop.set()


def _ignored(method: str, kwargs: Dict[str, Any]) -> None:
    if kwargs:
        logger.debug("%s ignores %s", method, ", ".join(sorted(kwargs)))


async def _guard(coro: Any) -> Any:
    try:
        return await coro
    except ProviderSDKError:
        raise
    except Exception as exc:
        raise _translate(exc) from exc


# --------------------------------------------------------------------------- shapes
def _ulid(prefix: str) -> str:
    from app.providers.models import new_id

    return new_id(prefix)


def _usage(u: Any) -> Dict[str, int]:
    if u is None:
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    return {"prompt_tokens": int(u.prompt_tokens or 0), "completion_tokens": int(u.completion_tokens or 0), "total_tokens": int(u.total_tokens or 0)}


def _tool_calls(calls: List[ToolCall]) -> Optional[List[Dict[str, Any]]]:
    if not calls:
        return None
    return [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}} for c in calls]


def _content(result: ChatResult, want_thinking: bool) -> Any:
    if want_thinking and result.thinking:
        chunks: List[Dict[str, Any]] = [{"type": "thinking", "thinking": [{"type": "text", "text": result.thinking}]}]
        if isinstance(result.content, list):
            chunks.extend(result.content)
        elif result.content:
            chunks.append({"type": "text", "text": result.content})
        return chunks
    return result.content


def completion_dict(result: ChatResult, want_thinking: bool = False) -> Dict[str, Any]:
    message = {"role": "assistant", "content": _content(result, want_thinking), "tool_calls": _tool_calls(result.tool_calls)}
    choice: Dict[str, Any] = {"index": 0, "message": message, "finish_reason": result.finish_reason}
    if result.server_entries:
        msgs: List[Dict[str, Any]] = []
        for e in result.server_entries:
            if e.get("type") == "tool.execution":
                cid = e.get("tool_call_id") or e.get("id")
                args = e.get("arguments")
                msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": cid, "type": "function", "function": {"name": e.get("name"), "arguments": args if isinstance(args, str) else json.dumps(args or {})}}]})
                msgs.append({"role": "tool", "tool_call_id": cid, "name": e.get("name"), "content": json.dumps(e.get("output"), default=str)})
        msgs.append(message)
        choice["messages"] = msgs
        choice["server_entries"] = list(result.server_entries)
    return {
        "id": result.id or _ulid("cmpl"),
        "object": "chat.completion",
        "model": result.model,
        "created": int(time.time()),
        "choices": [choice],
        "usage": _usage(result.usage),
    }


def chunk_dict(chunk: ChatChunk, cid: str, model: str, first: bool) -> Dict[str, Any]:
    delta: Dict[str, Any] = {"content": chunk.content_delta}
    if first:
        delta["role"] = "assistant"
    if chunk.thinking_delta:
        delta["thinking"] = chunk.thinking_delta
    if chunk.tool_call_deltas:
        delta["tool_calls"] = [
            {"index": d.index, "id": d.id, "type": "function", "function": {"name": d.name, "arguments": d.arguments}} for d in chunk.tool_call_deltas
        ]
    data: Dict[str, Any] = {"id": cid, "object": "chat.completion.chunk", "model": model, "created": int(time.time()),
                            "choices": [{"index": 0, "delta": delta, "finish_reason": chunk.finish_reason}]}
    if chunk.usage is not None:
        data["usage"] = _usage(chunk.usage)
    if chunk.server_entry is not None:
        data["server_entry"] = chunk.server_entry
    return {"data": data}


def _messages(messages: Any, safe_prompt: bool = False) -> List[Dict[str, Any]]:
    msgs = [_plain(m) for m in (messages or [])]
    if safe_prompt:
        msgs = [{"role": "system", "content": SAFE_PROMPT}] + msgs
    return msgs


def _chat_request(model: Optional[str], messages: Any, kwargs: Dict[str, Any], method: str) -> Dict[str, Any]:
    req: Dict[str, Any] = {"model": model, "messages": _messages(messages, bool(kwargs.pop("safe_prompt", False)))}
    for key in CHAT_KEYS:
        if key in kwargs:
            value = kwargs.pop(key)
            if value is not None:
                req[key] = _plain(value)
    if req.get("prompt_mode") == "reasoning":
        req["want_thinking"] = True
    req.pop("parallel_tool_calls", None)
    req.pop("prompt_mode", None)
    _ignored(method, kwargs)
    return req


def _file_parts(file: Any) -> tuple:
    """(bytes, filename, mime) from bytes, (name, bytes[, mime]), a dict or an object."""
    if isinstance(file, (bytes, bytearray)):
        return bytes(file), None, None
    if isinstance(file, tuple):
        name, data = file[0], file[1]
        mime = file[2] if len(file) > 2 else None
        return (data.read() if hasattr(data, "read") else data), name, mime
    if isinstance(file, dict) or isinstance(file, Obj):
        f = file.model_dump() if isinstance(file, Obj) else file
        data = f.get("content") or f.get("data") or f.get("bytes")
        if hasattr(data, "read"):
            data = data.read()
        return data, f.get("file_name") or f.get("filename") or f.get("name"), f.get("mime") or f.get("content_type") or f.get("mime_type")
    data = getattr(file, "content", None) or getattr(file, "data", None)
    if hasattr(file, "read"):
        data = file.read()
    return data, getattr(file, "file_name", None) or getattr(file, "filename", None) or getattr(file, "name", None), getattr(file, "content_type", None)


def _mime_of(name: Optional[str], mime: Optional[str]) -> str:
    if mime:
        return mime
    import mimetypes

    guess, _ = mimetypes.guess_type(name or "")
    return guess or "application/octet-stream"


# --------------------------------------------------------------------------- namespaces
class _NS:
    def __init__(self, client: "AIClient") -> None:
        self._c = client

    @property
    def ctx(self) -> Any:
        return self._c.ctx


class Chat(_NS):
    async def complete_async(self, model: Optional[str] = None, messages: Any = None, **kwargs: Any) -> Obj:
        from app.providers.google import llm

        req = _chat_request(model, messages, kwargs, "chat.complete")
        result = await _guard(llm.complete(self.ctx, req))
        return Obj(completion_dict(result, bool(req.get("want_thinking"))))

    def complete(self, model: Optional[str] = None, messages: Any = None, **kwargs: Any) -> Obj:
        return _run(self.complete_async(model=model, messages=messages, **kwargs))

    async def stream_async(self, model: Optional[str] = None, messages: Any = None, **kwargs: Any) -> AsyncIterator[Obj]:
        from app.providers.google import llm

        req = _chat_request(model, messages, kwargs, "chat.stream")
        cid = _ulid("cmpl")
        first = True
        try:
            async for chunk in llm.stream(self.ctx, req):
                yield Obj(chunk_dict(chunk, cid, req.get("model") or "", first))
                first = False
        except ProviderSDKError:
            raise
        except Exception as exc:
            raise _translate(exc) from exc

    def stream(self, model: Optional[str] = None, messages: Any = None, **kwargs: Any) -> Iterator[Obj]:
        return _sync_iter(lambda: self.stream_async(model=model, messages=messages, **kwargs))


class Agents(_NS):
    async def create_async(self, **fields: Any) -> Obj:
        from app.providers.google import agent_registry

        return Obj(await _guard(agent_registry.create_async(self.ctx, _plain(fields))))

    def create(self, **fields: Any) -> Obj:
        return _run(self.create_async(**fields))

    async def get_async(self, agent_id: str, **kwargs: Any) -> Obj:
        from app.providers.google import agent_registry

        _ignored("agents.get", kwargs)
        return Obj(await _guard(agent_registry.get_async(self.ctx, agent_id)))

    def get(self, agent_id: str, **kwargs: Any) -> Obj:
        return _run(self.get_async(agent_id, **kwargs))

    async def update_async(self, agent_id: str, **fields: Any) -> Obj:
        from app.providers.google import agent_registry

        return Obj(await _guard(agent_registry.update_async(self.ctx, agent_id, _plain(fields))))

    def update(self, agent_id: str, **fields: Any) -> Obj:
        return _run(self.update_async(agent_id, **fields))

    async def update_version_async(self, agent_id: str, version: int, **kwargs: Any) -> Obj:
        from app.providers.google import agent_registry

        return Obj(await _guard(asyncio.to_thread(agent_registry.update_version, self.ctx, agent_id, int(version))))

    def update_version(self, agent_id: str, version: int, **kwargs: Any) -> Obj:
        return _run(self.update_version_async(agent_id, version, **kwargs))

    async def delete_async(self, agent_id: str, **kwargs: Any) -> None:
        from app.providers.google import agent_registry

        await _guard(agent_registry.delete_async(self.ctx, agent_id))

    def delete(self, agent_id: str, **kwargs: Any) -> None:
        return _run(self.delete_async(agent_id, **kwargs))

    async def list_async(self, page: int = 0, page_size: int = 100, **kwargs: Any) -> List[Obj]:
        from app.providers.google import agent_registry

        return [Obj(a) for a in await _guard(agent_registry.list_async(self.ctx, page, page_size))]

    def list(self, page: int = 0, page_size: int = 100, **kwargs: Any) -> List[Obj]:  # noqa: A003
        return _run(self.list_async(page, page_size, **kwargs))

    def _agent_args(self, agent_id: str, kwargs: Dict[str, Any]) -> tuple:
        if kwargs.get("model") and agent_id:
            raise ProviderSDKError("model cannot be set when agent_id is provided", 422)
        kwargs.pop("model", None)
        safe = bool(kwargs.pop("safe_prompt", False))
        overrides: Dict[str, Any] = {}
        for key in CHAT_KEYS + ("instructions", "completion_args"):
            if key in kwargs and kwargs[key] is not None:
                overrides[key] = _plain(kwargs.pop(key))
        if overrides.get("prompt_mode") == "reasoning":
            overrides["want_thinking"] = True
        overrides.pop("prompt_mode", None)
        overrides.pop("parallel_tool_calls", None)
        if "tools" in overrides:
            overrides["tools"] = [t for t in overrides["tools"] or []]
        return overrides, safe

    async def complete_async(self, agent_id: str, messages: Any = None, **kwargs: Any) -> Obj:
        from app.providers.google import agent_runtime

        overrides, safe = self._agent_args(agent_id, kwargs)
        _ignored("agents.complete", kwargs)
        result = await _guard(agent_runtime.complete(self.ctx, agent_id, _messages(messages, safe), overrides))
        return Obj(completion_dict(result, bool(overrides.get("want_thinking"))))

    def complete(self, agent_id: str, messages: Any = None, **kwargs: Any) -> Obj:
        return _run(self.complete_async(agent_id, messages, **kwargs))

    async def stream_async(self, agent_id: str, messages: Any = None, **kwargs: Any) -> AsyncIterator[Obj]:
        from app.providers.google import agent_runtime

        overrides, safe = self._agent_args(agent_id, kwargs)
        _ignored("agents.stream", kwargs)
        cid = _ulid("cmpl")
        first = True
        try:
            async for chunk in agent_runtime.stream(self.ctx, agent_id, _messages(messages, safe), overrides):
                yield Obj(chunk_dict(chunk, cid, "", first))
                first = False
        except ProviderSDKError:
            raise
        except Exception as exc:
            raise _translate(exc) from exc

    def stream(self, agent_id: str, messages: Any = None, **kwargs: Any) -> Iterator[Obj]:
        return _sync_iter(lambda: self.stream_async(agent_id, messages, **kwargs))


class Conversations(_NS):
    def _conv(self):
        from app.providers.google import conversations

        return conversations

    async def start_async(self, **kwargs: Any) -> Obj:
        return Obj(await _guard(self._conv().start(self.ctx, **self._start_args(kwargs))))

    def start(self, **kwargs: Any) -> Obj:
        return _run(self.start_async(**kwargs))

    @staticmethod
    def _start_args(kwargs: Dict[str, Any]) -> Dict[str, Any]:
        keys = ("agent_id", "model", "inputs", "instructions", "tools", "completion_args", "name", "store", "handoff_execution", "metadata")
        out = {k: _plain(kwargs.pop(k)) for k in keys if k in kwargs}
        if out.get("agent_id") and out.get("model"):
            raise ProviderSDKError("model cannot be set when agent_id is provided", 422)
        _ignored("conversations.start", kwargs)
        return out

    async def append_async(self, conversation_id: str, inputs: Any = None, completion_args: Any = None, **kwargs: Any) -> Obj:
        _ignored("conversations.append", {k: v for k, v in kwargs.items() if k not in ("store", "handoff_execution")})
        return Obj(await _guard(self._conv().append(self.ctx, conversation_id, _plain(inputs), _plain(completion_args))))

    def append(self, conversation_id: str, inputs: Any = None, completion_args: Any = None, **kwargs: Any) -> Obj:
        return _run(self.append_async(conversation_id, inputs, completion_args, **kwargs))

    async def restart_async(self, conversation_id: str, from_entry_id: str, inputs: Any = None, completion_args: Any = None, **kwargs: Any) -> Obj:
        return Obj(await _guard(self._conv().restart(self.ctx, conversation_id, from_entry_id, _plain(inputs), _plain(completion_args))))

    def restart(self, conversation_id: str, from_entry_id: str, inputs: Any = None, completion_args: Any = None, **kwargs: Any) -> Obj:
        return _run(self.restart_async(conversation_id, from_entry_id, inputs, completion_args, **kwargs))

    async def _events(self, agen: AsyncIterator[Dict[str, Any]]) -> AsyncIterator[Obj]:
        try:
            async for ev in agen:
                yield Obj(ev)
        except ProviderSDKError:
            raise
        except Exception as exc:
            raise _translate(exc) from exc

    def start_stream_async(self, **kwargs: Any) -> AsyncIterator[Obj]:
        return self._events(self._conv().start_stream(self.ctx, **self._start_args(kwargs)))

    def start_stream(self, **kwargs: Any) -> Iterator[Obj]:
        args = self._start_args(kwargs)
        return _sync_iter(lambda: self._events(self._conv().start_stream(self.ctx, **args)))

    def append_stream_async(self, conversation_id: str, inputs: Any = None, completion_args: Any = None, **kwargs: Any) -> AsyncIterator[Obj]:
        return self._events(self._conv().append_stream(self.ctx, conversation_id, _plain(inputs), _plain(completion_args)))

    def append_stream(self, conversation_id: str, inputs: Any = None, completion_args: Any = None, **kwargs: Any) -> Iterator[Obj]:
        return _sync_iter(lambda: self._events(self._conv().append_stream(self.ctx, conversation_id, _plain(inputs), _plain(completion_args))))

    def restart_stream_async(self, conversation_id: str, from_entry_id: str, inputs: Any = None, completion_args: Any = None, **kwargs: Any) -> AsyncIterator[Obj]:
        return self._events(self._conv().restart_stream(self.ctx, conversation_id, from_entry_id, _plain(inputs), _plain(completion_args)))

    def restart_stream(self, conversation_id: str, from_entry_id: str, inputs: Any = None, completion_args: Any = None, **kwargs: Any) -> Iterator[Obj]:
        return _sync_iter(lambda: self._events(self._conv().restart_stream(self.ctx, conversation_id, from_entry_id, _plain(inputs), _plain(completion_args))))

    async def get_async(self, conversation_id: str) -> Obj:
        return Obj(await _guard(asyncio.to_thread(self._conv().get, self.ctx, conversation_id)))

    def get(self, conversation_id: str, **kwargs: Any) -> Obj:
        return _run(self.get_async(conversation_id))

    async def get_history_async(self, conversation_id: str) -> Obj:
        return Obj(await _guard(asyncio.to_thread(self._conv().get_history, self.ctx, conversation_id)))

    def get_history(self, conversation_id: str, **kwargs: Any) -> Obj:
        return _run(self.get_history_async(conversation_id))

    async def get_messages_async(self, conversation_id: str) -> Obj:
        return Obj(await _guard(asyncio.to_thread(self._conv().get_messages, self.ctx, conversation_id)))

    def get_messages(self, conversation_id: str, **kwargs: Any) -> Obj:
        return _run(self.get_messages_async(conversation_id))

    async def delete_async(self, conversation_id: str) -> None:
        await _guard(asyncio.to_thread(self._conv().delete, self.ctx, conversation_id))

    def delete(self, conversation_id: str, **kwargs: Any) -> None:
        return _run(self.delete_async(conversation_id))

    async def list_async(self, page: int = 0, page_size: int = 100, **kwargs: Any) -> List[Obj]:
        return [Obj(c) for c in await _guard(asyncio.to_thread(self._conv().list, self.ctx, page, page_size))]

    def list(self, page: int = 0, page_size: int = 100, **kwargs: Any) -> List[Obj]:  # noqa: A003
        return _run(self.list_async(page, page_size))


class Documents(_NS):
    def _rag(self):
        from app.providers.google import rag_engine

        return rag_engine

    async def upload_async(self, library_id: str, file: Any, **kwargs: Any) -> Obj:
        data, name, mime = _file_parts(file)
        if not data:
            raise ProviderSDKError("The uploaded file is empty.", 400)
        name = name or kwargs.pop("file_name", None) or "document"
        return Obj(await _guard(self._rag().upload_document(self.ctx, library_id, name, data, _mime_of(name, mime), kwargs.get("source_url"))))

    def upload(self, library_id: str, file: Any, **kwargs: Any) -> Obj:
        return _run(self.upload_async(library_id, file, **kwargs))

    async def list_async(self, library_id: str, page: int = 0, page_size: int = 100, search: Optional[str] = None, **kwargs: Any) -> Obj:
        items = await _guard(self._rag().list_documents(self.ctx, library_id, page, page_size, search))
        return Obj({"data": items, "items": items, "pagination": {"page": page, "page_size": page_size, "total_items": len(items)}})

    def list(self, library_id: str, page: int = 0, page_size: int = 100, search: Optional[str] = None, **kwargs: Any) -> Obj:  # noqa: A003
        return _run(self.list_async(library_id, page, page_size, search))

    async def get_async(self, library_id: str, document_id: str) -> Obj:
        return Obj(await _guard(self._rag().get_document(self.ctx, library_id, document_id)))

    def get(self, library_id: str, document_id: str, **kwargs: Any) -> Obj:
        return _run(self.get_async(library_id, document_id))

    async def delete_async(self, library_id: str, document_id: str) -> None:
        await _guard(self._rag().delete_document(self.ctx, library_id, document_id))

    def delete(self, library_id: str, document_id: str, **kwargs: Any) -> None:
        return _run(self.delete_async(library_id, document_id))

    async def status_async(self, library_id: str, document_id: str) -> Obj:
        return Obj(await _guard(self._rag().document_status(self.ctx, library_id, document_id)))

    def status(self, library_id: str, document_id: str, **kwargs: Any) -> Obj:
        return _run(self.status_async(library_id, document_id))

    async def text_content_async(self, library_id: str, document_id: str) -> Obj:
        return Obj(await _guard(self._rag().document_text(self.ctx, library_id, document_id)))

    def text_content(self, library_id: str, document_id: str, **kwargs: Any) -> Obj:
        return _run(self.text_content_async(library_id, document_id))


class Libraries(_NS):
    def __init__(self, client: "AIClient") -> None:
        super().__init__(client)
        self.documents = Documents(client)

    def _rag(self):
        from app.providers.google import rag_engine

        return rag_engine

    async def create_async(self, name: str, description: str = "", **kwargs: Any) -> Obj:
        return Obj(await _guard(self._rag().create_library(self.ctx, name, description or "")))

    def create(self, name: str, description: str = "", **kwargs: Any) -> Obj:
        return _run(self.create_async(name, description))

    async def get_async(self, library_id: str) -> Obj:
        return Obj(await _guard(self._rag().get_library(self.ctx, library_id)))

    def get(self, library_id: str, **kwargs: Any) -> Obj:
        return _run(self.get_async(library_id))

    async def update_async(self, library_id: str, name: Optional[str] = None, description: Optional[str] = None, **kwargs: Any) -> Obj:
        return Obj(await _guard(self._rag().update_library(self.ctx, library_id, name, description)))

    def update(self, library_id: str, name: Optional[str] = None, description: Optional[str] = None, **kwargs: Any) -> Obj:
        return _run(self.update_async(library_id, name, description))

    async def delete_async(self, library_id: str) -> None:
        await _guard(self._rag().delete_library(self.ctx, library_id))

    def delete(self, library_id: str, **kwargs: Any) -> None:
        return _run(self.delete_async(library_id))

    async def list_async(self, **kwargs: Any) -> Obj:
        items = await _guard(self._rag().list_libraries(self.ctx))
        return Obj({"data": items, "items": items})

    def list(self, **kwargs: Any) -> Obj:  # noqa: A003
        return _run(self.list_async())


class OCR(_NS):
    async def process_async(self, document: Any, include_image_base64: bool = False, **kwargs: Any) -> Obj:
        from app.providers.google import ocr

        _ignored("ocr.process", {k: v for k, v in kwargs.items() if k != "model"})
        return Obj(await _guard(ocr.process(self.ctx, _plain(document), include_image_base64)))

    def process(self, document: Any, include_image_base64: bool = False, **kwargs: Any) -> Obj:
        return _run(self.process_async(document, include_image_base64, **kwargs))


class Transcriptions(_NS):
    async def complete_async(self, file: Any = None, language: Optional[str] = None, **kwargs: Any) -> Obj:
        from app.providers.google import speech

        data, name, mime = _file_parts(file if file is not None else kwargs.pop("file_bytes", b""))
        if not data:
            raise ProviderSDKError("The audio file is empty.", 400)
        out = await _guard(speech.transcribe(self.ctx, data, _mime_of(name, mime), language))
        return Obj(dict(out, usage={"prompt_audio_seconds": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}))

    def complete(self, file: Any = None, language: Optional[str] = None, **kwargs: Any) -> Obj:
        return _run(self.complete_async(file, language, **kwargs))


class Audio(_NS):
    def __init__(self, client: "AIClient") -> None:
        super().__init__(client)
        self.transcriptions = Transcriptions(client)


class Embeddings(_NS):
    async def create_async(self, model: Optional[str] = None, inputs: Any = None, task: Optional[str] = None, **kwargs: Any) -> Obj:
        from app.config import settings
        from app.providers.google import embeddings

        texts = [inputs] if isinstance(inputs, str) else list(inputs or kwargs.pop("input", []) or [])
        mdl = model or settings.KNOWLEDGE_EMBED_MODEL
        vectors = await _guard(embeddings.embed(self.ctx, texts, task or "RETRIEVAL_DOCUMENT", mdl))
        return Obj(embeddings.to_response(vectors, mdl, texts))

    def create(self, model: Optional[str] = None, inputs: Any = None, task: Optional[str] = None, **kwargs: Any) -> Obj:
        return _run(self.create_async(model, inputs, task, **kwargs))


class Models(_NS):
    async def list_async(self, **kwargs: Any) -> Obj:
        from app.providers.google import models_catalog

        items = await _guard(models_catalog.list_models_async(self.ctx))
        return Obj({"object": "list", "data": items})

    def list(self, **kwargs: Any) -> Obj:  # noqa: A003
        return _run(self.list_async())

    async def retrieve_async(self, model_id: str) -> Obj:
        from app.providers.google import models_catalog

        return Obj(await _guard(asyncio.to_thread(models_catalog.retrieve, self.ctx, model_id)))

    def retrieve(self, model_id: str, **kwargs: Any) -> Obj:
        return _run(self.retrieve_async(model_id))


class _Proxy(_NS):
    """Maps ``ns.fn(...)`` / ``ns.fn_async(...)`` onto an adapter module's functions."""

    _module: str = ""
    _ctx_first: bool = False

    def _mod(self):
        import importlib

        return importlib.import_module(self._module)

    def __getattr__(self, name: str) -> Any:
        is_async = name.endswith("_async")
        fname = name[: -len("_async")] if is_async else name
        fn = getattr(self._mod(), fname, None)
        if fn is None or fname.startswith("_"):
            raise AttributeError(name)

        async def call_async(*args: Any, **kwargs: Any) -> Any:
            if self._ctx_first:
                args = (self.ctx,) + args
            res = fn(*args, **kwargs)
            if asyncio.iscoroutine(res):
                res = await _guard(res)
            elif hasattr(res, "__aiter__"):
                return res
            return Obj.wrap(res)

        def call_sync(*args: Any, **kwargs: Any) -> Any:
            if hasattr(fn, "__code__") and fn.__code__.co_flags & 0x200:  # async generator
                full = ((self.ctx,) + args) if self._ctx_first else args
                return _sync_iter(lambda: fn(*full, **kwargs))
            if not asyncio.iscoroutinefunction(fn):
                full = ((self.ctx,) + args) if self._ctx_first else args
                try:
                    return Obj.wrap(fn(*full, **kwargs))
                except ProviderError as exc:
                    raise _translate(exc) from exc
            return _run(call_async(*args, **kwargs))

        return call_async if is_async else call_sync


class Executions(_Proxy):
    _module = "app.providers.temporal.executions"


class Registry(_Proxy):
    _module = "app.providers.temporal.registry"


class Runs(_NS):
    async def list_async(self, ws: Optional[str] = None, **kwargs: Any) -> Obj:
        from app.providers.temporal import executions

        return Obj(await _guard(executions.list_runs(ws if ws is not None else self.ctx.workspace_id, **kwargs)))

    def list(self, ws: Optional[str] = None, **kwargs: Any) -> Obj:  # noqa: A003
        return _run(self.list_async(ws, **kwargs))

    async def metrics_async(self, ws: Optional[str] = None, **kwargs: Any) -> Obj:
        from app.providers.temporal import executions

        return Obj(await _guard(executions.metrics(ws if ws is not None else self.ctx.workspace_id, **kwargs)))

    def metrics(self, ws: Optional[str] = None, **kwargs: Any) -> Obj:
        return _run(self.metrics_async(ws, **kwargs))


class Workflows(_NS):
    def __init__(self, client: "AIClient") -> None:
        super().__init__(client)
        self.executions = Executions(client)
        self.runs = Runs(client)
        self.registry = Registry(client)


class Spans(_NS):
    async def list_async(self, trace_id: str, page_size: int = 200, page_token: Optional[str] = None) -> Obj:
        from app.providers.google import trace_reader

        return Obj(await _guard(trace_reader.list_spans(self.ctx, trace_id, page_size, page_token)))

    def list(self, trace_id: str, page_size: int = 200, page_token: Optional[str] = None, **kwargs: Any) -> Obj:  # noqa: A003
        return _run(self.list_async(trace_id, page_size, page_token))


class Traces(_NS):
    def __init__(self, client: "AIClient") -> None:
        super().__init__(client)
        self.spans = Spans(client)

    async def list_async(self, filters: Optional[Dict[str, Any]] = None, page_size: int = 50, page_token: Optional[str] = None, **kwargs: Any) -> Obj:
        from app.providers.google import trace_reader

        f = dict(filters or {})
        f.update({k: v for k, v in kwargs.items() if v is not None})
        return Obj(await _guard(trace_reader.list_traces(self.ctx, f, page_size, page_token)))

    def list(self, filters: Optional[Dict[str, Any]] = None, page_size: int = 50, page_token: Optional[str] = None, **kwargs: Any) -> Obj:  # noqa: A003
        return _run(self.list_async(filters, page_size, page_token, **kwargs))

    async def get_async(self, trace_id: str) -> Obj:
        from app.providers.google import trace_reader

        return Obj(await _guard(trace_reader.get_trace(self.ctx, trace_id)))

    def get(self, trace_id: str, **kwargs: Any) -> Obj:
        return _run(self.get_async(trace_id))


# --------------------------------------------------------------------------- client
class AIClient:
    """Bound to one ``ProviderContext`` (workspace project + credentials)."""

    def __init__(self, ctx: Any, timeout_ms: int = 120000) -> None:
        self.ctx = ctx
        self.timeout_ms = timeout_ms
        self.chat = Chat(self)
        self.agents = Agents(self)
        self.conversations = Conversations(self)
        self.libraries = Libraries(self)
        self.ocr = OCR(self)
        self.audio = Audio(self)
        self.embeddings = Embeddings(self)
        self.models = Models(self)
        self.workflows = Workflows(self)
        self.traces = Traces(self)

    @property
    def workspace_id(self) -> Optional[str]:
        return getattr(self.ctx, "workspace_id", None)

    @property
    def fingerprint(self) -> str:
        return getattr(self.ctx, "fingerprint", "") or ""

    def with_workspace(self, ws_id: Optional[str]) -> "AIClient":
        from app.providers.context import context_for_workspace, platform_context

        ctx = context_for_workspace(ws_id) if ws_id else platform_context()
        return AIClient(ctx, self.timeout_ms)

    def __repr__(self) -> str:
        return f"AIClient(workspace={self.workspace_id!r}, project={getattr(self.ctx, 'project', None)!r})"


__all__ = ["AIClient", "Obj", "ProviderSDKError", "SAFE_PROMPT", "completion_dict", "chunk_dict", "InvalidRequest"]
