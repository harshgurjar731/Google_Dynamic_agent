"""Direct chat completions for the Playground and agent chat.

Against a model or an agent: a local tool-execution loop, attachments converted for
the target model, a reasoning model's "thinking" kept apart from the answer, and SSE
streaming without blocking the event loop.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from functools import partial
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from app.config import map_model_name, settings
from app.core.events import SSEEvent
from app.exceptions import ProviderAPIError

MAX_TOOL_ROUNDS = 5


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _dump(obj: Any) -> Any:
    dump = getattr(obj, "model_dump", None)
    if callable(dump):
        return dump()
    return obj


def _choice_message(choice: Any) -> Any:
    """``choice.message``, or the last of ``choice.messages`` (server-executed built-in tools)."""
    msg = _get(choice, "message")
    if msg is not None:
        return msg
    msgs = _get(choice, "messages") or []
    return msgs[-1] if msgs else None


def split_content(content: Any) -> Tuple[str, str]:
    """``(answer, thinking)`` from a string, None/Unset or a list of chunks."""
    if content is None or isinstance(content, (int, float)):
        return "", ""
    if isinstance(content, str):
        return content, ""
    if not isinstance(content, list):
        if type(content).__name__ in ("Unset", "UnsetType"):
            return "", ""
        return str(content), ""
    answer: List[str] = []
    thinking: List[str] = []
    for chunk in content:
        ctype = _get(chunk, "type")
        if ctype == "thinking":
            inner = _get(chunk, "thinking")
            if isinstance(inner, list):
                for part in inner:
                    text = _get(part, "text") if not isinstance(part, str) else part
                    if text:
                        thinking.append(text)
            elif inner:
                thinking.append(str(inner))
        elif ctype in (None, "text"):
            text = chunk if isinstance(chunk, str) else _get(chunk, "text")
            if text:
                answer.append(text)
    return "".join(answer), "".join(thinking)


def _has_content(msg: Dict[str, Any]) -> bool:
    content = msg.get("content")
    if isinstance(content, str):
        return bool(content.strip())
    if isinstance(content, list):
        for c in content:
            if isinstance(c, dict) and c.get("type") in ("attachment", "image_url", "input_audio", "document_url"):
                return True
            if isinstance(c, dict) and (c.get("text") or "").strip():
                return True
    return False


def clean_history(raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for m in raw or []:
        m = dict(_dump(m) or {})
        role = m.get("role")
        if role == "assistant":
            answer, _thinking = split_content(m.get("content"))
            msg: Dict[str, Any] = {"role": "assistant", "content": answer}
            if m.get("tool_calls"):
                msg["tool_calls"] = m["tool_calls"]
            if not answer and not m.get("tool_calls"):
                continue
        elif role in ("user", "system"):
            if not _has_content(m):
                continue
            msg = {"role": role, "content": m.get("content")}
        else:
            msg = {"role": role, "content": m.get("content")}
        for key in ("name", "tool_call_id"):
            if m.get(key):
                msg[key] = m[key]
        out.append(msg)
    return out


def _target(kwargs: Dict[str, Any]) -> Tuple[str, str]:
    """``(model, api)`` the attachments are prepared for."""
    if kwargs.get("agent_id"):
        try:
            from app.services.workflow_engine import agent_call

            prof = agent_call.profile(kwargs["agent_id"]) or {}
            return prof.get("model") or "", "agents"
        except Exception:  # noqa: BLE001
            return "", "agents"
    return kwargs.get("model") or "", "chat"


def _prepared(client: Any, kwargs: Dict[str, Any], force_text: Any = None) -> Dict[str, Any]:
    from app.services import attachments

    messages = kwargs.get("messages") or []
    if not attachments.has_attachments(messages):
        return kwargs
    model, api = _target(kwargs)
    return {**kwargs, "messages": attachments.resolve_messages(client, messages, model, api, force_text)}


def _refusal(kwargs: Dict[str, Any], exc: Exception) -> List[str]:
    from app.services import attachments

    kinds = sorted(attachments.refused_kinds(exc))
    if kinds:
        key = kwargs.get("model") or kwargs.get("agent_id") or ""
        if kwargs.get("agent_id"):
            key = _target(kwargs)[0] or key
        attachments.remember_refusal(key, kinds)
    return kinds


def _sampling(data: Dict[str, Any], kwargs: Dict[str, Any]) -> None:
    temperature = data.get("temperature")
    top_p = data.get("top_p")
    if temperature is not None:
        kwargs["temperature"] = temperature
    if top_p is not None and not (temperature == 0 and float(top_p) < 1):
        kwargs["top_p"] = top_p


def _base_kwargs(data: Dict[str, Any]) -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {"messages": clean_history(data.get("messages") or [])}
    if data.get("agent_id"):
        kwargs["agent_id"] = data["agent_id"]  # agents.complete() rejects `model`
    else:
        kwargs["model"] = map_model_name(data.get("model") or settings.CHAT_DEFAULT_MODEL)
    for key in ("max_tokens", "tools", "tool_choice", "response_format", "random_seed", "parallel_tool_calls"):
        if data.get(key) is not None:
            kwargs[key] = data[key]
    if not data.get("agent_id"):
        _sampling(data, kwargs)
        if data.get("safe_prompt") is not None:
            kwargs["safe_prompt"] = data["safe_prompt"]
    return kwargs


def _call(client: Any, kwargs: Dict[str, Any]) -> Any:
    if kwargs.get("agent_id"):
        args = dict(kwargs)
        agent_id = args.pop("agent_id")
        return client.agents.complete(agent_id=agent_id, **args)
    return client.chat.complete(**kwargs)


def _tool_calls_of(msg: Any) -> List[Any]:
    return list(_get(msg, "tool_calls") or [])


async def chat_completion(client: Any, data: Dict[str, Any]) -> Dict[str, Any]:
    from app.services import tool_registry

    kwargs = _base_kwargs(data)
    token = tool_registry.CURRENT_AGENT.set(data.get("agent_id"))
    try:
        prepared = await asyncio.to_thread(_prepared, client, kwargs)
        response = None
        msg = None
        for _round in range(MAX_TOOL_ROUNDS):
            try:
                response = await asyncio.to_thread(_call, client, prepared)
            except Exception as exc:  # noqa: BLE001
                kinds = _refusal(kwargs, exc)
                if not kinds:
                    raise
                prepared = await asyncio.to_thread(_prepared, client, kwargs, kinds)
                response = await asyncio.to_thread(_call, client, prepared)
            choice = (_get(response, "choices") or [None])[0]
            msg = _choice_message(choice)
            calls = _tool_calls_of(msg)
            if not calls:
                break
            answer, _ = split_content(_get(msg, "content"))
            assistant = {"role": "assistant", "content": answer,
                         "tool_calls": [_dump(c) for c in calls]}
            prepared = {**prepared, "messages": list(prepared["messages"]) + [assistant]}
            kwargs = {**kwargs, "messages": list(kwargs["messages"]) + [assistant]}
            for call in calls:
                fn = _get(call, "function") or {}
                name = _get(fn, "name") or ""
                raw_args = _get(fn, "arguments") or "{}"
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    result = await tool_registry.execute_tool(name, args)
                except Exception as exc:  # noqa: BLE001
                    result = f"Error: {exc}"
                tool_msg = {"role": "tool", "name": name, "content": str(result), "tool_call_id": _get(call, "id")}
                prepared["messages"].append(tool_msg)
                kwargs["messages"].append(tool_msg)
        choice = (_get(response, "choices") or [None])[0]
        answer, thinking = split_content(_get(msg, "content"))
        out_msg: Dict[str, Any] = {"role": _get(msg, "role") or "assistant", "content": answer}
        if thinking:
            out_msg["thinking"] = thinking
        if _tool_calls_of(msg):
            out_msg["tool_calls"] = [_dump(c) for c in _tool_calls_of(msg)]
        usage = _dump(_get(response, "usage")) or {}
        return {
            "id": _get(response, "id") or f"chat-{uuid.uuid4().hex[:12]}",
            "object": "chat.completion",
            "model": _get(response, "model") or kwargs.get("model") or "",
            "choices": [{"index": 0, "message": out_msg, "finish_reason": _get(choice, "finish_reason")}],
            "created": _get(response, "created") or int(time.time()),
            "usage": usage if isinstance(usage, dict) else {},
        }
    except ProviderAPIError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ProviderAPIError(f"Chat completion failed: {_readable(exc)}", 502) from exc
    finally:
        tool_registry.CURRENT_AGENT.reset(token)


def _readable(exc: Any) -> str:
    text = getattr(exc, "message", None) or str(exc)
    m = re.search(r'"message"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
    status = getattr(exc, "status", None) or getattr(exc, "status_code", None)
    if m:
        msg = m.group(1).encode().decode("unicode_escape", errors="ignore")
        return f"{msg} ({status})" if status else msg
    return text[:400]


def _open_stream(client: Any, kwargs: Dict[str, Any]) -> Any:
    if kwargs.get("agent_id"):
        args = dict(kwargs)
        agent_id = args.pop("agent_id")
        return client.agents.stream(agent_id=agent_id, **args)
    return client.chat.stream(**kwargs)


def _delta_of(event: Any) -> Tuple[str, str, Optional[str]]:
    data = _get(event, "data") or event
    choices = _get(data, "choices") or []
    if not choices:
        return "", "", None
    choice = choices[0]
    delta = _get(choice, "delta") or {}
    answer, thinking = split_content(_get(delta, "content"))
    extra = _get(delta, "thinking")
    if extra:
        if isinstance(extra, list):
            thinking += "".join((_get(p, "text") or "") if not isinstance(p, str) else p for p in extra)
        else:
            thinking += str(extra)
    return answer, thinking, _get(choice, "finish_reason")


async def stream_chat_completion(client: Any, data: Dict[str, Any]) -> AsyncIterator[str]:
    from app.services import tool_registry
    from app.services.sdk_offload import iter_sync_stream

    kwargs = _base_kwargs(data)
    if not any(m.get("role") == "user" for m in kwargs["messages"]):
        yield SSEEvent("error", {"message": "There is no message to answer."}).serialize()
        return
    token = tool_registry.CURRENT_AGENT.set(data.get("agent_id"))
    try:
        prepared = await asyncio.to_thread(_prepared, client, kwargs)
        got_answer = False
        got_thinking = False
        finish: Optional[str] = None
        retried = False
        while True:
            started = False
            try:
                async for event in iter_sync_stream(partial(_open_stream, client, prepared)):
                    answer, thinking, reason = _delta_of(event)
                    if reason:
                        finish = reason
                    if thinking:
                        started = got_thinking = True
                        yield SSEEvent("thinking_chunk", thinking).serialize()
                    if answer:
                        started = got_answer = True
                        yield SSEEvent("text_chunk", answer).serialize()
                break
            except Exception as exc:  # noqa: BLE001
                kinds = _refusal(kwargs, exc) if not started and not retried else []
                if not kinds:
                    raise
                retried = True
                yield SSEEvent("status", {"message": f"This model does not take {' or '.join(kinds)} input — "
                                                     f"sending it as text instead"}).serialize()
                prepared = await asyncio.to_thread(_prepared, client, kwargs, kinds)
        if not got_answer:
            if got_thinking and finish == "length":
                msg = ("The model used its whole token budget thinking and gave no answer. Raise Max tokens or ask a "
                       "shorter question.")
            else:
                msg = "The model returned no answer. Try again, or pick another model."
            yield SSEEvent("error", {"message": msg}).serialize()
            return
        yield SSEEvent("done", {}).serialize()
    except Exception as exc:  # noqa: BLE001
        yield SSEEvent("error", {"message": _readable(exc)}).serialize()
    finally:
        tool_registry.CURRENT_AGENT.reset(token)
