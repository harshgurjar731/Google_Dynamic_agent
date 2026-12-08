"""Fixes for the claim workflow's validation errors: fan-outs and capability coverage."""
from __future__ import annotations

from app.catalog import store as cstore
from app.layers.workflow.topology_layer import normalise_graph
from app.rules import engine
from app.services.workflow_engine.models import WorkflowDefinition
from app.services.workflow_engine.validation import validate_workflow


def _s(sid, nxt=(), group=None, stype="transform"):
    return {"id": sid, "type": stype, "next_steps": list(nxt), "parallel_group": group,
            "config": {"transform_code": "output = 1"}}


def _by_id(steps):
    return {s["id"]: s for s in steps}


def test_continuations_already_in_one_group_name_only_the_first():
    steps = [_s("triage", ["policy", "fraud"]), _s("policy", ["decide"], "checks"), _s("fraud", ["decide"], "checks"),
             _s("decide")]
    changes = normalise_graph(steps, {})
    assert _by_id(steps)["triage"]["next_steps"] == ["policy"]
    assert any("(group checks)" in c for c in changes)


def test_independent_continuations_become_a_parallel_group():
    steps = [_s("triage", ["policy", "fraud"]), _s("policy", ["decide"]), _s("fraud", ["decide"]), _s("decide")]
    normalise_graph(steps, {"policy": ["triage"], "fraud": ["triage"]})
    by = _by_id(steps)
    assert by["triage"]["next_steps"] == ["policy"]
    assert by["policy"]["parallel_group"] == by["fraud"]["parallel_group"] == "triage_fanout"
    assert by["policy"]["next_steps"] == by["fraud"]["next_steps"] == ["decide"]


def test_dependent_continuations_are_chained():
    steps = [_s("triage", ["policy", "payout"]), _s("policy", ["notify"]), _s("payout", ["notify"]), _s("notify")]
    changes = normalise_graph(steps, {"payout": ["policy"]})
    by = _by_id(steps)
    assert by["triage"]["next_steps"] == ["policy"]
    assert by["policy"]["next_steps"] == ["payout"]
    assert by["payout"]["next_steps"] == ["notify"]
    assert any("(chained)" in c for c in changes)


def test_the_validator_accepts_a_fan_out_to_one_group():
    d = WorkflowDefinition(name="claims", entry_step="triage", steps=[
        _s("triage", ["policy", "fraud"]), _s("policy", ["decide"], "checks"), _s("fraud", ["decide"], "checks"),
        _s("decide")])
    codes = {i.code for i in validate_workflow(d).issues}
    assert "step.multiple_next" not in codes and "parallel.divergent_join" not in codes
    split = WorkflowDefinition(name="claims2", entry_step="triage", steps=[
        _s("triage", ["policy", "fraud"]), _s("policy", ["decide"]), _s("fraud", ["decide"]), _s("decide")])
    assert "step.multiple_next" in {i.code for i in validate_workflow(split).issues}


RULE = {"type": "capability_coverage", "name": "Capability coverage", "enforcement": "block", "enabled": True}


def _annotate(monkeypatch, required):
    monkeypatch.setattr(cstore, "annotations_for",
                        lambda t, i: {"requires_capability": required} if (t, i) == ("agent", "assessor") else {})
    monkeypatch.setattr(cstore, "annotation_sources", lambda t, i: {})


def _claims(with_lookup=True):
    assess = {"id": "assess", "type": "agent",
              "config": {"agent_id": "assessor", "query_template": "Assess {{step_lookup_output}}"}, "next_steps": []}
    lookup = {"id": "lookup", "type": "tool", "config": {"tool_name": "policy_lookup", "arguments": {}},
              "next_steps": ["assess"]}
    if not with_lookup:
        assess["config"]["query_template"] = "Assess the claim"
        return WorkflowDefinition(name="c", entry_step="assess", steps=[assess])
    return WorkflowDefinition(name="c", entry_step="lookup", steps=[lookup, assess])


def test_coverage_counts_what_the_workflow_hands_an_agent(monkeypatch):
    _annotate(monkeypatch, ["capability.computation", "capability.retrieval", "capability.reasoning.analysis"])
    assert engine.check_workflow(_claims(), {"assessor": {"id": "assessor"}}, {}, [RULE]) == []


def test_coverage_flags_what_nothing_provides(monkeypatch):
    _annotate(monkeypatch, ["capability.computation"])
    issues = engine.check_workflow(_claims(with_lookup=False), {"assessor": {"id": "assessor"}}, {}, [RULE])
    assert len(issues) == 1
    assert issues[0].severity == "error" and issues[0].step_id == "assess"
    assert "capability.computation" in issues[0].message
