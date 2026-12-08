"""Builder auto-wiring: fitting arguments kept, exact names next, then the model; every reference checked."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.core import decision
from app.services.workflow_engine import argument_wiring as aw

OBJ = "object"
CATALOG = {
    "fetch_applicant": {"version": 1, "input": {"type": OBJ, "properties": {}},
                        "output": {"type": OBJ, "properties": {
                            "amount": {"type": "number"},
                            "applicant": {"type": OBJ, "properties": {"income": {"type": "number"}}}}}},
    "score_loan": {"version": 1, "output": {"type": OBJ, "properties": {"score": {"type": "number"}}},
                   "input": {"type": OBJ, "required": ["amount", "income"], "properties": {
                       "amount": {"type": "number"}, "income": {"type": "number"}, "region": {"type": "string"}}}},
    "notify": {"version": 1, "input": {"type": OBJ, "properties": {"text": {"type": "string"}}},
               "output": {"type": OBJ, "properties": {"sent_to": {"type": "string"}}}},
}


def _definition(score_args=None):
    return {
        "name": "loan", "input_schema": [], "entry_step": "fetch",
        "steps": [
            {"id": "fetch", "type": "tool", "config": {"tool_name": "fetch_applicant", "arguments": {}},
             "next_steps": ["score"]},
            {"id": "score", "type": "tool", "config": {"tool_name": "score_loan", "arguments": score_args or {}},
             "next_steps": ["send"]},
            {"id": "send", "type": "tool", "config": {"tool_name": "notify", "arguments": {}}, "next_steps": []},
            {"id": "ask", "type": "agent", "config": {"query_template": "hi"}, "next_steps": []},
        ],
    }


@pytest.fixture
def model(monkeypatch):
    calls = []
    reply = {}

    async def decide(client, route, system, user, phase=None, **kw):
        calls.append(json.loads(user))
        return json.dumps(reply)

    monkeypatch.setattr(decision, "decide", decide)
    return calls, reply


def _wire(definition, step="score", **kw):
    return asyncio.run(aw.wire_arguments(definition, step, catalog=CATALOG, client=object(), **kw))


def test_exact_names_first_then_the_model_and_bad_paths_are_dropped(model):
    calls, reply = model
    reply.update({"arguments": {"income": "{{step_fetch_output.applicant.income}}",
                                "region": "{{step_fetch_output.applicant.postcode}}"},
                  "notes": {"region": "nothing holds a region"}})
    out = _wire(_definition())
    assert out["arguments"] == {"amount": "{{step_fetch_output.amount}}",
                                "income": "{{step_fetch_output.applicant.income}}"}
    assert out["sources"] == {"amount": "exact", "income": "model"}
    assert "does not exist" in out["notes"]["region"]
    assert out["missing"] == [] and out["issues"] == []
    # The model was asked only about what exact matching left.
    assert set(calls[0]["parameters_to_wire"]) == {"income", "region"}
    assert calls[0]["already_wired"] == {"amount": "{{step_fetch_output.amount}}"}


def test_fitting_arguments_are_kept_and_the_model_is_not_needed(model):
    calls, _ = model
    args = {"amount": "{{step_fetch_output.amount}}", "income": "{{step_fetch_output.applicant.income}}",
            "region": "UK"}
    out = _wire(_definition(args))
    assert out["arguments"] == args
    assert out["sources"] == {"amount": "kept", "income": "kept", "region": "kept"}
    assert calls == []


def test_a_reference_to_a_later_step_is_refused(model):
    _, reply = model
    reply.update({"arguments": {"income": "{{step_send_output.sent_to}}"}})
    out = _wire(_definition(), use_model=True)
    assert "income" not in out["arguments"]
    assert out["missing"] == ["income"]
    assert "does not exist" in out["notes"]["income"]


def test_only_activity_steps_are_wired(model):
    with pytest.raises(aw.WiringError, match="not an activity step"):
        _wire(_definition(), step="ask")
    with pytest.raises(aw.WiringError, match="not in this workflow"):
        _wire(_definition(), step="nope")
