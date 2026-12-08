"""Topology pins activity versions; runtime recovery only rebuilds what was specified."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.core.context import PipelineContext
from app.core.specs import WorkflowSpec
from app.layers import codegen
from app.layers.workflow.topology_layer import _pin_activity
from app.services.workflow_engine import step_runners
from app.services.workflow_engine.models import StepType, WorkflowStep

REQ = {"input_schema": {"type": "object", "properties": {"amount": {"type": "number"}}},
       "output_schema": {"type": "object", "properties": {"dscr": {"type": "number"}}},
       "examples": [{"input": {"amount": 1}, "output": {"dscr": 1.2}}]}


def _run(coro):
    return asyncio.run(coro)


def _ctx(**metadata):
    ctx = PipelineContext(query="goal")
    ctx.workflow_spec = WorkflowSpec(goal="goal", inventory={"activities": [
        {"name": "compute_dscr", "version": 4}, {"name": "lookup_rate", "version": 2}, {"name": "unversioned"}]})
    ctx.metadata.update(metadata)
    return ctx


def test_a_bound_activity_gets_its_version_and_requirement():
    ctx = _ctx(activity_bindings={"s1": "compute_dscr"}, activity_versions={"s1": 7},
               activity_requirements={"s1": REQ})
    config = {}
    _pin_activity(ctx, "s1", "compute_dscr", config)
    # The bound build wins over the catalogue's version.
    assert config == {"tool_version": 7, "code_requirement": REQ}


def test_a_catalogue_activity_chosen_by_the_model_is_pinned():
    ctx = _ctx(activity_bindings={"s1": "compute_dscr"})
    config = {}
    _pin_activity(ctx, "s2", "lookup_rate", config)
    assert config == {"tool_version": 2}
    unpinned = {}
    _pin_activity(ctx, "s3", "unversioned", unpinned)
    _pin_activity(ctx, "s4", None, unpinned)
    assert unpinned == {}


def _step(config):
    return WorkflowStep(id="s1", type=StepType.TOOL if hasattr(StepType, "TOOL") else "tool", config=config)


def test_a_step_without_a_requirement_is_not_rebuilt_from_guesses(monkeypatch):
    called = []

    async def resolve(need):
        called.append(need)
        return SimpleNamespace(status="built")

    monkeypatch.setattr(codegen, "resolve_code_need", resolve)
    step = _step({"tool_name": "compute_dscr", "tool_version": 4})
    ok, message = _run(step_runners._recover_missing_activity(step, "compute_dscr"))
    assert ok is False and called == []
    assert "carries no specification" in message
    assert step.config["tool_version"] == 4


@pytest.mark.parametrize("status", ["built", "reused"])
def test_a_step_with_a_requirement_is_rebuilt_and_unpinned(monkeypatch, status):
    needs = []

    async def resolve(need):
        needs.append(need)
        return {"status": status}

    monkeypatch.setattr(codegen, "resolve_code_need", resolve)
    step = _step({"tool_name": "compute_dscr", "tool_version": 4, "code_requirement": REQ})
    ok, message = _run(step_runners._recover_missing_activity(step, "compute_dscr"))
    assert ok is True and message == ""
    assert "tool_version" not in step.config
    need = needs[0]
    assert need.purpose == "activity" and need.origin == "runtime"
    assert need.name_hint == "compute_dscr" and need.requirement == REQ


def test_a_failed_rebuild_keeps_the_pin(monkeypatch):
    async def resolve(need):
        return {"status": "failed", "message": "smoke test failed"}

    monkeypatch.setattr(codegen, "resolve_code_need", resolve)
    step = _step({"tool_name": "compute_dscr", "tool_version": 4, "code_requirement": REQ})
    ok, message = _run(step_runners._recover_missing_activity(step, "compute_dscr"))
    assert ok is False and "(failed)" in message and "smoke test failed" in message
    assert step.config["tool_version"] == 4
