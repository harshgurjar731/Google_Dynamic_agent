"""Conversation store and protocol on top of ``agent_runtime``.

Every input and output is persisted as a ``provider_conversation_entries`` row; the
model history is rebuilt from the entries on each turn. ``function.call`` outputs
are returned to the client, which appends ``function.result`` entries; user
functions are never executed here. ``seq`` is strictly increasing per conversation:
appends to one conversation are serialised with a per-conversation lock and each
turn's entries are written in one transaction.

Response: ``{object: "conversation.response", conversation_id, outputs, usage}``.
Stream events: ``{event, data}`` with the types listed in the description.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import weakref
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from app.config import settings
from app.providers.errors import InvalidRequest, NotFound, ProviderError
from app.providers.ports import ChatResult, Usage

logger = logging.getLogger(__name__)

_builtin_list = list  # the module defines list() below
_locks: "weakref.WeakValueDictionary[str, asyncio.Lock]" = weakref.WeakValueDictionary()
_locks_guard = threading.Lock()


def _lock_for(conversation_id: str) -> asyncio.Lock:
    with _locks_guard:
        lock = _locks.get(conversation_id)
        if lock is None:
            lock = asyncio.Lock()
            _locks[conversation_id] = lock
        return lock


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _ws(ctx: Any) -> Optional[str]:
    from app.auth.context import current_workspace_id

    return getattr(ctx, "workspace_id", None) or current_workspace_id()


# --------------------------------------------------------------------------- entry shapes
def entry_dict(row: Any) -> Dict[str, Any]:
    base = {"id": row.id, "object": "entry", "type": row.type, "created_at": _iso(row.created_at), "completed_at": _iso(row.created_at)}
    t = row.type
    if t == "message.input":
        base.update(role=row.role or "user", content=row.content)
    elif t == "message.output":
        base.update(role="assistant", content=row.content, agent_id=row.agent_id, model=row.model)
    elif t == "function.call":
        base.update(tool_call_id=row.tool_call_id, name=row.name, arguments=row.arguments if isinstance(row.arguments, str) else json.dumps(row.arguments or {}))
    elif t == "function.result":
        base.update(tool_call_id=row.tool_call_id, result=row.result)
    elif t == "tool.execution":
        base.update(name=row.name, arguments=row.arguments, output=row.result, tool_call_id=row.tool_call_id)
        if isinstance(row.content, dict) and row.content.get("error"):
            base["error"] = row.content["error"]
    elif t == "agent.handoff":
        data = row.content or {}
        base.update(previous_agent_id=data.get("previous_agent_id"), next_agent_id=data.get("next_agent_id"))
    return base


def _conv_dict(row: Any) -> Dict[str, Any]:
    return {
        "id": row.id,
        "object": "conversation",
        "agent_id": row.agent_id,
        "model": row.model,
        "name": row.name or "",
        "instructions": row.instructions,
        "tools": row.tools,
        "completion_args": row.completion_args,
        "metadata": row.metadata_ or {},
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _normalise_inputs(inputs: Any) -> List[Dict[str, Any]]:
    """Inputs may be a string, one entry or a list of entries/messages."""
    if inputs is None:
        return []
    if isinstance(inputs, str):
        return [{"type": "message.input", "role": "user", "content": inputs}]
    if isinstance(inputs, dict):
        inputs = [inputs]
    out = []
    for item in inputs:
        if hasattr(item, "model_dump"):
            item = item.model_dump(exclude_none=True)
        if not isinstance(item, dict):
            item = {"role": "user", "content": str(item)}
        t = item.get("type")
        if t is None:
            t = "function.result" if item.get("tool_call_id") and "result" in item else "message.input"
        out.append(dict(item, type=t))
    return out


def _content_for_model(content: Any) -> Any:
    if isinstance(content, _builtin_list):
        parts = []
        for c in content:
            if isinstance(c, dict):
                if c.get("type") in ("text", "image_url", "document_url", "input_audio", "file"):
                    parts.append(c)
                elif "text" in c:
                    parts.append({"type": "text", "text": c["text"]})
        return parts
    return content if content is not None else ""


def entries_to_messages(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Model history from stored entries (``tool.execution`` and handoffs are folded into
    assistant tool calls with their results so the model sees what happened)."""
    msgs: List[Dict[str, Any]] = []
    pending_calls: List[Dict[str, Any]] = []

    def flush_calls() -> None:
        nonlocal pending_calls
        if pending_calls:
            msgs.append({"role": "assistant", "content": "", "tool_calls": pending_calls})
            pending_calls = []

    for e in entries:
        t = e["type"]
        if t == "message.input":
            flush_calls()
            msgs.append({"role": e.get("role") or "user", "content": _content_for_model(e.get("content"))})
        elif t == "message.output":
            flush_calls()
            msgs.append({"role": "assistant", "content": _content_for_model(e.get("content"))})
        elif t == "function.call":
            pending_calls.append({"id": e["tool_call_id"], "type": "function", "function": {"name": e["name"], "arguments": e.get("arguments") or "{}"}})
        elif t == "function.result":
            flush_calls()
            res = e.get("result")
            msgs.append({"role": "tool", "tool_call_id": e["tool_call_id"], "content": res if isinstance(res, str) else json.dumps(res, default=str)})
        elif t == "tool.execution":
            flush_calls()
            call_id = e.get("tool_call_id") or e["id"]
            args = e.get("arguments")
            msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": call_id, "type": "function", "function": {"name": e["name"], "arguments": args if isinstance(args, str) else json.dumps(args or {})}}]})
            msgs.append({"role": "tool", "tool_call_id": call_id, "name": e["name"], "content": json.dumps(e.get("output"), default=str)})
    flush_calls()
    return msgs


# --------------------------------------------------------------------------- store
def _load_conv(db: Any, ctx: Any, conversation_id: str) -> Any:
    from app.providers.models import ProviderConversation

    q = db.query(ProviderConversation).filter(ProviderConversation.id == conversation_id)
    ws = _ws(ctx)
    if ws:
        q = q.filter(ProviderConversation.workspace_id == ws)
    row = q.first()
    if row is None:
        raise NotFound(message="Conversation not found")
    return row


def _entries(db: Any, conversation_id: str, upto_seq: Optional[int] = None) -> List[Any]:
    from app.providers.models import ProviderConversationEntry

    q = db.query(ProviderConversationEntry).filter(ProviderConversationEntry.conversation_id == conversation_id)
    if upto_seq is not None:
        q = q.filter(ProviderConversationEntry.seq <= upto_seq)
    return q.order_by(ProviderConversationEntry.seq).all()


def _row_for(conv_id: str, ws: Optional[str], seq: int, e: Dict[str, Any]) -> Any:
    from app.providers.models import ProviderConversationEntry, new_id

    t = e["type"]
    row = ProviderConversationEntry(id=new_id("entry"), workspace_id=ws, conversation_id=conv_id, seq=seq, type=t, created_at=_now())
    if t == "message.input":
        row.role, row.content = e.get("role") or "user", e.get("content")
    elif t == "message.output":
        row.role, row.content, row.agent_id, row.model = "assistant", e.get("content"), e.get("agent_id"), e.get("model")
    elif t == "function.call":
        row.tool_call_id, row.name, row.arguments = e["tool_call_id"], e["name"], e.get("arguments")
    elif t == "function.result":
        row.tool_call_id, row.result = e["tool_call_id"], e.get("result")
    elif t == "tool.execution":
        row.name, row.arguments, row.result, row.tool_call_id = e.get("name"), e.get("arguments"), e.get("output"), e.get("tool_call_id")
        if e.get("error"):
            row.content = {"error": e["error"]}
    elif t == "agent.handoff":
        row.content = {"previous_agent_id": e.get("previous_agent_id"), "next_agent_id": e.get("next_agent_id")}
    if e.get("usage"):
        row.usage = e["usage"]
    return row


def _write_entries(ctx: Any, conversation_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Append entries in one transaction with consecutive ``seq`` values."""
    from sqlalchemy import func

    from app.providers.models import ProviderConversation, ProviderConversationEntry

    if not items:
        return []
    db = _session()
    try:
        conv = _load_conv(db, ctx, conversation_id)
        top = db.query(func.max(ProviderConversationEntry.seq)).filter(ProviderConversationEntry.conversation_id == conv.id).scalar()
        seq = int(top or 0)
        rows = []
        for e in items:
            seq += 1
            row = _row_for(conv.id, conv.workspace_id, seq, e)
            db.add(row)
            rows.append(row)
        db.query(ProviderConversation).filter(ProviderConversation.id == conv.id).update({"updated_at": _now()})
        db.commit()
        return [entry_dict(r) for r in rows]
    finally:
        db.close()


def _check_results(db: Any, conversation_id: str, inputs: List[Dict[str, Any]]) -> None:
    results = [i for i in inputs if i["type"] == "function.result"]
    if not results:
        return
    open_calls = set()
    for row in _entries(db, conversation_id):
        if row.type == "function.call":
            open_calls.add(row.tool_call_id)
        elif row.type == "function.result":
            open_calls.discard(row.tool_call_id)
    for r in results:
        if r.get("tool_call_id") not in open_calls:
            raise InvalidRequest(message="No pending function call with this id", details={"tool_call_id": r.get("tool_call_id")})
        open_calls.discard(r.get("tool_call_id"))


def _create(ctx: Any, agent_id: Optional[str], model: Optional[str], instructions: Optional[str], tools: Any, completion_args: Any, name: Optional[str], metadata: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    from app.providers.models import ProviderConversation, new_id

    db = _session()
    try:
        row = ProviderConversation(
            id=new_id("conv"), workspace_id=_ws(ctx), agent_id=agent_id, model=model, name=name or "",
            instructions=instructions, tools=tools, completion_args=completion_args, metadata_=metadata or {},
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return _conv_dict(row)
    finally:
        db.close()


def _history(ctx: Any, conversation_id: str, upto_seq: Optional[int] = None) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    db = _session()
    try:
        conv = _conv_dict(_load_conv(db, ctx, conversation_id))
        return conv, [entry_dict(r) for r in _entries(db, conversation_id, upto_seq)]
    finally:
        db.close()


# --------------------------------------------------------------------------- turns
def _agent_for(conv: Dict[str, Any], entries: List[Dict[str, Any]]) -> Optional[str]:
    """The agent currently holding the conversation (the last handoff target)."""
    agent_id = conv.get("agent_id")
    for e in entries:
        if e["type"] == "agent.handoff" and e.get("next_agent_id"):
            agent_id = e["next_agent_id"]
    return agent_id


def _inline_agent(conv: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": None, "name": conv.get("name") or "conversation", "model": conv.get("model") or settings.CHAT_DEFAULT_MODEL,
        "instructions": conv.get("instructions") or "", "tools": conv.get("tools") or [], "completion_args": conv.get("completion_args") or {},
        "guardrails": [], "handoffs": [],
    }


def _outputs_from(result: ChatResult, agent_id: Optional[str], start_agent_id: Optional[str]) -> List[Dict[str, Any]]:
    from app.providers.google import agent_runtime

    out: List[Dict[str, Any]] = []
    for e in result.server_entries:
        if e.get("type") == "tool.execution":
            out.append({"type": "tool.execution", "id": e.get("id"), "tool_call_id": e.get("tool_call_id"), "name": e.get("name"), "arguments": e.get("arguments"), "output": e.get("output"), "error": e.get("error")})
        elif e.get("type") == "agent.handoff":
            out.append({"type": "agent.handoff", "id": e.get("id"), "previous_agent_id": e.get("previous_agent_id"), "next_agent_id": e.get("next_agent_id")})
    final_agent = agent_runtime.current_agent_id(result.server_entries, start_agent_id) if start_agent_id else agent_id
    content = result.content
    if content not in (None, "", []):
        out.append({"type": "message.output", "content": content, "agent_id": final_agent, "model": result.model})
    for c in result.tool_calls:
        out.append({"type": "function.call", "tool_call_id": c.id, "name": c.name, "arguments": c.arguments})
    if not out:
        out.append({"type": "message.output", "content": "", "agent_id": final_agent, "model": result.model})
    return out


def _usage_dict(u: Usage) -> Dict[str, int]:
    return {"prompt_tokens": u.prompt_tokens, "completion_tokens": u.completion_tokens, "total_tokens": u.total_tokens, "connector_tokens": 0}


def _response(conversation_id: str, outputs: List[Dict[str, Any]], usage: Usage) -> Dict[str, Any]:
    return {"object": "conversation.response", "conversation_id": conversation_id, "outputs": outputs, "usage": _usage_dict(usage)}


def _overrides(conv: Dict[str, Any], completion_args: Any) -> Dict[str, Any]:
    ov: Dict[str, Any] = {}
    args = dict(conv.get("completion_args") or {})
    if completion_args:
        args.update(completion_args.model_dump(exclude_none=True) if hasattr(completion_args, "model_dump") else dict(completion_args))
    if args:
        ov["completion_args"] = args
    if conv.get("agent_id"):
        if conv.get("instructions"):
            ov["instructions"] = conv["instructions"]
        if conv.get("tools"):
            ov["tools"] = conv["tools"]
        if conv.get("model"):
            ov["model"] = conv["model"]
    return ov


async def _run_turn(ctx: Any, conversation_id: str, inputs: Any, completion_args: Any = None, upto_seq: Optional[int] = None, new_conversation: bool = False) -> Dict[str, Any]:
    from app.providers.google import agent_runtime

    items = _normalise_inputs(inputs)
    async with _lock_for(conversation_id):
        conv, entries = await asyncio.to_thread(_history, ctx, conversation_id, upto_seq)

        def _validate() -> None:
            db = _session()
            try:
                _check_results(db, conversation_id, items)
            finally:
                db.close()

        await asyncio.to_thread(_validate)
        stored_inputs = await asyncio.to_thread(_write_entries, ctx, conversation_id, items)
        messages = entries_to_messages(entries + stored_inputs)
        agent_id = _agent_for(conv, entries)
        ov = _overrides(conv, completion_args)
        if agent_id:
            result = await agent_runtime.complete(ctx, agent_id, messages, ov)
        else:
            result = await agent_runtime.complete(ctx, "", messages, ov, agent=_inline_agent(conv))
        outputs = _outputs_from(result, agent_id, agent_id)
        stored = await asyncio.to_thread(_write_entries, ctx, conversation_id, outputs)
    return _response(conversation_id, stored, result.usage)


async def start(ctx: Any, agent_id: Optional[str] = None, model: Optional[str] = None, inputs: Any = None, instructions: Optional[str] = None,
                tools: Any = None, completion_args: Any = None, name: Optional[str] = None, store: bool = True, handoff_execution: str = "server",
                metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not agent_id and not model:
        model = settings.CHAT_DEFAULT_MODEL
    if agent_id:
        from app.providers.google import agent_registry

        await agent_registry.get_async(ctx, agent_id)  # NotFound early
    ca = completion_args.model_dump(exclude_none=True) if hasattr(completion_args, "model_dump") else completion_args
    conv = await asyncio.to_thread(_create, ctx, agent_id, model, instructions, tools, ca, name, metadata)
    try:
        return await _run_turn(ctx, conv["id"], inputs, None, new_conversation=True)
    except Exception:
        if not store:
            await asyncio.to_thread(delete, ctx, conv["id"])
        raise


async def append(ctx: Any, conversation_id: str, inputs: Any, completion_args: Any = None, store: bool = True, handoff_execution: str = "server") -> Dict[str, Any]:
    return await _run_turn(ctx, conversation_id, inputs, completion_args)


def _truncate_after(ctx: Any, conversation_id: str, from_entry_id: str) -> int:
    """Copy-free restart: entries after ``from_entry_id`` are removed; returns its seq."""
    from app.providers.models import ProviderConversationEntry

    db = _session()
    try:
        _load_conv(db, ctx, conversation_id)
        anchor = db.query(ProviderConversationEntry).filter_by(conversation_id=conversation_id, id=from_entry_id).first()
        if anchor is None:
            raise NotFound(message="Entry not found in this conversation")
        seq = int(anchor.seq)
        # restart replaces the anchor input and everything after it
        db.query(ProviderConversationEntry).filter(
            ProviderConversationEntry.conversation_id == conversation_id, ProviderConversationEntry.seq >= seq
        ).delete(synchronize_session=False)
        db.commit()
        return seq - 1
    finally:
        db.close()


async def restart(ctx: Any, conversation_id: str, from_entry_id: str, inputs: Any, completion_args: Any = None) -> Dict[str, Any]:
    async with _lock_for(conversation_id):
        await asyncio.to_thread(_truncate_after, ctx, conversation_id, from_entry_id)
    return await _run_turn(ctx, conversation_id, inputs, completion_args)


# --------------------------------------------------------------------------- streaming
def _event(kind: str, data: Dict[str, Any]) -> Dict[str, Any]:
    return {"event": kind, "data": data}


async def _stream_turn(ctx: Any, conversation_id: str, inputs: Any, completion_args: Any = None) -> AsyncIterator[Dict[str, Any]]:
    from app.providers.google import agent_runtime

    items = _normalise_inputs(inputs)
    lock = _lock_for(conversation_id)
    await lock.acquire()
    try:
        yield _event("conversation.response.started", {"conversation_id": conversation_id})
        try:
            conv, entries = await asyncio.to_thread(_history, ctx, conversation_id)

            def _validate() -> None:
                db = _session()
                try:
                    _check_results(db, conversation_id, items)
                finally:
                    db.close()

            await asyncio.to_thread(_validate)
            stored_inputs = await asyncio.to_thread(_write_entries, ctx, conversation_id, items)
            messages = entries_to_messages(entries + stored_inputs)
            agent_id = _agent_for(conv, entries)
            ov = _overrides(conv, completion_args)
            queue: asyncio.Queue = asyncio.Queue()

            async def on_event(kind: str, data: Dict[str, Any]) -> None:
                await queue.put(_event(kind, data))

            inline = None if agent_id else _inline_agent(conv)
            text: List[str] = []
            calls: Dict[int, Dict[str, str]] = {}
            server_entries: List[Dict[str, Any]] = []
            usage = Usage()
            current_agent = agent_id
            model = (inline or {}).get("model") or conv.get("model")
            msg_id = f"msg_{conversation_id[-8:]}_{len(entries) + len(stored_inputs)}"
            async for chunk in agent_runtime.stream(ctx, agent_id or "", messages, ov, on_event=on_event, agent=inline):
                while not queue.empty():
                    yield queue.get_nowait()
                if chunk.server_entry is not None:
                    server_entries.append(chunk.server_entry)
                    if chunk.server_entry.get("type") == "agent.handoff":
                        current_agent = chunk.server_entry.get("next_agent_id") or current_agent
                if chunk.content_delta:
                    text.append(chunk.content_delta)
                    yield _event("message.output.delta", {"content": chunk.content_delta, "id": msg_id, "model": model, "agent_id": current_agent})
                for d in chunk.tool_call_deltas:
                    slot = calls.setdefault(d.index, {"id": "", "name": "", "arguments": ""})
                    slot["id"] = d.id or slot["id"]
                    slot["name"] = d.name or slot["name"]
                    slot["arguments"] += d.arguments or ""
                    yield _event("function.call.delta", {"tool_call_id": slot["id"], "name": slot["name"], "arguments": d.arguments})
                if chunk.usage is not None:
                    usage = chunk.usage
            while not queue.empty():
                yield queue.get_nowait()
            from app.providers.ports import ToolCall

            result = ChatResult(
                id=msg_id, model=model or "", content="".join(text),
                tool_calls=[ToolCall(id=c["id"], name=c["name"], arguments=c["arguments"]) for _, c in sorted(calls.items())],
                usage=usage, server_entries=server_entries,
            )
            outputs = _outputs_from(result, agent_id, agent_id)
            await asyncio.to_thread(_write_entries, ctx, conversation_id, outputs)
            yield _event("conversation.response.done", {"usage": _usage_dict(usage)})
        except ProviderError as exc:
            yield _event("conversation.response.error", {"message": exc.message, "code": exc.status})
        except Exception as exc:  # the stream always ends with an event
            logger.exception("conversation stream failed")
            yield _event("conversation.response.error", {"message": str(exc) or type(exc).__name__, "code": 500})
    finally:
        lock.release()


async def start_stream(ctx: Any, agent_id: Optional[str] = None, model: Optional[str] = None, inputs: Any = None, instructions: Optional[str] = None,
                       tools: Any = None, completion_args: Any = None, name: Optional[str] = None, store: bool = True, handoff_execution: str = "server",
                       metadata: Optional[Dict[str, Any]] = None) -> AsyncIterator[Dict[str, Any]]:
    if not agent_id and not model:
        model = settings.CHAT_DEFAULT_MODEL
    if agent_id:
        from app.providers.google import agent_registry

        await agent_registry.get_async(ctx, agent_id)
    ca = completion_args.model_dump(exclude_none=True) if hasattr(completion_args, "model_dump") else completion_args
    conv = await asyncio.to_thread(_create, ctx, agent_id, model, instructions, tools, ca, name, metadata)
    async for ev in _stream_turn(ctx, conv["id"], inputs):
        yield ev


async def append_stream(ctx: Any, conversation_id: str, inputs: Any, completion_args: Any = None, store: bool = True, handoff_execution: str = "server") -> AsyncIterator[Dict[str, Any]]:
    await asyncio.to_thread(get, ctx, conversation_id)  # NotFound before the stream starts
    async for ev in _stream_turn(ctx, conversation_id, inputs, completion_args):
        yield ev


async def restart_stream(ctx: Any, conversation_id: str, from_entry_id: str, inputs: Any, completion_args: Any = None) -> AsyncIterator[Dict[str, Any]]:
    async with _lock_for(conversation_id):
        await asyncio.to_thread(_truncate_after, ctx, conversation_id, from_entry_id)
    async for ev in _stream_turn(ctx, conversation_id, inputs, completion_args):
        yield ev


# --------------------------------------------------------------------------- reads
def get(ctx: Any, conversation_id: str) -> Dict[str, Any]:
    db = _session()
    try:
        return _conv_dict(_load_conv(db, ctx, conversation_id))
    finally:
        db.close()


def get_history(ctx: Any, conversation_id: str) -> Dict[str, Any]:
    conv, entries = _history(ctx, conversation_id)
    return {"object": "conversation.history", "conversation_id": conv["id"], "entries": entries}


def get_messages(ctx: Any, conversation_id: str) -> Dict[str, Any]:
    conv, entries = _history(ctx, conversation_id)
    msgs = [e for e in entries if e["type"] in ("message.input", "message.output")]
    return {"object": "conversation.messages", "conversation_id": conv["id"], "messages": msgs}


def delete(ctx: Any, conversation_id: str) -> None:
    from app.providers.models import ProviderConversation, ProviderConversationEntry

    db = _session()
    try:
        row = _load_conv(db, ctx, conversation_id)
        db.query(ProviderConversationEntry).filter_by(conversation_id=row.id).delete(synchronize_session=False)
        db.query(ProviderConversation).filter_by(id=row.id).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def list(ctx: Any, page: int = 0, page_size: int = 100) -> List[Dict[str, Any]]:  # noqa: A001
    from app.providers.models import ProviderConversation

    db = _session()
    try:
        q = db.query(ProviderConversation)
        ws = _ws(ctx)
        if ws:
            q = q.filter(ProviderConversation.workspace_id == ws)
        size = max(1, min(int(page_size or 100), 500))
        rows = q.order_by(ProviderConversation.updated_at.desc()).offset(max(0, int(page or 0)) * size).limit(size).all()
        return [_conv_dict(r) for r in rows]
    finally:
        db.close()


def purge_workspace(ctx: Any) -> int:
    ids = [c["id"] for c in list(ctx, 0, 500)]
    for cid in ids:
        delete(ctx, cid)
    return len(ids)
