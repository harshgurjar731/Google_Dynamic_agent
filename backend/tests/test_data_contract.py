"""The workflow's data contract: decided once, checked, and built to by every later layer."""
from __future__ import annotations

import asyncio
import copy
import json

import pytest

from app.core import decision
from app.core.context import PipelineContext
from app.core.specs import CapabilitySpec, CodeNeed, WorkflowSpec
from app.layers.codegen.layers import ReuseResolutionLayer, RequirementContext, contract_misfit
from app.layers.codegen.profiles import PROFILES
from app.layers.workflow import data_contract_layer as dc
from app.layers.workflow.dataflow_layer import DataFlowLayer

OBJ = "object"


def run(coro):
    return asyncio.run(coro)


async def _next(ctx):
    return ctx


def _field(t, d):
    return {"type": t, "description": d}


APPLICATION = {"type": OBJ, "required": ["amount", "turnover"],
               "properties": {"amount": _field("number", "Loan amount in GBP"),
                              "turnover": _field("number", "Annual turnover in GBP, before tax")}}
RISK = {"type": OBJ, "required": ["score"], "properties": {"score": _field("number", "Risk score, 0 to 100")}}
DECISION = {"type": OBJ, "required": ["approved"], "properties": {"approved": _field("boolean", "Approved or not")}}

GOOD = {
    "records": [
        {"name": "application", "origin": "run_input", "description": "The application", "schema": APPLICATION},
        {"name": "risk", "origin": "score", "description": "The risk assessment", "schema": RISK},
        {"name": "decision", "origin": "decide", "description": "The decision", "schema": DECISION},
    ],
    "bindings": [
        {"capability_id": "score", "consumes": ["application"], "produces": "risk"},
        # 'decide' reads 'risk', so it must run after 'score' even though the plan did not say so.
        {"capability_id": "decide", "consumes": ["application", "risk"], "produces": "decision"},
    ],
    "reasoning": "One run input, one record per step.",
}


def _caps():
    return [CapabilitySpec(id="score", name="Score risk", purpose="Score the risk", kind="activity"),
            CapabilitySpec(id="decide", name="Decide", purpose="Decide the loan", kind="agent")]


def _ctx() -> PipelineContext:
    ctx = PipelineContext(query="Decide loan applications", client=object())
    ctx.workflow_spec = WorkflowSpec(goal="Decide loan applications", workflow_name="loans", capabilities=_caps())
    return ctx


@pytest.fixture
def decide(monkeypatch):
    script, calls = [], []

    async def fake(client, model=None, system="", user="", **kw):
        calls.append(user)
        answer = script.pop(0) if script else RuntimeError("no answer scripted")
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer)

    monkeypatch.setattr(decision, "decide", fake)
    return script, calls


def _with_contract(contract=GOOD) -> WorkflowSpec:
    spec = WorkflowSpec(goal="g", workflow_name="loans", capabilities=_caps())
    spec.data_contract = {"records": copy.deepcopy(contract["records"]),
                          "bindings": copy.deepcopy(contract["bindings"])}
    return spec


# --------------------------------------------------------------------------- the layer
def test_the_contract_is_applied_and_ordering_is_added(decide):
    script, calls = decide
    script.append(copy.deepcopy(GOOD))
    ctx = run(dc.DataContractLayer().process(_ctx(), _next))

    assert len(calls) == 1
    spec = ctx.workflow_spec
    assert [r["name"] for r in spec.data_contract["records"]] == ["application", "risk", "decision"]
    caps = {c.id: c for c in spec.capabilities}
    assert caps["decide"].depends_on == ["score"]
    assert caps["decide"].inputs == ["application", "risk"] and caps["decide"].outputs == ["decision"]
    assert caps["score"].depends_on == []
    event = next(e.data for e in ctx.events if e.event == "data_contract")
    assert event["ordering"] == ["'decide' now runs after 'score' (it reads 'risk')"]
    assert "unresolved_postconditions" not in ctx.metadata
    assert dc.check_contract(spec.data_contract, spec.capabilities) == []


def test_contract_problems_are_sent_back_and_fixed(decide):
    script, calls = decide
    bad = copy.deepcopy(GOOD)
    bad["records"][1]["schema"] = {"type": OBJ, "properties": {"score": {"type": "number"}}}  # no description
    bad["bindings"][1]["produces"] = None  # an agent that produces nothing
    script += [bad, copy.deepcopy(GOOD)]
    ctx = run(dc.DataContractLayer().process(_ctx(), _next))

    assert len(calls) == 2
    repair = calls[1]
    assert "Field 'risk.score' has no description" in repair
    assert "'decide' (agent) produces no record" in repair
    assert "YOUR PREVIOUS ANSWER" in repair
    assert "unresolved_postconditions" not in ctx.metadata
    assert dc.check_contract(ctx.workflow_spec.data_contract, ctx.workflow_spec.capabilities) == []


def test_problems_that_are_not_fixed_are_recorded(decide):
    script, _ = decide
    bad = copy.deepcopy(GOOD)
    bad["records"][0]["name"] = "Application"
    bad["bindings"][0]["consumes"] = ["Application"]
    bad["bindings"][1]["consumes"] = ["Application", "risk"]
    script += [bad, copy.deepcopy(bad), copy.deepcopy(bad)]
    ctx = run(dc.DataContractLayer().process(_ctx(), _next))
    unresolved = ctx.metadata["unresolved_postconditions"]["data_contract"]
    assert "Record name 'Application' is not snake_case." in unresolved


def test_check_contract_catches_order_origin_and_duplicates():
    caps = _caps()
    caps[1].depends_on = ["score"]
    contract = copy.deepcopy(GOOD)
    # 'score' reads what 'decide' produces, but 'decide' runs after it.
    contract["bindings"][0]["consumes"] = ["application", "decision"]
    contract["records"].append({"name": "extra", "origin": "nowhere", "schema": RISK})
    problems = dc.check_contract(contract, caps)
    assert "'score' consumes 'decision' from 'decide', which runs after it." in problems
    assert any("origin 'nowhere'" in p for p in problems)
    assert dc.check_contract(None, caps) == ["The contract defines no records."]


def test_a_failed_decision_leaves_no_contract(decide):
    script, _ = decide
    script += [RuntimeError("down")]
    ctx = run(dc.DataContractLayer().process(_ctx(), _next))
    assert ctx.workflow_spec.data_contract is None
    assert dc.contract_of(ctx.workflow_spec) is None


# --------------------------------------------------------------------------- helpers
def test_the_helpers_later_layers_use():
    spec = _with_contract()
    assert dc.record_ref(spec, "application") == "{{application}}"
    assert dc.record_ref(spec, "risk") == "{{step_score_output.risk}}"
    assert dc.record_ref(spec, "unknown") == "{{unknown}}"
    assert dc.record_schema(spec, "risk") == RISK
    assert dc.output_schema_for(spec, "score") == {
        "type": OBJ, "properties": {"risk": RISK}, "required": ["risk"],
        "description": "An object holding the 'risk' record."}
    assert dc.input_schema_for(spec, "decide") == {
        "type": OBJ, "properties": {"application": APPLICATION, "risk": RISK}, "required": ["application", "risk"]}
    assert dc.input_schema_for(spec, "missing") is None
    fields = dc.run_input_fields(spec)
    assert [(f["name"], f["type"], f["required"]) for f in fields] == [("application", OBJ, True)]
    assert fields[0]["schema"] == APPLICATION
    block = dc.design_block(spec, spec.capabilities[1])
    assert "DATA CONTRACT (mandatory)" in block and "{{step_score_output.risk}}" in block
    wiring = dc.wiring_block(spec)
    assert '"returns": "decision"' in wiring
    # Without a contract every helper stays quiet.
    empty = WorkflowSpec(goal="g")
    assert dc.wiring_block(empty) == "" and dc.run_input_fields(empty) == []
    assert dc.output_schema_for(empty, "score") is None and dc.design_block(empty, spec.capabilities[0]) == ""


# --------------------------------------------------------------------------- activities held to it
def _need_contract(spec):
    return {"input_schema": dc.input_schema_for(spec, "score"), "output_schema": dc.output_schema_for(spec, "score")}


FITTING = {"name": "score_application", "purpose": "activity", "description": "Scores an application.",
           "parameters": {"type": OBJ, "properties": {"application": APPLICATION}},
           "output_schema": {"type": OBJ, "properties": {"risk": RISK}}}


def test_an_activity_spec_is_held_to_the_contract():
    contract = _need_contract(_with_contract())
    assert contract_misfit(contract, FITTING) == []
    assert contract_misfit(None, {"name": "anything"}) == []

    wrong_names = {**FITTING, "parameters": {"type": OBJ, "properties": {"app": APPLICATION}},
                   "output_schema": {"type": OBJ, "properties": {"result": RISK}}}
    assert contract_misfit(contract, wrong_names) == ["takes no 'application'", "returns no 'risk'"]

    thin = {**FITTING, "parameters": {"type": OBJ, "properties": {"application": {
        "type": OBJ, "properties": {"amount": {"type": "number"}}}}}}
    assert contract_misfit(contract, thin) == ["its 'application' lacks turnover"]


def test_wiring_is_taken_from_the_contract():
    spec = _with_contract()
    spec.inventory = {"activities": [{"name": "score_application", "parameters": FITTING["parameters"],
                                      "output_schema": FITTING["output_schema"]}]}
    ctx = PipelineContext(query="g", client=object())
    ctx.workflow_spec = spec
    steps = [
        {"id": "score", "type": "tool", "config": {"tool_name": "score_application", "arguments": "bad"},
         "next_steps": ["decide"]},
        {"id": "decide", "type": "agent", "config": {"query_template": "Decide"}, "next_steps": []},
        {"id": "other", "type": "agent", "config": {}, "next_steps": []},
    ]
    fields = [{"name": "workflow_input", "type": "string"}]
    DataFlowLayer()._apply_contract(ctx, steps, fields)

    assert steps[0]["config"]["arguments"] == {"application": "{{application}}"}
    assert steps[1]["config"]["input_records"] == {"application": "{{application}}",
                                                    "risk": "{{step_score_output.risk}}"}
    assert steps[1]["config"]["output_schema"]["properties"] == {"decision": DECISION}
    assert "input_records" not in steps[2]["config"]  # no binding, left alone
    assert [f["name"] for f in fields] == ["workflow_input", "application"]


def test_contract_records_an_activity_does_not_take_are_not_forced_on_it():
    spec = _with_contract()
    spec.inventory = {"activities": [{"name": "narrow", "parameters": {
        "type": OBJ, "properties": {"amount": {"type": "number"}}}}]}
    ctx = PipelineContext(query="g", client=object())
    ctx.workflow_spec = spec
    steps = [{"id": "score", "type": "tool", "config": {"tool_name": "narrow"}, "next_steps": []}]
    DataFlowLayer()._apply_contract(ctx, steps, [])
    assert steps[0]["config"]["arguments"] == {}


# --------------------------------------------------------------------------- reuse
def _reuse(catalogue, decide_script, decide_calls):
    need = CodeNeed(purpose="activity", origin="workflow", intent="Score an application",
                    contract=_need_contract(_with_contract()))
    rctx = RequirementContext(need=need, profile=PROFILES["activity"], client=object(), catalogue=catalogue)
    run(ReuseResolutionLayer().run(rctx))
    return rctx


def test_reuse_requires_an_activity_that_fits_the_contract(decide):
    script, calls = decide
    misfit = {**FITTING, "name": "score_other", "output_schema": {"type": OBJ, "properties": {"result": RISK}}}

    # Only a misfit exists: the model is not even asked, and a new activity will be built.
    rctx = _reuse([misfit], script, calls)
    assert calls == [] and rctx.resolution is None

    # The model may only choose among fitting candidates; naming the misfit is refused.
    script.append({"action": "exists", "existing_name": "score_other", "reason": "close enough"})
    rctx = _reuse([misfit, FITTING], script, calls)
    assert len(calls) == 1
    assert "score_other" not in calls[0].split("CANDIDATES:")[1]
    assert rctx.resolution is None

    script.append({"action": "exists", "existing_name": "score_application", "reason": "same contract"})
    rctx = _reuse([misfit, FITTING], script, calls)
    assert rctx.resolution is not None and rctx.resolution.status == "reused"
    assert rctx.resolution.name == "score_application"
