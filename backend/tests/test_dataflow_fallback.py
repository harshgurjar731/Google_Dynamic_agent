"""The data-flow decision is retried once, and a failed wiring is never silent (DataFlowLayer)."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.core import decision
from app.core.context import PipelineContext
from app.core.specs import WorkflowSpec
from app.layers.workflow import issue_owners
from app.layers.workflow.dataflow_layer import DataFlowLayer

OBJ = "object"
RETRY_MESSAGE = "Wiring the data failed once — trying again…"


def run(coro):
    return asyncio.run(coro)


async def _next(ctx):
    return ctx


def _ctx() -> PipelineContext:
    ctx = PipelineContext(query="Score loan applications", client=object())
    ctx.workflow_spec = WorkflowSpec(
        goal="Score loan applications",
        workflow_name="loan_scoring",
        inventory={"activities": [
            {"name": "fetch_applicant", "description": "Loads the applicant.",
             "parameters": {"type": OBJ, "required": ["workflow_input"],
                            "properties": {"workflow_input": {"type": "string"}}},
             "output_schema": {"type": OBJ, "properties": {"amount": {"type": "number"}}}},
            {"name": "score_loan", "description": "Scores the loan.",
             "parameters": {"type": OBJ, "required": ["amount", "income"],
                            "properties": {"amount": {"type": "number"}, "income": {"type": "number"},
                                           "region": {"type": "string"}}},
             "output_schema": {"type": OBJ, "properties": {"score": {"type": "number"}}}},
        ]},
        topology={"name": "loan_scoring", "entry_step": "fetch", "steps": [
            {"id": "fetch", "type": "tool", "description": "Load the applicant", "next_steps": ["score"],
             "config": {"tool_name": "fetch_applicant"}},
            {"id": "score", "type": "tool", "description": "Score the loan", "next_steps": [],
             "config": {"tool_name": "score_loan"}},
        ]},
    )
    ctx.metadata["output_contracts"] = {
        "fetch": {"output_schema": {"type": OBJ, "properties": {"amount": {"type": "number"}}}}}
    return ctx


@pytest.fixture
def decide(monkeypatch):
    """Scripted decisions: each entry is an exception to raise or a dict to answer with."""
    script = []
    calls = []

    async def fake(client, model=None, system="", user="", **kw):
        calls.append(user)
        answer = script.pop(0) if script else RuntimeError("no answer scripted")
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer)

    monkeypatch.setattr(decision, "decide", fake)
    return script, calls


def _statuses(ctx):
    return [e.data.get("message") for e in ctx.events if e.event == "status" and isinstance(e.data, dict)]


def _steps(ctx):
    return {s["id"]: s for s in ctx.workflow_spec.dag["steps"]}


def test_a_failed_decision_is_retried_once_and_the_retry_can_succeed(decide):
    script, calls = decide
    script += [RuntimeError("model unavailable"), {
        "steps": [{"id": "fetch", "arguments": {"workflow_input": "{{workflow_input}}"}},
                  {"id": "score", "arguments": {"amount": "{{step_fetch_output.amount}}", "income": "{{income}}"}}],
        "input_schema": {"type": OBJ, "required": ["workflow_input", "income"],
                         "properties": {"workflow_input": {"type": "string", "description": "The application"},
                                        "income": {"type": "number", "description": "Income in GBP"}}},
        "reasoning": "wired"}]
    ctx = run(DataFlowLayer().process(_ctx(), _next))

    assert len(calls) == 2
    assert RETRY_MESSAGE in _statuses(ctx)
    assert "dataflow_fell_back" not in ctx.metadata
    steps = _steps(ctx)
    assert steps["score"]["config"]["arguments"] == {"amount": "{{step_fetch_output.amount}}", "income": "{{income}}"}
    # The answer wired every step, so nothing is recorded as unwired.
    assert not [i for i in ctx.metadata.get("contract_issues") or [] if i.get("code") == "dataflow.unwired"]


def test_a_decision_that_succeeds_first_time_is_not_retried(decide):
    script, calls = decide
    script.append({"steps": [{"id": "fetch", "arguments": {"workflow_input": "{{workflow_input}}"}},
                             {"id": "score", "arguments": {"amount": "{{step_fetch_output.amount}}",
                                                           "income": "{{income}}"}}],
                   "input_schema": {"type": OBJ, "properties": {"workflow_input": {"type": "string"},
                                                                "income": {"type": "number"}}}})
    ctx = run(DataFlowLayer().process(_ctx(), _next))
    assert len(calls) == 1
    assert RETRY_MESSAGE not in _statuses(ctx)


def test_when_both_attempts_fail_arguments_are_wired_by_exact_name_only(decide):
    script, calls = decide
    script += [RuntimeError("first"), RuntimeError("second")]
    ctx = run(DataFlowLayer().process(_ctx(), _next))

    assert len(calls) == 2
    assert RETRY_MESSAGE in _statuses(ctx)
    steps = _steps(ctx)
    # A run input of the same name, then an upstream output field of the same name; nothing is guessed.
    assert steps["fetch"]["config"]["arguments"] == {"workflow_input": "{{workflow_input}}"}
    assert steps["score"]["config"]["arguments"] == {"amount": "{{step_fetch_output.amount}}"}
    assert "income" not in steps["score"]["config"]["arguments"]
    assert "region" not in steps["score"]["config"]["arguments"]
    wired = [e.data for e in ctx.events if e.event == "data_flow"]
    assert "failed twice" in wired[-1]["reasoning"]


def test_every_step_left_unwired_becomes_a_blocking_error(decide):
    script, _ = decide
    script += [RuntimeError("first"), RuntimeError("second")]
    ctx = run(DataFlowLayer().process(_ctx(), _next))

    unwired = [i for i in ctx.metadata["contract_issues"] if i.get("code") == "dataflow.unwired"]
    assert [i["step_id"] for i in unwired] == ["score"]
    assert unwired[0]["severity"] == "error"
    assert "income" in unwired[0]["message"]
    # The layer's own check reports it, and validation sends it back to the data-flow layer.
    assert unwired[0]["message"] in DataFlowLayer().postconditions(ctx)
    assert "data_flow" in issue_owners.by_owner(unwired)


def test_an_unwired_connector_step_is_an_error_too(decide):
    script, _ = decide
    script += [RuntimeError("first"), RuntimeError("second")]
    ctx = _ctx()
    ctx.workflow_spec.topology["steps"][1]["next_steps"] = ["post"]
    ctx.workflow_spec.topology["steps"].append(
        {"id": "post", "type": "connector", "description": "Post the score", "next_steps": [],
         "config": {"connector_id": "crm", "operation": "update"}})
    ctx = run(DataFlowLayer().process(ctx, _next))
    unwired = {i["step_id"]: i for i in ctx.metadata["contract_issues"] if i.get("code") == "dataflow.unwired"}
    assert set(unwired) == {"score", "post"}
    assert "connector arguments are unknown" in unwired["post"]["message"]
