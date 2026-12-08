"""Typed agent outputs: an answer is held to its schema and converted when it does not match."""
from __future__ import annotations

import json
from types import SimpleNamespace

from app.services.workflow_engine import structured_output as so

SCHEMA = {
    "type": "object",
    "properties": {"decision": {"type": "string"}, "amount": {"type": "number"}},
    "required": ["decision", "amount"],
}


class _Client:
    """A fake chat client: replies in order; an Exception reply is raised."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []
        self.chat = SimpleNamespace(complete=self._complete)

    def _complete(self, **kw):
        self.calls.append(kw)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply))])


def test_matching_answer_is_kept_without_a_call():
    client = _Client()
    value, notes = so.conform(client, "s1", "ok", {"decision": "approve", "amount": 10}, SCHEMA)
    assert value == {"decision": "approve", "amount": 10} and notes == []
    assert client.calls == []


def test_mismatched_answer_is_converted_with_the_schema():
    client = _Client(json.dumps({"decision": "refer", "amount": 250000}))
    value, notes = so.conform(client, "s1", "Refer it; the amount is 250000.", {"verdict": "refer"}, SCHEMA)
    assert value == {"decision": "refer", "amount": 250000}
    assert notes == ["converted to the output schema"]
    fmt = client.calls[0]["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"] is True
    assert client.calls[0]["temperature"] == 0


def test_refused_strict_schema_falls_back_to_json_mode():
    client = _Client(RuntimeError("schema not supported in strict mode"), '{"decision": "approve"}')
    value, notes = so.conform(client, "s1", "approve", None, SCHEMA)
    assert [c["response_format"]["type"] for c in client.calls] == ["json_schema", "json_object"]
    assert value == {"decision": "approve"}
    assert notes[0].startswith("converted to the output schema; still: ")
    assert "amount" in notes[0]


def test_no_client_returns_the_problems():
    value, notes = so.conform(None, "s1", "text answer", None, SCHEMA)
    assert value == "text answer" and notes == ["answer: no JSON object found"]


def test_problems_and_schema_instruction():
    assert so.problems({"decision": "x", "amount": 1}, SCHEMA) == []
    found = so.problems({"decision": 3}, SCHEMA)
    assert any("amount" in p for p in found) and any(p.startswith("decision:") for p in found)
    assert so.problems({"a": 1}, None) == []
    text = so.schema_instruction(SCHEMA)
    assert text.startswith("OUTPUT FORMAT (required)") and '"decision"' in text
    assert so.top_fields(SCHEMA) == ["decision", "amount"]
