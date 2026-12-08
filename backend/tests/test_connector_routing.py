"""Connector mode needs a real, attachable connector; invalid plans are never compiled."""
from __future__ import annotations

import asyncio

from app.core.context import PipelineContext
from app.core.specs import CapabilitySpec, WorkflowSpec
from app.layers.workflow import finalize_layers
from app.layers.workflow.execution_mode_layer import ExecutionModeLayer
from app.layers.workflow.topology_layer import StepTopologyLayer


def _ctx():
    ctx = PipelineContext(query="claims")
    ctx.workflow_spec = WorkflowSpec(
        goal="claims", workflow_name="claims",
        capabilities=[CapabilitySpec(id="weather", name="Weather"), CapabilitySpec(id="rates", name="Rates"),
                      CapabilitySpec(id="crm", name="CRM", depends_on=["weather"])],
        inventory={"connector_ids": ["crm-conn"]})
    return ctx


def _modes(ctx):
    ExecutionModeLayer().apply(ctx, {"modes": [
        {"capability_id": "weather", "mode": "connector", "connector_id": None, "why": "public API"},
        {"capability_id": "rates", "mode": "connector", "connector_id": "ghost-conn", "why": "rates feed"},
        {"capability_id": "crm", "mode": "connector", "connector_id": "crm-conn", "why": "CRM"},
    ]})
    return {c.id: c for c in ctx.workflow_spec.capabilities}


def test_connector_mode_needs_an_attachable_connector():
    ctx = _ctx()
    caps = _modes(ctx)
    assert caps["weather"].kind == "activity" and caps["weather"].connector_id is None
    assert "HTTP activity" in caps["weather"].mode_rationale
    assert caps["rates"].kind == "activity" and caps["rates"].connector_id is None
    assert caps["crm"].kind == "connector" and caps["crm"].connector_id == "crm-conn"
    event = next(e for e in ctx.events if e.event == "execution_modes")
    assert event.data["counts"] == {"activity": 2, "connector": 1}


def test_step_topology_binds_the_chosen_connector():
    ctx = _ctx()
    _modes(ctx)
    StepTopologyLayer().apply(ctx, {"entry_step": "weather", "steps": [
        {"id": "weather", "type": "tool", "next_steps": ["crm"]},
        {"id": "crm", "type": "connector", "next_steps": []},
    ]})
    steps = {s["id"]: s for s in ctx.workflow_spec.topology["steps"]}
    assert steps["crm"]["config"]["connector_id"] == "crm-conn"


def test_an_invalid_plan_is_not_compiled(monkeypatch):
    def compile_to_disk(definition, name):  # pragma: no cover - must not run
        raise AssertionError("compiled an invalid plan")

    monkeypatch.setattr(finalize_layers, "compile_to_disk", compile_to_disk)
    ctx = _ctx()
    ctx.metadata[finalize_layers._DEFINITION_KEY] = object()
    ctx.metadata[finalize_layers.VALIDATION_FAILED_KEY] = True

    async def _next(c):
        return c

    asyncio.run(finalize_layers.WorkflowCompilationLayer().process(ctx, _next))
    compiled = [e.data for e in ctx.events if e.event == "compiled"]
    assert compiled == [{"skipped": True, "error": "Not compiled — the workflow has validation errors."}]
    assert "compiled" not in ctx.metadata
