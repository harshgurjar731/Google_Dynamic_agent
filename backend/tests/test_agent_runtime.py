"""Agent registry and the agent runtime loop (``agent_registry``, ``agent_runtime``).

A scripted fake LLM returns prepared ``ChatResult``s; built-in tools, connectors
and safety screens are faked. Failing server tools pass their error text back to
the model."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List

import pytest

from app.config import settings
from app.providers.errors import InvalidRequest, NotFound, SafetyBlocked
from app.providers.google import agent_registry, agent_runtime, builtin_tools, connectors, llm, safety
from app.providers.ports import ChatResult, ModerationVerdict, ToolCall, Usage

CTX = None


def run(coro):
    return asyncio.run(coro)


def result(content="", calls=None, finish=None):
    calls = calls or []
    return ChatResult(id="r", model="gemini-3.8-flash", content=content, tool_calls=calls,
                      finish_reason=finish or ("tool_calls" if calls else "stop"), usage=Usage(10, 5, 15))


def call(name, args=None, cid=None):
    return ToolCall(id=cid or f"id_{name}", name=name, arguments=json.dumps(args or {}))


class ScriptedLLM:
    def __init__(self, *script):
        self.script = list(script)
        self.requests: List[Dict[str, Any]] = []

    async def __call__(self, ctx, req):
        self.requests.append(req)
        if not self.script:
            raise AssertionError("LLM called more often than scripted")
        return self.script.pop(0)


@pytest.fixture(autouse=True)
def clean_agents():
    agent_registry.purge_all(None)
    yield
    agent_registry.purge_all(None)


@pytest.fixture
def fake_llm(monkeypatch):
    def install(*script):
        fake = ScriptedLLM(*script)
        monkeypatch.setattr(llm, "complete", fake)
        return fake
    return install


def make_agent(**kw):
    fields = {"name": kw.pop("name", "Helper"), "model": "gemini-3.8-flash", "instructions": "Help.", **kw}
    return agent_registry.create(CTX, fields)


# --------------------------------------------------------------------------- registry
def test_registry_crud_versions_soft_delete_and_paging():
    a = make_agent(description="v0")
    assert a["version"] == 0 and a["object"] == "agent"
    b = agent_registry.update(CTX, a["id"], {"description": "v1"})
    assert b["version"] == 1 and b["description"] == "v1"
    old = agent_registry.update_version(CTX, a["id"], 0)
    assert old["description"] == "v0"
    for i in range(3):
        make_agent(name=f"Other {i}")
    page0 = agent_registry.list(CTX, 0, 2)
    page1 = agent_registry.list(CTX, 1, 2)
    assert len(page0) == 2 and len(page1) == 2
    agent_registry.delete(CTX, a["id"])
    with pytest.raises(NotFound):
        agent_registry.get(CTX, a["id"])


def test_registry_rejects_unknown_tools_and_handoffs():
    with pytest.raises(InvalidRequest):
        make_agent(tools=[{"type": "teleport"}])
    with pytest.raises(InvalidRequest):
        make_agent(handoffs=["ag_missing"])


def test_name_slugging_for_declarations():
    assert agent_registry.slug("Billing Expert!") == "billing_expert"
    assert agent_runtime.safe_name("a b/c") == "a_b_c"
    taken = set()
    assert agent_runtime.safe_name("x" * 80, taken) == "x" * 64
    assert agent_runtime.safe_name("x" * 80, taken).endswith("_2")


# --------------------------------------------------------------------------- loop
def test_plain_answer(fake_llm):
    a = make_agent()
    fake = fake_llm(result("Hello"))
    out = run(agent_runtime.complete(CTX, a["id"], [{"role": "user", "content": "hi"}]))
    assert out.content == "Hello" and out.finish_reason == "stop" and out.server_entries == []
    assert fake.requests[0]["messages"][0] == {"role": "system", "content": "Help."}


def test_builtin_dispatch_and_entries(fake_llm, monkeypatch):
    a = make_agent(tools=[{"type": "web_search"}])
    seen = []

    async def fake_run(ctx, name, args, agent=None):
        seen.append((name, args))
        return {"results": [{"title": "T"}]}

    monkeypatch.setattr(builtin_tools, "run", fake_run)
    fake = fake_llm(result(calls=[call("web_search", {"query": "news"})]), result("Done"))
    out = run(agent_runtime.complete(CTX, a["id"], [{"role": "user", "content": "news?"}]))
    assert seen == [("web_search", {"query": "news"})]
    assert out.content == "Done"
    assert out.server_entries[0]["type"] == "tool.execution" and out.server_entries[0]["name"] == "web_search"
    names = [t["function"]["name"] for t in fake.requests[0]["tools"]]
    assert names == ["web_search"]
    assert out.usage.total_tokens == 30
    # the second request carries the tool result back to the model
    assert fake.requests[1]["messages"][-1]["role"] == "tool"


def test_failing_server_tool_returns_error_text(fake_llm, monkeypatch):
    a = make_agent(tools=[{"type": "code_interpreter"}])

    async def boom(ctx, name, args, agent=None):
        raise RuntimeError("sandbox exploded")

    monkeypatch.setattr(builtin_tools, "run", boom)
    fake = fake_llm(result(calls=[call("code_interpreter", {"task": "x"})]), result("Sorry"))
    out = run(agent_runtime.complete(CTX, a["id"], [{"role": "user", "content": "go"}]))
    assert out.server_entries[0]["error"] == "sandbox exploded"
    assert "sandbox exploded" in fake.requests[1]["messages"][-1]["content"]


def test_user_function_calls_are_returned(fake_llm):
    fn = {"type": "function", "function": {"name": "get_order", "description": "Order", "parameters": {"type": "object", "properties": {"id": {"type": "string"}}}}}
    a = make_agent(tools=[fn])
    fake_llm(result(calls=[call("get_order", {"id": "7"})]))
    out = run(agent_runtime.complete(CTX, a["id"], [{"role": "user", "content": "order 7"}]))
    assert out.finish_reason == "tool_calls"
    assert [c.name for c in out.tool_calls] == ["get_order"]


def test_mixed_server_and_user_calls(fake_llm, monkeypatch):
    fn = {"type": "function", "function": {"name": "approve", "parameters": {"type": "object", "properties": {}}}}
    a = make_agent(tools=[fn, {"type": "web_search"}])

    async def fake_run(ctx, name, args, agent=None):
        return {"ok": True}

    monkeypatch.setattr(builtin_tools, "run", fake_run)
    fake_llm(result(calls=[call("web_search", {"query": "q"}), call("approve")]))
    out = run(agent_runtime.complete(CTX, a["id"], [{"role": "user", "content": "x"}]))
    assert [c.name for c in out.tool_calls] == ["approve"]
    assert [e["name"] for e in out.server_entries] == ["web_search"]


def test_connector_tool_execution_and_confirmation(fake_llm, monkeypatch):
    a = make_agent(tools=[{"type": "connector", "connector_id": "conn_1"}])
    monkeypatch.setattr(connectors, "get_connector", lambda ctx, ref: {"id": "conn_1", "name": "crm"})
    monkeypatch.setattr(connectors, "is_active", lambda ctx, cid: True)

    async def list_tools(ctx, cid, cred=None):
        return [{"name": "find", "description": "Find", "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}}},
                {"name": "delete", "description": "Delete", "inputSchema": {"type": "object", "properties": {}}, "requires_confirmation": True}]

    calls = []

    async def call_tool(ctx, cid, tool, args, cred=None):
        calls.append((cid, tool, args))
        return {"content": [{"type": "text", "text": "found"}], "isError": False}

    monkeypatch.setattr(connectors, "list_tools", list_tools)
    monkeypatch.setattr(connectors, "call_tool", call_tool)
    fake = fake_llm(result(calls=[call("crm__find", {"q": "acme"})]), result(calls=[call("crm__delete")]))
    out = run(agent_runtime.complete(CTX, a["id"], [{"role": "user", "content": "x"}]))
    assert calls == [("conn_1", "find", {"q": "acme"})]
    assert [t["function"]["name"] for t in fake.requests[0]["tools"]] == ["crm__find", "crm__delete"]
    assert out.finish_reason == "tool_calls" and out.tool_calls[0].name == "crm__delete"


def test_handoff_switches_agent(fake_llm):
    target = make_agent(name="Billing Expert", instructions="You do billing.")
    a = make_agent(name="Front desk", handoffs=[target["id"]])
    fake = fake_llm(result(calls=[call("transfer_to_billing_expert", {"reason": "billing"})]), result("Billing here"))
    out = run(agent_runtime.complete(CTX, a["id"], [{"role": "user", "content": "invoice"}]))
    assert out.content == "Billing here"
    assert out.server_entries[0] == {**out.server_entries[0], "type": "agent.handoff", "previous_agent_id": a["id"], "next_agent_id": target["id"]}
    assert fake.requests[1]["messages"][0]["content"] == "You do billing."
    assert agent_runtime.current_agent_id(out.server_entries, a["id"]) == target["id"]


def test_round_limit_returns_length(fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "AGENT_SERVER_TOOL_ROUNDS", 2)
    a = make_agent(tools=[{"type": "web_search"}])

    async def fake_run(ctx, name, args, agent=None):
        return {}

    monkeypatch.setattr(builtin_tools, "run", fake_run)
    fake_llm(result(calls=[call("web_search", {"query": "1"}, "a")]), result(calls=[call("web_search", {"query": "2"}, "b")]))
    out = run(agent_runtime.complete(CTX, a["id"], [{"role": "user", "content": "loop"}]))
    assert out.finish_reason == "length" and out.tool_calls == []
    assert len(out.server_entries) == 2


def test_guardrail_input_and_output_block(fake_llm, monkeypatch):
    g = [{"moderation_llm_v2": {"custom_category_thresholds": {"pii": 0.5}, "action": "block"}}]
    a = make_agent(guardrails=g)

    async def blocked(ctx, guardrails, text):
        return ModerationVerdict(blocked="secret" in text, scores={}, categories_hit=["pii"] if "secret" in text else [])

    monkeypatch.setattr(safety, "screen_input", blocked)
    monkeypatch.setattr(safety, "screen_output", blocked)
    fake = fake_llm()
    with pytest.raises(SafetyBlocked) as exc:
        run(agent_runtime.complete(CTX, a["id"], [{"role": "user", "content": "my secret"}]))
    assert "guardrails" in exc.value.message and fake.requests == []
    fake_llm(result("here is the secret"))
    with pytest.raises(SafetyBlocked):
        run(agent_runtime.complete(CTX, a["id"], [{"role": "user", "content": "hello"}]))


def test_completion_arg_precedence(fake_llm):
    a = make_agent(completion_args={"temperature": 0.1, "max_tokens": 100})
    fake = fake_llm(result("x"))
    run(agent_runtime.complete(CTX, a["id"], [{"role": "user", "content": "x"}], {"temperature": 0.9}))
    req = fake.requests[0]
    assert req["temperature"] == 0.9 and req["max_tokens"] == 100 and req["model"] == "gemini-3.8-flash"
