"""The conversation store reproduces the conversation entries and stream events
``layers/execution_layer.py`` consumes (``providers/google/conversations.py``).

A fake agent runtime plays scripted turns; event names are kept in one constant so
drift is caught."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List

import pytest

from app.providers.errors import InvalidRequest, NotFound, ProviderError
from app.providers.google import agent_registry, agent_runtime, conversations
from app.providers.ports import ChatChunk, ChatResult, ToolCall, ToolCallDelta, Usage

CTX = None
EVENTS = {
    "started": "conversation.response.started",
    "delta": "message.output.delta",
    "tool_started": "tool.execution.started",
    "tool_done": "tool.execution.done",
    "call_delta": "function.call.delta",
    "handoff_started": "agent.handoff.started",
    "handoff_done": "agent.handoff.done",
    "done": "conversation.response.done",
    "error": "conversation.response.error",
}


def run(coro):
    return asyncio.run(coro)


class FakeRuntime:
    def __init__(self, *turns):
        self.turns = list(turns)
        self.seen: List[List[Dict[str, Any]]] = []

    async def complete(self, ctx, agent_id, messages, overrides=None, on_event=None, agent=None):
        self.seen.append(messages)
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return turn

    async def stream(self, ctx, agent_id, messages, overrides=None, on_event=None, agent=None):
        self.seen.append(messages)
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        for e in turn.server_entries:
            if on_event:
                await on_event(EVENTS["tool_started"], {"name": e.get("name"), "id": e.get("id")})
                await on_event(EVENTS["tool_done"], {"name": e.get("name"), "id": e.get("id")})
            yield ChatChunk(server_entry=e)
        for word in (turn.content or "").split(" "):
            if word:
                yield ChatChunk(content_delta=word + " ")
        if turn.tool_calls:
            yield ChatChunk(tool_call_deltas=[ToolCallDelta(i, c.id, c.name, c.arguments) for i, c in enumerate(turn.tool_calls)], finish_reason="tool_calls")
        yield ChatChunk(finish_reason="stop", usage=turn.usage)


def answer(text="", calls=None, entries=None):
    return ChatResult(id="r", model="gemini-3.8-flash", content=text, tool_calls=calls or [], usage=Usage(3, 2, 5), server_entries=entries or [])


@pytest.fixture
def agent():
    agent_registry.purge_all(None)
    a = agent_registry.create(CTX, {"name": "Chat", "model": "gemini-3.8-flash", "instructions": "Be kind."})
    yield a
    agent_registry.purge_all(None)


@pytest.fixture
def runtime(monkeypatch):
    def install(*turns):
        fake = FakeRuntime(*turns)
        monkeypatch.setattr(agent_runtime, "complete", fake.complete)
        monkeypatch.setattr(agent_runtime, "stream", fake.stream)
        return fake
    return install


def test_start_append_and_history_order(agent, runtime):
    fake = runtime(answer("Hi there"), answer("Sure"))
    r1 = run(conversations.start(CTX, agent_id=agent["id"], inputs="Hello"))
    assert r1["object"] == "conversation.response"
    assert r1["outputs"][0]["type"] == "message.output" and r1["outputs"][0]["content"] == "Hi there"
    assert r1["usage"] == {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5, "connector_tokens": 0}
    cid = r1["conversation_id"]
    run(conversations.append(CTX, cid, [{"role": "user", "content": "More?"}]))
    hist = conversations.get_history(CTX, cid)["entries"]
    assert [e["type"] for e in hist] == ["message.input", "message.output", "message.input", "message.output"]
    assert all(e["object"] == "entry" and e["id"] and e["created_at"] for e in hist)
    # the second turn saw the whole history
    assert [m["role"] for m in fake.seen[1]] == ["user", "assistant", "user"]
    msgs = conversations.get_messages(CTX, cid)["messages"]
    assert len(msgs) == 4


def test_function_call_returned_and_result_appended(agent, runtime):
    runtime(answer(calls=[ToolCall("call_1", "lookup", '{"q": "x"}')]), answer("Found it"))
    r1 = run(conversations.start(CTX, agent_id=agent["id"], inputs="find x"))
    out = r1["outputs"][-1]
    assert out["type"] == "function.call" and out["tool_call_id"] == "call_1" and json.loads(out["arguments"]) == {"q": "x"}
    r2 = run(conversations.append(CTX, r1["conversation_id"], [{"type": "function.result", "tool_call_id": "call_1", "result": "{\"hit\": 1}"}]))
    assert r2["outputs"][0]["content"] == "Found it"


def test_unknown_tool_call_id_is_rejected(agent, runtime):
    runtime(answer("ok"))
    r1 = run(conversations.start(CTX, agent_id=agent["id"], inputs="x"))
    with pytest.raises(InvalidRequest) as exc:
        run(conversations.append(CTX, r1["conversation_id"], [{"type": "function.result", "tool_call_id": "nope", "result": "1"}]))
    assert exc.value.message == "No pending function call with this id"


def test_server_entries_are_stored(agent, runtime):
    entry = {"type": "tool.execution", "id": "tool_1", "tool_call_id": "c9", "name": "web_search", "arguments": '{"query": "q"}', "output": {"results": []}}
    runtime(answer("Result", entries=[entry]))
    r = run(conversations.start(CTX, agent_id=agent["id"], inputs="search"))
    assert [o["type"] for o in r["outputs"]] == ["tool.execution", "message.output"]
    assert r["outputs"][0]["name"] == "web_search"


def test_restart_replaces_from_entry(agent, runtime):
    runtime(answer("A1"), answer("A2"), answer("B2"))
    r1 = run(conversations.start(CTX, agent_id=agent["id"], inputs="Q1"))
    cid = r1["conversation_id"]
    run(conversations.append(CTX, cid, "Q2"))
    hist = conversations.get_history(CTX, cid)["entries"]
    q2 = hist[2]["id"]
    run(conversations.restart(CTX, cid, q2, "Q2-bis"))
    hist = conversations.get_history(CTX, cid)["entries"]
    assert [e.get("content") for e in hist] == ["Q1", "A1", "Q2-bis", "B2"]


def test_failed_turn_stores_no_output(agent, runtime):
    runtime(answer("first"), ProviderError(502, "x", "model down"))
    r1 = run(conversations.start(CTX, agent_id=agent["id"], inputs="a"))
    with pytest.raises(ProviderError):
        run(conversations.append(CTX, r1["conversation_id"], "b"))
    types = [e["type"] for e in conversations.get_history(CTX, r1["conversation_id"])["entries"]]
    assert types == ["message.input", "message.output", "message.input"]


async def _collect(agen):
    return [ev async for ev in agen]


def test_stream_event_sequence(agent, runtime):
    entry = {"type": "tool.execution", "id": "tool_1", "name": "web_search", "arguments": "{}", "output": {}}
    runtime(answer("hello world", entries=[entry]))
    events = run(_collect(conversations.start_stream(CTX, agent_id=agent["id"], inputs="hi")))
    names = [e["event"] for e in events]
    assert names[0] == EVENTS["started"]
    assert names.index(EVENTS["tool_started"]) < names.index(EVENTS["tool_done"]) < names.index(EVENTS["delta"])
    assert names[-1] == EVENTS["done"]
    assert set(names) <= set(EVENTS.values())
    text = "".join(e["data"]["content"] for e in events if e["event"] == EVENTS["delta"])
    assert text.strip() == "hello world"
    cid = events[0]["data"]["conversation_id"]
    types = [e["type"] for e in conversations.get_history(CTX, cid)["entries"]]
    assert types == ["message.input", "tool.execution", "message.output"]


def test_stream_error_event(agent, runtime):
    runtime(ProviderError(503, "unavailable", "Vertex is down"))
    events = run(_collect(conversations.start_stream(CTX, agent_id=agent["id"], inputs="hi")))
    assert events[-1] == {"event": EVENTS["error"], "data": {"message": "Vertex is down", "code": 503}}


def test_concurrent_appends_keep_seq_order(agent, runtime):
    runtime(*[answer(f"a{i}") for i in range(7)])
    r = run(conversations.start(CTX, agent_id=agent["id"], inputs="start"))
    cid = r["conversation_id"]

    async def many():
        await asyncio.gather(*(conversations.append(CTX, cid, f"q{i}") for i in range(6)))

    run(many())
    from app.database import SessionLocal
    from app.providers.models import ProviderConversationEntry

    db = SessionLocal()
    try:
        seqs = [r.seq for r in db.query(ProviderConversationEntry).filter_by(conversation_id=cid).order_by(ProviderConversationEntry.seq)]
    finally:
        db.close()
    assert seqs == list(range(1, 15))
    types = [e["type"] for e in conversations.get_history(CTX, cid)["entries"]]
    assert types == ["message.input", "message.output"] * 7


def test_delete_list_and_unknown(agent, runtime):
    runtime(*[answer("x") for _ in range(3)])
    ids = [run(conversations.start(CTX, agent_id=agent["id"], inputs=f"c{i}"))["conversation_id"] for i in range(3)]
    assert len(conversations.list(CTX, 0, 2)) == 2
    assert len(conversations.list(CTX, 1, 2)) >= 1
    conversations.delete(CTX, ids[0])
    with pytest.raises(NotFound):
        conversations.get(CTX, ids[0])
    with pytest.raises(NotFound):
        run(conversations.append(CTX, "conv_missing", "x"))
