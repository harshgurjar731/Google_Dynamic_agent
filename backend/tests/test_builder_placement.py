"""An activity created on the builder canvas is written to fit the steps around it (builder_context)."""
from __future__ import annotations

import asyncio

import pytest

from app.core.context import PipelineContext
from app.services.workflow_engine import builder_context as bc
from app.services.workflow_engine import rule_validation
from app.services.workflow_engine.models import WorkflowDefinition
from app.services.workflow_engine.validation import validate_workflow

OBJ = "object"
CATALOG = {
    "fetch_applicant": {"version": 1, "input": {"type": OBJ, "properties": {"applicant_id": {"type": "string"}}},
                        "output": {"type": OBJ, "properties": {"amount": {"type": "number"},
                                                              "income": {"type": "number"}}}},
    "notify": {"version": 1, "input": {"type": OBJ, "properties": {"text": {"type": "string"},
                                                                   "to": {"type": "string"}}},
               "output": {"type": OBJ, "properties": {"sent": {"type": "boolean"}}}},
}


def run(coro):
    return asyncio.run(coro)


def _definition():
    return {
        "name": "loan_review", "entry_step": "fetch",
        "input_schema": [{"name": "applicant_id", "type": "string", "required": True, "description": "Who applied"}],
        "steps": [
            {"id": "fetch", "type": "tool", "description": "Load the applicant",
             "config": {"tool_name": "fetch_applicant", "arguments": {"applicant_id": "{{applicant_id}}"}},
             "next_steps": ["assess"]},
            {"id": "assess", "type": "agent", "description": "Assess the risk",
             "config": {"agent_id": "a1", "query_template": "Assess {{step_fetch_output}}",
                        "output_schema": {"type": OBJ, "properties": {"risk": {"type": "string"}}}},
             "next_steps": ["score"]},
            {"id": "score", "type": "tool", "description": "Score it",
             "config": {"tool_name": "score_new"}, "next_steps": ["send"]},
            {"id": "send", "type": "tool", "description": "Tell the applicant",
             "config": {"tool_name": "notify", "arguments": {}}, "next_steps": []},
        ],
    }


# --------------------------------------------------------------------------- step_neighbours
def test_neighbours_list_the_closest_steps_first_with_output_schemas():
    up, down = bc.step_neighbours(_definition(), after=["assess"], before=["send"], catalog=CATALOG)
    assert [u["id"] for u in up] == ["assess", "fetch", "workflow_input"]
    assert up[0]["output_schema"] == {"type": OBJ, "properties": {"risk": {"type": "string"}}}
    assert up[0]["variable"] == "step_assess_output"
    assert up[1]["activity"] == "fetch_applicant" and up[1]["outputs"] == ["amount", "income"]
    assert up[2]["outputs"] == ["applicant_id"]
    assert up[2]["output_schema"]["required"] == ["applicant_id"]
    assert [d["id"] for d in down] == ["send"]
    assert down[0]["inputs"] == ["text", "to"]


def test_an_existing_step_uses_its_own_parents_and_children():
    definition = WorkflowDefinition(**_definition())  # a model is read as plain JSON too
    up, down = bc.step_neighbours(definition, after=["send"], before=["fetch"], step_id="score", catalog=CATALOG)
    assert [u["id"] for u in up] == ["assess", "fetch", "workflow_input"]
    assert "score" not in [u["id"] for u in up]
    assert [d["id"] for d in down] == ["send"]


def test_upstream_is_capped_and_unschemaed_steps_say_what_they_return():
    steps = [{"id": f"s{i}", "type": "agent", "config": {}, "next_steps": [f"s{i + 1}"]} for i in range(9)]
    steps.append({"id": "s9", "type": "transform", "config": {}, "next_steps": []})
    up, _ = bc.step_neighbours({"steps": steps}, after=["s8"])
    assert len(up) == bc.MAX_UPSTREAM and up[0]["id"] == "s8"
    assert "no declared schema" in up[0]["outputs"]


def test_a_half_built_draft_is_fine():
    draft = {"steps": [{"id": "a", "type": "agent"}, {"type": "tool"}, "junk",
                       {"id": "b", "type": "condition", "config": {"true_step": "c", "false_step": "ghost"}},
                       {"id": "c", "type": "tool", "config": {}}]}
    up, down = bc.step_neighbours(draft, after=["b", "", "ghost"], before=["c", "nowhere"])
    assert [u["id"] for u in up] == ["b"]
    assert [d["id"] for d in down] == ["c"]
    assert bc.step_neighbours({}, after=None) == ([], [])
    assert bc.step_neighbours(None) == ([], [])


def test_condition_branches_and_parallel_groups_are_children_and_parents():
    steps = [
        {"id": "start", "type": "agent", "config": {}, "next_steps": ["p1"]},
        {"id": "p1", "type": "tool", "config": {}, "parallel_group": "g", "next_steps": ["check"]},
        {"id": "p2", "type": "tool", "config": {}, "parallel_group": "g", "next_steps": ["check"]},
        {"id": "check", "type": "condition", "config": {"true_step": "yes", "false_step": "no"}},
        {"id": "yes", "type": "agent", "config": {}}, {"id": "no", "type": "agent", "config": {}},
    ]
    up, down = bc.step_neighbours({"steps": steps}, step_id="check")
    assert [u["id"] for u in up][:2] == ["p1", "p2"] and "start" in [u["id"] for u in up]
    assert [d["id"] for d in down] == ["yes", "no"]
    # A step in a group has the group's predecessor as its parent.
    up, _ = bc.step_neighbours({"steps": steps}, step_id="p2")
    assert [u["id"] for u in up] == ["start"]


# --------------------------------------------------------------------------- synthesis in place
def test_synthesis_in_place_goes_through_the_requirement_pipeline(monkeypatch):
    from app.layers import codegen
    from app.runs import runners

    seen = {}

    async def resolve(need, client=None, on_event=None, code_check=None):
        seen["need"] = need
        seen["code_check"] = code_check
        return {"status": "created", "tool_name": "score_loan", "version": 1, "tool_id": "t1",
                "output_schema": {"type": OBJ, "properties": {"score": {"type": "number"}}}}

    monkeypatch.setattr(codegen, "resolve_code_need", resolve)
    ctx = PipelineContext(query="Score the loan", client=object())
    placement = {"definition": _definition(), "after_step_id": "assess", "before_step_ids": ["send"]}
    out = run(runners._synthesise_in_place(ctx, "Score the loan from income", placement, relay=None,
                                           code_check="check", guidance="Use GBP"))

    need = seen["need"]
    assert need.purpose == "activity" and need.origin == "workflow"
    assert need.intent == "Score the loan from income" and need.guidance == "Use GBP"
    assert [u["id"] for u in need.upstream] == ["assess", "fetch", "workflow_input"]
    assert [d["id"] for d in need.downstream] == ["send"]
    assert seen["code_check"] == "check"
    assert out["status"] == "created" and out["name"] == "score_loan" and out["tool_id"] == "t1"
    assert out["output_schema"]["properties"] == {"score": {"type": "number"}}
    assert out["reused"] is False


def test_synthesis_without_a_definition_has_no_neighbours(monkeypatch):
    from app.layers import codegen
    from app.runs import runners

    seen = {}

    async def resolve(need, **kw):
        seen["need"] = need
        return {"status": "reused", "name": "existing", "reused": True, "reason": "already fits"}

    monkeypatch.setattr(codegen, "resolve_code_need", resolve)
    ctx = PipelineContext(query="x", client=object())
    out = run(runners._synthesise_in_place(ctx, "x", {"definition": {}}, relay=None))
    assert seen["need"].upstream == [] and seen["need"].downstream == []
    assert out["name"] == "existing" and out["reused"] is True and out["reason"] == "already fits"


# --------------------------------------------------------------------------- fan-outs
def test_fix_fan_outs_groups_independent_targets():
    d = {"name": "w", "steps": [
        {"id": "a", "type": "agent", "config": {}, "next_steps": ["b", "c"]},
        {"id": "b", "type": "agent", "config": {}, "next_steps": ["d"]},
        {"id": "c", "type": "agent", "config": {}, "next_steps": ["d"]},
        {"id": "d", "type": "agent", "config": {}, "next_steps": []},
    ]}
    fixed, changes = bc.fix_fan_outs(d)
    steps = {s["id"]: s for s in fixed["steps"]}
    assert steps["a"]["next_steps"] == ["b"]
    assert steps["b"]["parallel_group"] == steps["c"]["parallel_group"] == "a_fanout"
    assert changes and "a_fanout" in changes[0]
    assert d["steps"][0]["next_steps"] == ["b", "c"]  # the input is not changed


def test_fix_fan_outs_chains_dependent_targets():
    d = {"name": "w", "steps": [
        {"id": "a", "type": "agent", "config": {}, "next_steps": ["c", "b"]},
        {"id": "b", "type": "agent", "config": {"query_template": "Use {{step_c_output}}"}, "next_steps": ["d"]},
        {"id": "c", "type": "agent", "config": {}, "next_steps": ["d"]},
        {"id": "d", "type": "agent", "config": {}, "next_steps": []},
    ]}
    assert bc.reference_dependencies(d)["b"] == ["c"]
    fixed, changes = bc.fix_fan_outs(d)
    steps = {s["id"]: s for s in fixed["steps"]}
    assert steps["a"]["next_steps"] == ["c"]
    assert steps["c"]["next_steps"] == ["b"]
    assert steps["b"]["next_steps"] == ["d"]
    assert any("(chained)" in c for c in changes)


def test_a_graph_without_fan_outs_is_left_alone():
    fixed, changes = bc.fix_fan_outs(_definition())
    assert changes == []
    assert [s["next_steps"] for s in fixed["steps"]] == [s["next_steps"] for s in _definition()["steps"]]


# --------------------------------------------------------------------------- agent output schemas
def _with_agent_schema(schema):
    d = _definition()
    d["steps"][1]["config"]["output_schema"] = schema
    return WorkflowDefinition(**d)


def _codes(result):
    return {(i.code, i.severity) for i in result.issues if i.step_id == "assess"}


def test_an_agent_output_schema_is_validated():
    assert not _codes(validate_workflow(_with_agent_schema({"type": OBJ, "properties": {"r": {"type": "string"}}})))
    assert ("agent.bad_output_schema", "error") in _codes(validate_workflow(_with_agent_schema({"type": "string"})))
    assert ("agent.empty_output_schema", "warning") in _codes(
        validate_workflow(_with_agent_schema({"type": OBJ, "properties": {}})))
    assert ("agent.bad_output_schema", "warning") in _codes(validate_workflow(_with_agent_schema(
        {"type": OBJ, "properties": {"r": {"type": "string"}}, "required": ["r", "missing"]})))


def test_rule_validation_keeps_the_output_schema_error(monkeypatch):
    async def no_catalog():
        return {}

    async def no_inventory(client):
        return {}, {}

    monkeypatch.setattr(rule_validation, "_activity_catalog", no_catalog)
    monkeypatch.setattr(rule_validation, "_inventory", no_inventory)
    result = run(rule_validation.validate_with_rules(_with_agent_schema(["not", "a", "schema"]), client=object()))
    assert not result.valid
    assert ("agent.bad_output_schema", "error") in _codes(result)
