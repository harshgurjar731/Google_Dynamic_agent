"""``ExecutionLayer``: the final chat-pipeline layer. It runs the agent conversation on the
conversation store, as JSON or as an SSE stream, executes the tool calls the agent makes
(concurrently within a round, bounded by the guardrail round budget) and enforces the
agent's rules on the message and the answer.

If guardrails and streaming ever conflict, streaming gives way: the guardrail is a
security control, streaming is presentation. Answer rules force delivery without
streaming, because a streamed answer is on screen before it can be checked. The round
bound makes the guardrail envelope real — the model can ignore instructions, not the loop.
The stream loop iterates a synchronous SDK stream inside an async generator; each chunk
is read in a worker thread so the event loop (and the SSE consumer) never stalls.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections import OrderedDict
from typing import Any, AsyncIterator, Callable, Dict, List, Optional

from app.core.context import ImageData, PipelineContext
from app.core.layer import Layer, NextFn

logger = logging.getLogger(__name__)

_CONVERSATION_AGENTS: "OrderedDict[str, str]" = OrderedDict()
_CONVERSATION_AGENTS_MAX = 5000
_GUARDRAIL_STREAM_MARKERS = ("guardrails are not supported in streaming", "not supported in streaming mode")
_LIMIT_RESULT = "Tool call limit reached — do not call more tools. Answer now with what you have."
_SKIP_STREAM_EVENTS = ("tool_reference", "tool_reference.delta", "citation")


# --------------------------------------------------------------------------- helpers
def _g(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        value = obj.get(key, default)
    else:
        try:
            value = getattr(obj, key)
        except (AttributeError, KeyError):
            getter = getattr(obj, "get", None)
            value = getter(key, default) if callable(getter) else default
    return default if value is None else value


def _plain(obj: Any) -> Any:
    dump = getattr(obj, "model_dump", None)
    if callable(dump):
        return dump()
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_plain(v) for v in obj]
    return obj


def _text_of(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(_text_of(c) for c in (_plain(x) for x in content)
                       if not isinstance(c, dict) or c.get("type") in (None, "text") or "text" in c)
    if isinstance(content, dict):
        return str(content.get("text") or "")
    return str(_g(content, "text", "") or "")


def _build_user_inputs(query: str, image: Optional[ImageData]) -> Any:
    if not image:
        return query
    uri = f"data:{image.mime or 'image/png'};base64,{image.base64}"
    return [{"type": "message.input", "role": "user",
             "content": [{"type": "text", "text": query or ""}, {"type": "image_url", "image_url": uri}]}]


async def _user_inputs(ctx: PipelineContext, client: Any, agent_id: Optional[str]) -> Any:
    inputs = _build_user_inputs(ctx.query, ctx.image)
    if not ctx.attachments:
        return inputs
    from app.services import attachments
    from app.services.workflow_engine import agent_call

    model = None
    if agent_id:
        prof = await asyncio.to_thread(agent_call.profile, agent_id, client)
        model = (prof or {}).get("model")
    chunks: List[Dict[str, Any]] = [{"type": "text", "text": ctx.query or ""}]
    if ctx.image:
        chunks += inputs[0]["content"][1:]
    chunks += list(ctx.attachments)
    content = await asyncio.to_thread(attachments.resolve_content, client, chunks, model, "conversations")
    return [{"type": "message.input", "role": "user", "content": content}]


def _entries(result: Any) -> List[Any]:
    for key in ("outputs", "entries", "messages"):
        value = _g(result, key)
        if value:
            return list(value)
    return []


def _extract_response(result: Any) -> str:
    for entry in reversed(_entries(result)):
        etype = _g(entry, "type")
        role = _g(entry, "role")
        if etype in ("message.output", "message") or role == "assistant":
            if etype == "function.call":
                continue
            return _text_of(_plain(_g(entry, "content")))
    return ""


def _extract_stream_chunk(event: Any) -> Optional[str]:
    etype = _g(event, "event") or _g(event, "type")
    if etype in _SKIP_STREAM_EVENTS:
        return None
    data = _g(event, "data", event)
    dtype = _g(data, "type") or etype
    if dtype in _SKIP_STREAM_EVENTS:
        return None
    if dtype == "message.output.delta" or etype == "message.output.delta":
        text = _text_of(_plain(_g(data, "content")))
        return text or None
    choices = _g(data, "choices") or []
    for choice in choices:
        content = _g(_g(choice, "delta"), "content")
        if content:
            return _text_of(_plain(content))
    return None


def _last_entry_is_call(result: Any) -> bool:
    entries = _entries(result)
    return bool(entries) and _g(entries[-1], "type") == "function.call"


def _calls(result: Any) -> List[Dict[str, Any]]:
    out = []
    for entry in _entries(result):
        if _g(entry, "type") == "function.call":
            out.append({"tool_call_id": _g(entry, "tool_call_id") or _g(entry, "id"), "name": _g(entry, "name"),
                        "arguments": _g(entry, "arguments") or "{}"})
    return out


async def _execute_tool_call(tc: Dict[str, Any]) -> Dict[str, Any]:
    from app.services import tool_registry

    name = tc.get("name") or ""
    try:
        args = tc.get("arguments")
        if isinstance(args, str):
            args = json.loads(args) if args.strip() else {}
        result = await tool_registry.execute_tool(name, _plain(args) or {})
    except Exception as exc:  # noqa: BLE001 - the model sees the error and can explain it
        result = f"Error: {exc}"
    return {"type": "function.result", "tool_call_id": tc.get("tool_call_id"), "name": name,
            "result": result if isinstance(result, str) else json.dumps(result, default=str)}


async def _process_tool_calls_parallel(client: Any, result: Any, conv_id: str, max_rounds: int = 5,
                                       stats: Optional[Dict[str, Any]] = None) -> Any:
    stats = stats if stats is not None else {}
    stats.setdefault("rounds", 0)
    while _last_entry_is_call(result) and stats["rounds"] < max_rounds:
        calls = [c for c in _calls(result)]
        if not calls:
            break
        results = await asyncio.gather(*(_execute_tool_call(c) for c in calls))
        stats["rounds"] += 1
        result = await asyncio.to_thread(client.conversations.append, conversation_id=conv_id, inputs=list(results))
    stats["hit_limit"] = _last_entry_is_call(result)
    return result


def _remember(conversation_id: Optional[str], agent_id: Optional[str]) -> None:
    if not conversation_id or not agent_id:
        return
    _CONVERSATION_AGENTS[conversation_id] = agent_id
    _CONVERSATION_AGENTS.move_to_end(conversation_id)
    while len(_CONVERSATION_AGENTS) > _CONVERSATION_AGENTS_MAX:
        _CONVERSATION_AGENTS.popitem(last=False)


async def _agent_for_conversation(client: Any, conversation_id: Optional[str]) -> Optional[str]:
    if not conversation_id:
        return None
    hit = _CONVERSATION_AGENTS.get(conversation_id)
    if hit:
        return hit
    try:
        conv = await asyncio.to_thread(client.conversations.get, conversation_id)
        agent_id = _g(conv, "agent_id")
        _remember(conversation_id, agent_id)
        return agent_id
    except Exception as exc:  # noqa: BLE001
        logger.debug("conversation %s agent unknown: %s", conversation_id, exc)
        return None


def _is_guardrail_stream_refusal(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(m in text for m in _GUARDRAIL_STREAM_MARKERS)


async def _consume_stream_and_tools(client: Any, stream_method: Callable[..., Any], _depth: int = 0,
                                    _max_depth: int = 5, _stats: Optional[Dict[str, Any]] = None,
                                    **kwargs: Any) -> AsyncIterator[tuple]:
    """Yields ``(event, data)`` pairs: ``conversation_id`` once, ``text_chunk`` and ``status``."""
    stats = _stats if _stats is not None else {}
    stats.setdefault("rounds", 0)
    conversation_id = kwargs.get("conversation_id")
    announced = False
    beta_calls: "OrderedDict[str, Dict[str, str]]" = OrderedDict()
    std_calls: Dict[int, Dict[str, str]] = {}
    stream = iter(await asyncio.to_thread(stream_method, **kwargs))
    end = object()
    while True:
        # Each read waits in a worker thread, so the SSE consumer keeps draining the queue.
        event = await asyncio.to_thread(next, stream, end)
        if event is end:
            break
        etype = _g(event, "event") or _g(event, "type")
        data = _g(event, "data", event)
        cid = _g(data, "conversation_id")
        if cid and not conversation_id:
            conversation_id = cid
        if conversation_id and not announced:
            announced = True
            yield "conversation_id", conversation_id
        if etype == "function.call.delta" or _g(data, "type") == "function.call.delta":
            key = _g(data, "tool_call_id") or _g(data, "id") or str(len(beta_calls))
            slot = beta_calls.setdefault(key, {"tool_call_id": key, "name": "", "arguments": ""})
            slot["name"] = _g(data, "name") or slot["name"]
            slot["arguments"] += str(_g(data, "arguments", "") or "")
            continue
        for choice in _g(data, "choices") or []:
            for tc in _g(_g(choice, "delta"), "tool_calls") or []:
                idx = int(_g(tc, "index", 0) or 0)
                slot = std_calls.setdefault(idx, {"tool_call_id": "", "name": "", "arguments": ""})
                fn = _g(tc, "function")
                slot["tool_call_id"] = _g(tc, "id") or slot["tool_call_id"]
                slot["name"] = _g(fn, "name") or slot["name"]
                slot["arguments"] += str(_g(fn, "arguments", "") or "")
        chunk = _extract_stream_chunk(event)
        if chunk:
            yield "text_chunk", chunk
    calls = list(beta_calls.values()) + [std_calls[i] for i in sorted(std_calls)]
    stats["hit_limit"] = False
    if not calls or not conversation_id:
        return
    if _depth > _max_depth:
        stats["hit_limit"] = True
        return
    if _depth == _max_depth:
        stats["hit_limit"] = True
        yield "status", {"message": "Tool call limit reached — finishing the answer…"}
        results = [{"type": "function.result", "tool_call_id": c["tool_call_id"], "name": c["name"],
                    "result": _LIMIT_RESULT} for c in calls]
    else:
        yield "status", {"message": "Executing tools…"}
        results = list(await asyncio.gather(*(_execute_tool_call(c) for c in calls)))
        stats["rounds"] += 1
    yield "status", {"message": "Processing tool results…"}
    async for item in _consume_stream_and_tools(client, client.conversations.append_stream, _depth + 1, _max_depth,
                                                stats, conversation_id=conversation_id, inputs=results):
        if item[0] == "conversation_id":
            continue
        yield item


# --------------------------------------------------------------------------- the layer
class ExecutionLayer(Layer):
    name = "execution"
    label = "Run the agent"
    detail = "Holds the conversation and executes any tools the agent calls."

    # ---- rules
    async def _activate_rules(self, ctx: PipelineContext) -> Any:
        from app.rules import runtime, store

        subject = ctx.agent_id or ctx.created_agent_id or await _agent_for_conversation(ctx.client,
                                                                                         ctx.conversation_id)
        try:
            if ctx.metadata.get("agent_rules") is not None:
                rules = list(ctx.metadata["agent_rules"])
            elif subject:
                rules = await asyncio.to_thread(store.rules_for_agent, subject)
            else:
                rules = await asyncio.to_thread(store.effective_rules, "agent")
        except Exception as exc:  # noqa: BLE001
            logger.warning("rules unavailable for %s: %s", subject, exc)
            rules = []
        token = runtime.activate(rules, "agent", subject, ctx.conversation_id)
        ctx.metadata["_rule_context"] = runtime.current()
        return token

    def _rules(self, ctx: PipelineContext) -> List[Dict[str, Any]]:
        rc = ctx.metadata.get("_rule_context")
        return list(getattr(rc, "rules", None) or [])

    def _max_rounds(self, ctx: PipelineContext) -> int:
        from app.layers.agent.assembly_layer import MAX_TOOL_ROUNDS_KEY
        from app.rules.engine import tool_round_limit

        default = int(ctx.metadata.get(MAX_TOOL_ROUNDS_KEY) or 5)
        return tool_round_limit(self._rules(ctx), default)

    def _record(self, ctx: PipelineContext, outcomes: List[Dict[str, Any]]) -> None:
        from app.rules import runtime

        rc = ctx.metadata.get("_rule_context")
        if outcomes:
            runtime.record(outcomes, getattr(rc, "scope", "agent"), getattr(rc, "subject_id", None),
                           ctx.conversation_id, rc)

    async def _screen_message(self, ctx: PipelineContext) -> bool:
        """Returns True when a rule refused the message (the refusal is the answer)."""
        from app.rules import engine, runtime

        rules = self._rules(ctx)
        if not rules:
            return False
        outcomes, refusal = engine.check_message(ctx.query or "", rules)
        self._record(ctx, outcomes)
        if not refusal:
            return False
        rc = ctx.metadata.get("_rule_context")
        rows = runtime.summarise(getattr(rc, "outcomes", None) or outcomes)
        agent_id = ctx.agent_id or ctx.created_agent_id or getattr(rc, "subject_id", None)
        ctx.response_text = refusal
        ctx.result = {"response": refusal, "conversation_id": ctx.conversation_id, "agent_id": agent_id,
                      "agent_name": (ctx.agent_config or {}).get("name"), "blocked_by_rule": True,
                      "rule_outcomes": rows}
        if ctx.stream:
            ctx.emit("text_chunk", refusal)
            ctx.emit("rule_outcomes", rows)
            ctx.emit("done", json.dumps({"agent_id": agent_id, "agent_name": (ctx.agent_config or {}).get("name")}))
        return True

    def _apply_answer_rules(self, ctx: PipelineContext, text: str) -> str:
        from app.rules import engine

        rules = engine.answer_rules(self._rules(ctx))
        if not rules:
            return text
        checked, outcomes, refusal = engine.check_answer(text, rules)
        self._record(ctx, outcomes)
        return refusal if refusal else checked

    def _finish_rules(self, ctx: PipelineContext) -> None:
        from app.rules import engine, runtime

        rc = ctx.metadata.get("_rule_context")
        if rc is None:
            return
        stats = ctx.metadata.get("_tool_stats") or {}
        self._record(ctx, engine.tool_limit_outcomes(self._rules(ctx), int(stats.get("rounds") or 0),
                                                     bool(stats.get("hit_limit"))))
        rows = runtime.summarise(rc.outcomes)
        if not rows:
            return
        ctx.emit("rule_outcomes", rows)
        if isinstance(ctx.result, dict):
            ctx.result["rule_outcomes"] = rows

    # ---- JSON
    async def _handle_json(self, ctx: PipelineContext) -> None:
        from app.services import tool_registry

        client = ctx.client
        stats: Dict[str, Any] = ctx.metadata.setdefault("_tool_stats", {})
        max_rounds = self._max_rounds(ctx)
        if ctx.conversation_id:
            agent_id = await _agent_for_conversation(client, ctx.conversation_id)
            tool_registry.CURRENT_AGENT.set(agent_id)
            inputs = await _user_inputs(ctx, client, agent_id)
            result = await asyncio.to_thread(client.conversations.append, conversation_id=ctx.conversation_id,
                                             inputs=inputs)
            result = await _process_tool_calls_parallel(client, result, ctx.conversation_id, max_rounds, stats)
            text = self._apply_answer_rules(ctx, _extract_response(result))
            ctx.response_text = text
            out_agent = next((_g(e, "agent_id") for e in reversed(_entries(result)) if _g(e, "agent_id")), agent_id)
            ctx.result = {"response": text, "conversation_id": ctx.conversation_id, "agent_id": out_agent,
                          "agent_name": None, "model": next((_g(e, "model") for e in reversed(_entries(result))
                                                             if _g(e, "model")), None),
                          "tools_used": None, "is_followup": True}
            return
        agent_id = ctx.agent_id or ctx.created_agent_id
        if not agent_id:
            ctx.set_error("No agent_id available for execution")
            return
        tool_registry.CURRENT_AGENT.set(agent_id)
        inputs = await _user_inputs(ctx, client, agent_id)
        result = await asyncio.to_thread(client.conversations.start, agent_id=agent_id, inputs=inputs)
        conv_id = _g(result, "conversation_id")
        _remember(conv_id, agent_id)
        ctx.conversation_id = conv_id
        result = await _process_tool_calls_parallel(client, result, conv_id, max_rounds, stats)
        text = self._apply_answer_rules(ctx, _extract_response(result))
        ctx.response_text = text
        cfg = ctx.agent_config or {}
        ctx.result = {"response": text, "conversation_id": conv_id, "agent_id": agent_id,
                      "agent_name": cfg.get("name"), "agent_description": cfg.get("description"),
                      "model": cfg.get("model"), "tools_used": cfg.get("tools"),
                      "temperature": cfg.get("temperature"), "is_followup": False}

    # ---- streaming
    async def _deliver_without_streaming(self, ctx: PipelineContext, reason: str) -> None:
        ctx.emit("status", {"message": "Answer rules are active on this agent, so the answer is checked and arrives "
                                       "complete rather than word by word." if reason == "rules" else
                            "Guardrails are active on this agent, so the answer arrives complete rather than "
                            "word by word."})
        await self._handle_json(ctx)
        if ctx.error:
            return
        res = ctx.result or {}
        ctx.emit("text_chunk", res.get("response") or "")
        if res.get("conversation_id"):
            ctx.emit("conversation_id", res["conversation_id"])
        ctx.emit("done", json.dumps({"agent_id": res.get("agent_id"), "agent_name": res.get("agent_name")}))

    async def _handle_stream(self, ctx: PipelineContext) -> None:
        from app.rules import engine

        if engine.answer_rules(self._rules(ctx)):
            await self._deliver_without_streaming(ctx, reason="rules")
            return
        guardrails = getattr(ctx.agent_spec, "guardrails", None)
        if ctx.created_agent_id and not ctx.agent_id and not ctx.conversation_id and guardrails is not None \
                and getattr(guardrails, "enabled", False):
            await self._deliver_without_streaming(ctx, reason="guardrails")
            return
        try:
            await self._stream(ctx)
        except Exception as exc:  # noqa: BLE001
            if not _is_guardrail_stream_refusal(exc):
                raise
            logger.info("streaming refused with guardrails; delivering without streaming")
            await self._deliver_without_streaming(ctx, reason="guardrails")

    async def _pump(self, ctx: PipelineContext, method: Callable[..., Any], **kwargs: Any) -> str:
        stats: Dict[str, Any] = ctx.metadata.setdefault("_tool_stats", {})
        parts: List[str] = []
        async for event, data in _consume_stream_and_tools(ctx.client, method, 0, self._max_rounds(ctx), stats,
                                                           **kwargs):
            if event == "conversation_id":
                ctx.conversation_id = ctx.conversation_id or data
                ctx.emit("conversation_id", data)
            elif event == "text_chunk":
                parts.append(data)
                ctx.emit("text_chunk", data)
            else:
                ctx.emit(event, data)
        ctx.response_text = "".join(parts)
        return ctx.response_text

    async def _stream(self, ctx: PipelineContext) -> None:
        client = ctx.client
        if ctx.conversation_id:
            agent_id = await _agent_for_conversation(client, ctx.conversation_id)
            ctx.emit("status", {"message": "Continuing conversation…"})
            inputs = await _user_inputs(ctx, client, agent_id)
            text = await self._pump(ctx, client.conversations.append_stream, conversation_id=ctx.conversation_id,
                                    inputs=inputs)
            ctx.result = {"response": text, "conversation_id": ctx.conversation_id, "agent_id": agent_id,
                          "is_followup": True}
            ctx.emit("done", "done")
            return
        agent_id = ctx.agent_id or ctx.created_agent_id
        if not agent_id:
            ctx.set_error("No agent_id available for execution")
            return
        preselected = bool(ctx.agent_id)
        ctx.emit("status", {"message": "Processing with selected agent…" if preselected
                            else "Processing your query…"})
        inputs = await _user_inputs(ctx, client, agent_id)
        text = await self._pump(ctx, client.conversations.start_stream, agent_id=agent_id, inputs=inputs)
        _remember(ctx.conversation_id, agent_id)
        cfg = ctx.agent_config or {}
        ctx.result = {"response": text, "conversation_id": ctx.conversation_id, "agent_id": agent_id,
                      "agent_name": cfg.get("name"), "is_followup": False}
        if preselected:
            ctx.emit("done", "done")
        else:
            ctx.emit("done", json.dumps({"agent_id": agent_id, "agent_name": cfg.get("name")}))

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.rules import runtime

        token = await self._activate_rules(ctx)
        try:
            if not await self._screen_message(ctx):
                if ctx.stream:
                    await self._handle_stream(ctx)
                else:
                    await self._handle_json(ctx)
                self._finish_rules(ctx)
        finally:
            runtime.reset(token)
        return await next(ctx)
