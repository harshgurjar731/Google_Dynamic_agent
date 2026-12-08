"""One agent turn on Gemini from a stored agent definition.

Built-in tools (``web_search``, ``document_library``, ``code_interpreter``,
``image_generation``) and connector tools run server-side; user ``function`` tools
are handed back to the caller; ``transfer_to_<agent>`` functions switch agents
(server-side handoff). Guardrails screen the input before the first model call and
the final text after the last one.

Every server-side execution is recorded as a ``server_entries`` item
(``tool.execution`` / ``agent.handoff``) so ``conversations.py`` can persist it and
traces/UI badges read the same names as before.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from dataclasses import replace
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Tuple

from app.config import settings
from app.providers.errors import NotFound, ProviderError, SafetyBlocked
from app.providers.ports import ChatChunk, ChatResult, ToolCall, ToolCallDelta, Usage

logger = logging.getLogger(__name__)

BUILTINS = ("web_search", "document_library", "code_interpreter", "image_generation")
FN_NAME = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_.-]{0,63}$")
_UNSAFE = re.compile(r"[^a-zA-Z0-9_.-]+")

BUILTIN_DECLS: Dict[str, Dict[str, Any]] = {
    "web_search": {
        "description": "Search the web for current information. Returns results with titles, URLs and snippets.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "The search query."}}, "required": ["query"]},
    },
    "document_library": {
        "description": "Search the agent's document libraries and return the most relevant passages with their sources.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "What to look for."}}, "required": ["query"]},
    },
    "code_interpreter": {
        "description": "Run Python code to compute, analyse data or produce files. Describe the task; the code is written and executed for you.",
        "parameters": {"type": "object", "properties": {"task": {"type": "string", "description": "The computation or analysis to perform."}}, "required": ["task"]},
    },
    "image_generation": {
        "description": "Generate an image from a text prompt.",
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "A detailed description of the image."},
                "size": {"type": "string", "description": "Optional size such as 1024x1024 or an aspect ratio such as 16:9."},
            },
            "required": ["prompt"],
        },
    },
}

EventCallback = Callable[[str, Dict[str, Any]], Awaitable[None]]


# --------------------------------------------------------------------------- names
def safe_name(name: str, taken: Optional[set] = None) -> str:
    """A Gemini-valid function name (<=64 chars), unique within ``taken``."""
    s = _UNSAFE.sub("_", name or "fn")
    if not re.match(r"^[a-zA-Z_]", s):
        s = "_" + s
    s = s[:64]
    if taken is not None:
        base, i = s, 2
        while s in taken:
            suffix = f"_{i}"
            s = base[: 64 - len(suffix)] + suffix
            i += 1
        taken.add(s)
    return s


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


# --------------------------------------------------------------------------- tool plan
class ToolPlan:
    """Function declarations for one agent plus the reverse map of synthetic names."""

    def __init__(self) -> None:
        self.tools: List[Dict[str, Any]] = []
        self.kind: Dict[str, Tuple[str, Any]] = {}  # gemini name -> (kind, payload)
        self.taken: set = set()

    def add(self, name: str, description: str, parameters: Dict[str, Any], kind: str, payload: Any) -> str:
        gname = safe_name(name, self.taken)
        self.tools.append({"type": "function", "function": {"name": gname, "description": description or "", "parameters": parameters or {"type": "object", "properties": {}}}})
        self.kind[gname] = (kind, payload)
        return gname


def _connector_ref(tool: Dict[str, Any]) -> Optional[str]:
    return tool.get("connector_id") or tool.get("connector") or tool.get("id") or tool.get("name")


async def build_plan(ctx: Any, agent: Dict[str, Any], extra_tools: Optional[List[Dict[str, Any]]] = None) -> ToolPlan:
    from app.providers.google import agent_registry, connectors

    plan = ToolPlan()
    tools = list(agent.get("tools") or []) + list(extra_tools or [])
    seen_builtin: set = set()
    for t in tools:
        ttype = t.get("type") or "function"
        if ttype == "function":
            fn = t.get("function") or t
            name = fn.get("name")
            if not name:
                continue
            if not FN_NAME.match(name):
                logger.info("function name %r is not valid on Gemini; renamed", name)
            plan.add(name, fn.get("description") or "", fn.get("parameters") or {}, "user", name)
        elif ttype in BUILTINS or ttype == "web_search_premium":
            bname = "web_search" if ttype == "web_search_premium" else ttype
            if bname in seen_builtin:
                continue
            seen_builtin.add(bname)
            decl = BUILTIN_DECLS[bname]
            plan.add(bname, decl["description"], decl["parameters"], "builtin", bname)
        elif ttype == "connector":
            ref = _connector_ref(t)
            if not ref:
                continue
            try:
                conn = await asyncio.to_thread(connectors.get_connector, ctx, ref)
            except NotFound:
                logger.info("agent %s names a missing connector %s", agent.get("id"), ref)
                continue
            if not await asyncio.to_thread(connectors.is_active, ctx, conn["id"]):
                continue
            for ct in await connectors.list_tools(ctx, conn["id"], t.get("credentials_name")):
                payload = {"connector_id": conn["id"], "connector": conn["name"], "tool": ct["name"], "credentials_name": t.get("credentials_name")}
                kind = "user" if ct.get("requires_confirmation") else "connector"
                plan.add(f"{conn['name']}__{ct['name']}", ct.get("description") or "", ct.get("inputSchema") or {}, kind, payload)
    for target in agent.get("handoffs") or []:
        try:
            other = await agent_registry.get_async(ctx, target)
        except NotFound:
            continue
        plan.add(
            f"transfer_to_{agent_registry.slug(other['name'])}",
            f"Hand the conversation over to the agent '{other['name']}'. {other.get('description') or ''}".strip(),
            {"type": "object", "properties": {"reason": {"type": "string", "description": "Why the handoff is needed."}}},
            "handoff",
            other["id"],
        )
    return plan


# --------------------------------------------------------------------------- request
def _completion_args(agent: Dict[str, Any], overrides: Dict[str, Any]) -> Dict[str, Any]:
    args = dict(agent.get("completion_args") or {})
    args.update({k: v for k, v in (overrides.get("completion_args") or {}).items() if v is not None})
    for key in ("temperature", "top_p", "max_tokens", "random_seed", "stop", "response_format", "tool_choice", "reasoning_effort", "want_thinking", "timeout_ms"):
        if overrides.get(key) is not None:
            args[key] = overrides[key]
    return args


def _request(agent: Dict[str, Any], plan: ToolPlan, messages: List[Dict[str, Any]], overrides: Dict[str, Any]) -> Dict[str, Any]:
    system = (overrides.get("instructions") if overrides.get("instructions") is not None else agent.get("instructions")) or ""
    msgs = [m for m in messages if _role(m) != "system"]
    extra_system = [_content_text(m) for m in messages if _role(m) == "system"]
    system = "\n\n".join([s for s in [system] + extra_system if s])
    req = _completion_args(agent, overrides)
    req.update({
        "model": overrides.get("model") or agent.get("model") or settings.ORCHESTRATOR_MODEL,
        "messages": ([{"role": "system", "content": system}] if system else []) + msgs,
        "tools": plan.tools or None,
        "guardrails": agent.get("guardrails"),
    })
    return req


def _role(m: Any) -> str:
    return (m.get("role") if isinstance(m, dict) else getattr(m, "role", "")) or ""


def _content_text(m: Any) -> str:
    c = m.get("content") if isinstance(m, dict) else getattr(m, "content", "")
    if isinstance(c, str):
        return c
    parts = []
    for p in c or []:
        if isinstance(p, dict) and p.get("type") == "text":
            parts.append(p.get("text") or "")
    return "\n".join(parts)


def _last_user_text(messages: List[Dict[str, Any]]) -> str:
    for m in reversed(messages):
        if _role(m) == "user":
            return _content_text(m)
    return ""


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "".join(c.get("text", "") for c in content or [] if isinstance(c, dict))


def _args(call: ToolCall) -> Dict[str, Any]:
    try:
        v = json.loads(call.arguments or "{}")
        return v if isinstance(v, dict) else {"value": v}
    except ValueError:
        return {"raw": call.arguments}


def _add_usage(a: Usage, b: Optional[Usage]) -> Usage:
    if b is None:
        return a
    return Usage(a.prompt_tokens + b.prompt_tokens, a.completion_tokens + b.completion_tokens, a.total_tokens + b.total_tokens)


# --------------------------------------------------------------------------- execution
async def _run_server_call(ctx: Any, agent: Dict[str, Any], kind: str, payload: Any, call: ToolCall) -> Tuple[Any, Optional[str]]:
    from app.providers.google import builtin_tools, connectors

    args = _args(call)
    try:
        if kind == "builtin":
            out = await builtin_tools.run(ctx, payload, args, agent)
            return out, (out.get("error") if isinstance(out, dict) else None)
        if kind == "connector":
            out = await connectors.call_tool(ctx, payload["connector_id"], payload["tool"], args, payload.get("credentials_name"))
            return out, (_text(out.get("content")) if out.get("isError") else None)
    except Exception as exc:  # error text goes back to the model as the tool output
        msg = getattr(exc, "message", None) or str(exc) or type(exc).__name__
        return {"error": msg}, msg
    return {"error": f"Unknown server tool {call.name}"}, "unknown tool"


async def _screen_input(ctx: Any, agent: Dict[str, Any], messages: List[Dict[str, Any]]) -> None:
    from app.providers.google import safety

    if not agent.get("guardrails"):
        return
    verdict = await safety.screen_input(ctx, agent["guardrails"], _last_user_text(messages))
    if verdict.blocked:
        raise SafetyBlocked(message=safety.refusal_message(verdict), details={"categories": verdict.categories_hit, "direction": "input"})


async def _screen_output(ctx: Any, agent: Dict[str, Any], text: str) -> None:
    from app.providers.google import safety

    if not agent.get("guardrails") or not text:
        return
    verdict = await safety.screen_output(ctx, agent["guardrails"], text)
    if verdict.blocked:
        raise SafetyBlocked(message=safety.refusal_message(verdict), details={"categories": verdict.categories_hit, "direction": "output"})


async def _load_agent(ctx: Any, agent_id: str) -> Dict[str, Any]:
    from app.providers.google import agent_registry

    return await agent_registry.get_async(ctx, agent_id)


class _Turn:
    """Shared loop state for ``complete`` and ``stream``."""

    def __init__(self, ctx: Any, agent: Dict[str, Any], messages: List[Dict[str, Any]], overrides: Dict[str, Any], on_event: Optional[EventCallback]) -> None:
        self.ctx = ctx
        self.agent = agent
        self.history = [dict(m) if isinstance(m, dict) else m for m in messages]
        self.overrides = dict(overrides or {})
        self.on_event = on_event
        self.entries: List[Dict[str, Any]] = []
        self.usage = Usage()
        self.plan: Optional[ToolPlan] = None

    async def emit(self, event: str, data: Dict[str, Any]) -> None:
        if self.on_event is not None:
            try:
                await self.on_event(event, data)
            except Exception as exc:
                logger.debug("event callback failed: %s", exc)

    async def prepare(self) -> Dict[str, Any]:
        if self.plan is None:
            self.plan = await build_plan(self.ctx, self.agent, self.overrides.get("tools"))
        return _request(self.agent, self.plan, self.history, self.overrides)

    async def handle_calls(self, content: Any, calls: List[ToolCall]) -> Tuple[List[ToolCall], bool]:
        """Run server-side calls; returns (user calls, handed_off)."""
        assert self.plan is not None
        user_calls: List[ToolCall] = []
        server: List[Tuple[ToolCall, str, Any]] = []
        handoff: Optional[Tuple[ToolCall, str]] = None
        for c in calls:
            kind, payload = self.plan.kind.get(c.name, ("user", c.name))
            if kind == "user":
                original = payload if isinstance(payload, str) else c.name
                user_calls.append(ToolCall(id=c.id, name=original, arguments=c.arguments))
            elif kind == "handoff":
                handoff = handoff or (c, payload)
            else:
                server.append((c, kind, payload))
        if not server and handoff is None:
            return user_calls, False
        # the assistant turn with only the calls we answer here
        answered = [c for c, _, _ in server] + ([handoff[0]] if handoff else [])
        self.history.append({"role": "assistant", "content": content or "", "tool_calls": [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}} for c in answered]})

        async def one(c: ToolCall, kind: str, payload: Any) -> Tuple[ToolCall, Any, Optional[str]]:
            await self.emit("tool.execution.started", {"name": c.name, "id": c.id, "arguments": c.arguments})
            out, err = await _run_server_call(self.ctx, self.agent, kind, payload, c)
            await self.emit("tool.execution.done", {"name": c.name, "id": c.id})
            return c, out, err

        results = await asyncio.gather(*(one(c, k, p) for c, k, p in server))
        for c, out, err in results:
            entry = {"type": "tool.execution", "id": _new_id("tool"), "tool_call_id": c.id, "name": c.name, "arguments": c.arguments, "output": out}
            if err:
                entry["error"] = err
            self.entries.append(entry)
            self.history.append({"role": "tool", "tool_call_id": c.id, "name": c.name, "content": json.dumps(out, default=str)})
        if handoff is not None:
            c, target = handoff
            previous = self.agent["id"]
            await self.emit("agent.handoff.started", {"previous_agent_id": previous, "next_agent_id": target, "id": c.id})
            new_agent = await _load_agent(self.ctx, target)
            self.entries.append({"type": "agent.handoff", "id": _new_id("handoff"), "previous_agent_id": previous, "next_agent_id": target})
            self.history.append({"role": "tool", "tool_call_id": c.id, "name": c.name, "content": json.dumps({"status": "transferred", "agent": new_agent["name"]})})
            self.agent = new_agent
            self.plan = None
            self.overrides.pop("instructions", None)
            await self.emit("agent.handoff.done", {"previous_agent_id": previous, "next_agent_id": target, "id": c.id})
            return [], True
        return user_calls, False


def _rounds() -> int:
    return max(1, int(getattr(settings, "AGENT_SERVER_TOOL_ROUNDS", 6) or 6))


async def complete(ctx: Any, agent_id: str, messages: List[Dict[str, Any]], overrides: Optional[Dict[str, Any]] = None, on_event: Optional[EventCallback] = None, agent: Optional[Dict[str, Any]] = None) -> ChatResult:
    from app.providers.google import llm

    agent = agent or await _load_agent(ctx, agent_id)
    turn = _Turn(ctx, agent, messages, overrides or {}, on_event)
    await _screen_input(ctx, agent, turn.history)
    last: Optional[ChatResult] = None
    for _ in range(_rounds()):
        req = await turn.prepare()
        last = await llm.complete(ctx, req)
        turn.usage = _add_usage(turn.usage, last.usage)
        if not last.tool_calls:
            break
        user_calls, handed_off = await turn.handle_calls(last.content, list(last.tool_calls))
        if user_calls and not handed_off:
            last = replace(last, tool_calls=user_calls, finish_reason="tool_calls")
            break
        # only server-side calls (or a handoff): loop for the model's next response
    else:
        # round limit hit while the model still wanted server tools
        assert last is not None
        last = replace(last, tool_calls=[], finish_reason="length")
    assert last is not None
    if not last.tool_calls:
        await _screen_output(ctx, turn.agent, _text(last.content))
    return replace(last, usage=turn.usage, server_entries=list(turn.entries), model=last.model)


async def stream(ctx: Any, agent_id: str, messages: List[Dict[str, Any]], overrides: Optional[Dict[str, Any]] = None, on_event: Optional[EventCallback] = None, agent: Optional[Dict[str, Any]] = None) -> AsyncIterator[ChatChunk]:
    """Stream text/thinking deltas; server-side executions surface as ``server_entry`` chunks.

    Output guardrails need the whole text, so with guardrails the final text is screened
    after streaming and a block raises ``SafetyBlocked`` at the end of the stream.
    """
    from app.providers.google import llm

    agent = agent or await _load_agent(ctx, agent_id)
    turn = _Turn(ctx, agent, messages, overrides or {}, on_event)
    await _screen_input(ctx, agent, turn.history)
    for round_no in range(_rounds()):
        req = await turn.prepare()
        text: List[str] = []
        calls: Dict[int, Dict[str, str]] = {}
        finish = None
        async for chunk in llm.stream(ctx, req):
            if chunk.content_delta or chunk.thinking_delta:
                text.append(chunk.content_delta)
                yield ChatChunk(content_delta=chunk.content_delta, thinking_delta=chunk.thinking_delta)
            for d in chunk.tool_call_deltas:
                slot = calls.setdefault(d.index, {"id": "", "name": "", "arguments": ""})
                slot["id"] = d.id or slot["id"]
                slot["name"] = d.name or slot["name"]
                slot["arguments"] += d.arguments or ""
            if chunk.usage is not None:
                turn.usage = _add_usage(turn.usage, chunk.usage)
            if chunk.finish_reason:
                finish = chunk.finish_reason
        tool_calls = [ToolCall(id=c["id"] or _new_id("call"), name=c["name"], arguments=c["arguments"] or "{}") for _, c in sorted(calls.items())]
        if not tool_calls:
            await _screen_output(ctx, turn.agent, "".join(text))
            yield ChatChunk(finish_reason=finish or "stop", usage=turn.usage)
            return
        before = len(turn.entries)
        user_calls, handed_off = await turn.handle_calls("".join(text), tool_calls)
        for entry in turn.entries[before:]:
            yield ChatChunk(server_entry=entry)
        if handed_off:
            continue
        if user_calls:
            deltas = [ToolCallDelta(index=i, id=c.id, name=c.name, arguments=c.arguments) for i, c in enumerate(user_calls)]
            yield ChatChunk(tool_call_deltas=deltas, finish_reason="tool_calls", usage=turn.usage)
            return
    yield ChatChunk(finish_reason="length", usage=turn.usage)


def current_agent_id(result_entries: List[Dict[str, Any]], start_agent_id: str) -> str:
    """The agent that ends the turn (after any handoffs)."""
    agent_id = start_agent_id
    for e in result_entries:
        if e.get("type") == "agent.handoff":
            agent_id = e.get("next_agent_id") or agent_id
    return agent_id


__all__ = ["complete", "stream", "build_plan", "safe_name", "BUILTINS", "current_agent_id", "ProviderError"]
