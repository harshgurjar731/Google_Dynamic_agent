"""The playground chat on every model, including reasoning models that stream thinking and text chunks."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.services import chat_service as cs

THINKING_REPLY = [{"type": "thinking", "thinking": [{"type": "text", "text": "Let me add "}, "the numbers."]},
                  {"type": "text", "text": "The answer "}, {"type": "text", "text": "is 4."}]


def run(coro):
    return asyncio.run(coro)


async def _collect(agen):
    return [chunk async for chunk in agen]


def _events(chunks):
    out = []
    for c in chunks:
        assert c.endswith("\n\n")
        lines = c[:-2].split("\n")
        event = lines[0][len("event: "):]
        data = "\n".join(line[len("data: "):] for line in lines[1:])
        try:
            data = json.loads(data)
        except ValueError:
            pass
        out.append((event, data))
    return out


# --------------------------------------------------------------------------- content
def test_content_is_split_into_the_answer_and_the_thinking():
    assert cs.split_content(THINKING_REPLY) == ("The answer is 4.", "Let me add the numbers.")
    assert cs.split_content("plain") == ("plain", "")
    assert cs.split_content(None) == ("", "")
    assert cs.split_content(["a", {"type": "text", "text": "b"}, {"type": "image_url"}]) == ("ab", "")
    assert cs.split_content([{"type": "thinking", "thinking": "just thinking"}]) == ("", "just thinking")

    class Unset:
        pass

    assert cs.split_content(Unset()) == ("", "")


def test_the_history_never_carries_an_empty_assistant_message():
    history = [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "2+2?"},
        {"role": "assistant", "content": THINKING_REPLY},  # a reasoning reply: the thinking is dropped
        {"role": "user", "content": "and 3+3?"},
        {"role": "assistant", "content": [{"type": "thinking", "thinking": "hmm"}]},  # nothing but thinking
        {"role": "assistant", "content": "", "tool_calls": [{"id": "t1"}]},  # kept: it carries tool calls
        {"role": "tool", "content": "6", "tool_call_id": "t1", "name": "calc"},
        {"role": "user", "content": "   "},
        {"role": "user", "content": [{"type": "attachment", "id": "a1"}]},
    ]
    cleaned = cs.clean_history(history)
    assert [m["role"] for m in cleaned] == ["system", "user", "assistant", "user", "assistant", "tool", "user"]
    assert cleaned[2] == {"role": "assistant", "content": "The answer is 4."}
    assert cleaned[4] == {"role": "assistant", "content": "", "tool_calls": [{"id": "t1"}]}
    assert cleaned[5]["tool_call_id"] == "t1" and cleaned[5]["name"] == "calc"
    assert all(m["content"] or m.get("tool_calls") for m in cleaned if m["role"] == "assistant")


def test_greedy_sampling_drops_top_p():
    greedy = cs._base_kwargs({"model": "gemini-3.8-flash", "messages": [], "temperature": 0, "top_p": 0.9})
    assert greedy["temperature"] == 0 and "top_p" not in greedy
    warm = cs._base_kwargs({"model": "gemini-3.8-flash", "messages": [], "temperature": 0.7, "top_p": 0.9})
    assert warm["top_p"] == 0.9
    full = cs._base_kwargs({"model": "gemini-3.8-flash", "messages": [], "temperature": 0, "top_p": 1})
    assert full["top_p"] == 1
    agent = cs._base_kwargs({"agent_id": "a1", "messages": [], "temperature": 0.2, "model": "x"})
    assert "model" not in agent and "temperature" not in agent and agent["agent_id"] == "a1"


# --------------------------------------------------------------------------- streaming
class _Chat:
    def __init__(self, events=None, reply=None):
        self.events = events or []
        self.reply = reply
        self.sent = []

    def stream(self, **kw):
        self.sent.append(kw)
        return iter(self.events)

    def complete(self, **kw):
        self.sent.append(kw)
        return self.reply


def _delta(content=None, finish=None, thinking=None):
    delta = {"content": content}
    if thinking is not None:
        delta["thinking"] = thinking
    return {"data": {"choices": [{"delta": delta, "finish_reason": finish}]}}


def _stream(chat, messages):
    client = SimpleNamespace(chat=chat)
    return _events(run(_collect(cs.stream_chat_completion(client, {"model": "gemini-3.8-pro",
                                                                   "messages": messages}))))


def test_a_reasoning_model_streams_its_thinking_and_its_answer():
    chat = _Chat(events=[
        _delta([{"type": "thinking", "thinking": [{"type": "text", "text": "Adding."}]}]),
        _delta(thinking="Still adding."),
        _delta([{"type": "text", "text": "It is "}]),
        _delta("4.", finish="stop"),
    ])
    events = _stream(chat, [{"role": "user", "content": "2+2?"},
                            {"role": "assistant", "content": [{"type": "thinking", "thinking": "x"}]},
                            {"role": "user", "content": "again?"}])
    assert events == [("thinking_chunk", "Adding."), ("thinking_chunk", "Still adding."),
                      ("text_chunk", "It is "), ("text_chunk", "4."), ("done", {})]
    # The empty assistant turn was never sent back to the model.
    assert [m["role"] for m in chat.sent[0]["messages"]] == ["user", "user"]


def test_a_stream_with_no_answer_is_an_error_not_an_empty_reply():
    events = _stream(_Chat(events=[_delta([{"type": "thinking", "thinking": "thinking hard"}], finish="length")]),
                     [{"role": "user", "content": "hard question"}])
    assert events[-1][0] == "error"
    assert "whole token budget thinking" in events[-1][1]["message"]
    assert ("done", {}) not in events

    events = _stream(_Chat(events=[_delta(None, finish="stop")]), [{"role": "user", "content": "q"}])
    assert events == [("error", {"message": "The model returned no answer. Try again, or pick another model."})]


def test_there_must_be_a_user_message():
    events = _stream(_Chat(), [{"role": "user", "content": "  "}])
    assert events == [("error", {"message": "There is no message to answer."})]


def test_a_failing_stream_reports_the_providers_message():
    class Failing(_Chat):
        def stream(self, **kw):
            raise RuntimeError('400 {"message": "Assistant message must have either content or tool_calls"}')

    events = _stream(Failing(), [{"role": "user", "content": "q"}])
    assert events == [("error", {"message": "Assistant message must have either content or tool_calls"})]


# --------------------------------------------------------------------------- non-streaming
def test_a_completion_keeps_the_thinking_apart():
    reply = {"id": "r1", "model": "gemini-3.8-pro", "usage": {"total_tokens": 9},
             "choices": [{"message": {"role": "assistant", "content": THINKING_REPLY}, "finish_reason": "stop"}]}
    out = run(cs.chat_completion(SimpleNamespace(chat=_Chat(reply=reply)),
                                 {"model": "gemini-3.8-pro", "messages": [{"role": "user", "content": "2+2?"}]}))
    message = out["choices"][0]["message"]
    assert message == {"role": "assistant", "content": "The answer is 4.", "thinking": "Let me add the numbers."}
    assert out["usage"] == {"total_tokens": 9} and out["id"] == "r1"
