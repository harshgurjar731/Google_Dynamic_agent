"""An activity step checks its arguments against the activity's input schema before calling it."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.services import tool_registry
from app.services.workflow_engine import step_runners
from app.services.workflow_engine.models import StepType, WorkflowStep

SCHEMA = {
    "type": "object",
    "required": ["referral_case"],
    "properties": {"referral_case": {
        "type": "object",
        "required": ["case_id", "amount", "reasons"],
        "properties": {"case_id": {"type": "string"}, "amount": {"type": "number"},
                       "reasons": {"type": "array", "items": {"type": "string"}}},
    }},
}


@pytest.fixture
def activity(monkeypatch):
    calls = []

    async def execute_tool(name, arguments=None, version=None):
        calls.append((name, arguments, version))
        return json.dumps({"decision": "refer", "case_id": (arguments or {}).get("referral_case", {}).get("case_id")})

    monkeypatch.setitem(tool_registry.ALL_TOOLS, "underwriter_review",
                        {"type": "function", "function": {"name": "underwriter_review", "parameters": SCHEMA}})
    monkeypatch.setattr(tool_registry, "execute_tool", execute_tool)
    return calls


def _step(arguments):
    return WorkflowStep(id="review", type=StepType.TOOL,
                        config={"tool_name": "underwriter_review", "arguments": arguments, "tool_version": 3})


def test_mismatched_arguments_fail_before_the_call(activity):
    result = asyncio.run(step_runners.run_tool_step(_step({"referral_case": {"case_id": "C-17"}}), {}))
    assert result.status == "failed"
    assert activity == []
    assert "do not match the activity's input schema" in result.error
    # Every mismatch is listed, not only the first.
    assert "amount" in result.error and "reasons" in result.error


def test_matching_arguments_are_sent(activity):
    args = {"referral_case": {"case_id": "C-17", "amount": 300000, "reasons": ["above limit"]}}
    result = asyncio.run(step_runners.run_tool_step(_step(args), {}))
    assert result.status == "completed", result.error
    assert activity == [("underwriter_review", args, 3)]
    assert result.output["decision"] == "refer"


def test_templated_arguments_are_resolved_then_checked(activity):
    args = {"referral_case": "{{step_assess_output.case}}"}
    variables = {"step_assess_output": {"case": {"case_id": "C-9", "amount": 10, "reasons": []}}}
    result = asyncio.run(step_runners.run_tool_step(_step(args), variables))
    assert result.status == "completed", result.error
    assert activity[0][1] == {"referral_case": {"case_id": "C-9", "amount": 10, "reasons": []}}
