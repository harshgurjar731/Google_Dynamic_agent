"""decide() with model routes: reasoning responses, rejected effort values and the fallback model."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app import llm_routes
from app.core import decision, model_speed


class FakeClient:
    """A scripted Google Cloud chat client: per model, a list of replies (str, list) or exceptions."""

    def __init__(self, script):
        self.script = {m: list(v) for m, v in script.items()}
        self.calls = []
        self.chat = SimpleNamespace(complete=self._complete)

    def _complete(self, **kw):
        self.calls.append(kw)
        queue = self.script.get(kw["model"]) or self.script.get("*")
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if callable(reply):
            reply = reply(kw)
        if isinstance(reply, BaseException):
            raise reply
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply))])


@pytest.fixture(autouse=True)
def _fresh_speed():
    model_speed.reset()
    yield
    model_speed.reset()


def _decide(client, model, **kw):
    return asyncio.run(decision.decide(client, model, "system", "user", phase="test", **kw))


def test_reasoning_chunks_are_stripped():
    route = llm_routes.route_for("spec_author")
    client = FakeClient({route.model: [[{"type": "thinking", "text": "let me think"},
                                         {"type": "text", "text": '{"ok": '}, {"type": "text", "text": "true}"}]]})
    assert _decide(client, route) == '{"ok": true}'
    assert client.calls[0]["reasoning_effort"] == "high"
    assert client.calls[0]["response_format"] == {"type": "json_object"}


def test_a_rejected_reasoning_effort_is_retried_without_it():
    route = llm_routes.route_for("spec_author")

    def reply(kw):
        if "reasoning_effort" in kw:
            return ValueError("reasoning_effort is not supported for this model")
        return '{"ok": 1}'

    client = FakeClient({route.model: [reply]})
    assert _decide(client, route) == '{"ok": 1}'
    assert len(client.calls) == 2
    assert "reasoning_effort" not in client.calls[1]


def test_a_hard_error_falls_back_to_the_fallback_model():
    route = llm_routes.route_for("spec_author")
    assert route.fallback_model and route.fallback_model != route.model
    client = FakeClient({route.model: [RuntimeError("500 internal error")], route.fallback_model: ['{"from": "fb"}']})
    assert _decide(client, route) == '{"from": "fb"}'
    assert [c["model"] for c in client.calls] == [route.model, route.fallback_model]


def test_a_plain_model_is_still_supported():
    client = FakeClient({"*": ['{"plain": true}']})
    assert _decide(client, "gemini-plain-model", temperature=0.3) == '{"plain": true}'
    assert client.calls[0]["model"] == "gemini-plain-model"


def test_routes_use_only_supported_effort_values():
    routes = llm_routes.all_routes()
    assert routes, "no routes"
    for role, route in routes.items():
        assert route.reasoning_effort in (None, "low", "medium", "high"), role
        assert route.fallback_model != route.model, role


def test_extract_text_handles_each_content_shape():
    assert llm_routes.extract_text(None) == ""
    assert llm_routes.extract_text("plain") == "plain"
    assert llm_routes.extract_text([{"type": "thinking", "text": "x"}, {"type": "text", "text": "a"}, "b"]) == "a"
    objs = [SimpleNamespace(type="thinking", text="x"), SimpleNamespace(type="text", text="y")]
    assert llm_routes.extract_text(objs) == "y"
    assert llm_routes.extract_text(42) == "42"
