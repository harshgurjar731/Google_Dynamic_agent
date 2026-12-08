"""An agent created in the builder can be tested; revised instructions are put to its author."""
from __future__ import annotations

import asyncio

import pytest

from app.core.context import PipelineContext
from app.core.specs import AgentSpec
from app.layers.agent import verification_layers as vl
from app.runs import runners
from app.runs.manager import LiveRun
from app.services import agent_service

CURRENT = "Answer mortgage affordability questions. " * 3
REVISED = "Answer mortgage affordability questions using the stated income and outgoings. " * 4


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def stubs(monkeypatch):
    saved = []

    async def update_agent(client, agent_id, data, skip_rules=False):
        saved.append((agent_id, data))
        return {"id": agent_id, **data}

    async def decide(ctx, system, user, phase):
        return {"instructions": REVISED}

    monkeypatch.setattr(agent_service, "update_agent", update_agent)
    monkeypatch.setattr(vl, "_decide", decide)
    return saved


def _ctx(confirm):
    ctx = PipelineContext(query="mortgage helper")
    ctx.created_agent_id = "agent-1"
    ctx.agent_config = {"id": "agent-1", "instructions": CURRENT}
    ctx.agent_spec = AgentSpec(agent_name="Mortgage helper")
    ctx.agent_spec.agent_instructions = CURRENT
    ctx.metadata[vl.CONFIRM_REVISION_KEY] = confirm
    return ctx


def test_a_declined_revision_keeps_the_instructions(stubs):
    seen = []

    async def confirm(current, revised, changes):
        seen.append((current, revised, changes))
        return False

    ctx = _ctx(confirm)
    assert _run(vl.AgentEvaluationLayer()._revise(ctx, ["cite the income"])) is False
    assert seen == [(CURRENT, REVISED, ["cite the income"])]
    assert stubs == [] and ctx.agent_spec.agent_instructions == CURRENT
    assert any(e.event == "sublayer" and e.data.get("summary") == "declined" for e in ctx.events)


def test_an_accepted_revision_is_saved_through_agent_service(stubs):
    ctx = _ctx(lambda current, revised, changes: True)
    assert _run(vl.AgentEvaluationLayer()._revise(ctx, ["cite the income"])) is True
    assert stubs == [("agent-1", {"instructions": REVISED})]
    assert ctx.agent_spec.agent_instructions == REVISED and ctx.agent_config["instructions"] == REVISED


def test_the_runner_loads_the_agent_and_reports(stubs, monkeypatch):
    agent = {"id": "agent-1", "name": "Mortgage helper", "description": "Affordability", "instructions": CURRENT,
             "model": "gemini-2.5-flash", "tools": [], "document_library_ids": []}
    seen = {}

    async def get_agent(client, agent_id):
        return agent if agent_id == "agent-1" else None

    async def evaluate(self, ctx):
        seen["instructions"] = ctx.agent_spec.agent_instructions
        seen["confirm"] = ctx.metadata.get(vl.CONFIRM_REVISION_KEY)
        ctx.metadata["agent_evaluation"] = {"passed_first": 2, "passed_after": 3, "instructions_revised": False}

    monkeypatch.setattr(agent_service, "get_agent", get_agent)
    monkeypatch.setattr(vl.AgentEvaluationLayer, "_evaluate", evaluate)
    run = LiveRun(id="r1", kind="agent_evaluation")
    outcome = _run(runners.agent_evaluate(run, client=object(), agent_id="agent-1"))
    assert outcome.status == "completed"
    assert outcome.result == {"agent_id": "agent-1", "passed_first": 2, "passed_after": 3, "instructions_revised": False}
    assert seen["instructions"] == CURRENT and callable(seen["confirm"])

    missing = _run(runners.agent_evaluate(LiveRun(id="r2", kind="agent_evaluation"), client=None, agent_id="nope"))
    assert missing.status == "failed" and "not found" in missing.error
