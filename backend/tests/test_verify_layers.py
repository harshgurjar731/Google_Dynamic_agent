"""The Verify stage: scenarios run end to end, failures are repaired, side effects are stubbed."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.core import decision
from app.core.context import PipelineContext
from app.core.specs import WorkflowSpec
from app.layers.workflow import issue_owners
from app.layers.workflow import verify_layers as vl
from app.services.workflow_engine import dry_run
from app.services.workflow_engine.models import (StepResult, StepType, WorkflowDefinition, WorkflowRun,
                                                 WorkflowStatus, WorkflowStep)

OBJ = "object"


def run(coro):
    return asyncio.run(coro)


async def _next(ctx):
    return ctx


def _definition():
    return WorkflowDefinition(name="loan_check", entry_step="assess",
                              input_schema=[{"name": "amount", "type": "number", "required": True}],
                              steps=[WorkflowStep(id="assess", type="agent", next_steps=["notify"],
                                                  config={"agent_id": "a1", "query_template": "Assess {{amount}}",
                                                          "output_schema": {"type": OBJ, "required": ["decision"],
                                                                            "properties": {"decision": {
                                                                                "type": "string"}}}}),
                                     WorkflowStep(id="notify", type="connector",
                                                  config={"connector_id": "crm", "tool_name": "send",
                                                          "arguments": {"text": "{{step_assess_output.decision}}"}})])


def _ctx(definition=None):
    ctx = PipelineContext(query="Check loans", client=object())
    ctx.workflow_spec = WorkflowSpec(goal="Check loans", workflow_name="loan_check", provisioned_agents={})
    vl._set_definition(ctx, definition or _definition())
    return ctx


SCENARIOS = {"scenarios": [
    {"name": "Small loan", "description": "approved", "input": {"amount": 1000},
     "expectations": [{"path": "step_assess_output.decision", "equals": "approve"}, {"path": "bad", "exists": True}]},
    {"name": "Big loan", "input": {"amount": 900000},
     "expectations": [{"path": "step_assess_output.decision", "in": ["refer", "decline"]}]},
    {"name": "No input object", "input": "nope"},
]}


@pytest.fixture
def scripted(monkeypatch):
    """decide() answers from a queue; engine.execute_workflow returns runs built from the scenario input."""
    from app.services.workflow_engine import engine

    state = {"answers": [], "decide_calls": [], "runs": [], "decisions": {}}

    async def decide(client, model=None, system="", user="", **kw):
        state["decide_calls"].append(user)
        return json.dumps(state["answers"].pop(0))

    async def execute_workflow(name, input_vars=None, execution_id=None, wait_for_result=False):
        state["runs"].append((name, dict(input_vars or {}), execution_id))
        amount = (input_vars or {}).get("amount", 0)
        decision_value = state["decisions"].get(amount, "approve" if amount < 5000 else "refer")
        output = {"decision": decision_value} if decision_value is not None else {"verdict": "?"}
        return WorkflowRun(execution_id=execution_id, workflow_name=name, status=WorkflowStatus.COMPLETED,
                           step_results=[StepResult(step_id="assess", status="completed", output=output),
                                         StepResult(step_id="notify", status="completed",
                                                    output={"dry_run": True, "would_send": {}})],
                           variables={**(input_vars or {}), "step_assess_output": output})

    monkeypatch.setattr(decision, "decide", decide)
    monkeypatch.setattr(engine, "execute_workflow", execute_workflow)
    return state


# --------------------------------------------------------------------------- scenarios
def test_scenario_design_keeps_usable_scenarios_and_checks_their_paths(scripted):
    scripted["answers"] += [SCENARIOS] * 3  # the answer, then two repair rounds that change nothing
    ctx = run(vl.ScenarioDesignLayer().process(_ctx(), _next))
    assert len(scripted["decide_calls"]) == 3
    scenarios = ctx.metadata[vl.SCENARIOS_KEY]
    assert [s["name"] for s in scenarios] == ["Small loan", "Big loan"]
    # The bad path was sent back as a problem; the model kept answering the same, so it is unresolved.
    assert any("path 'bad' does not start with an existing step_<id>_output" in p
               for p in ctx.metadata["unresolved_postconditions"]["scenario_design"])


def test_a_scenario_checks_steps_typed_outputs_and_expected_outcomes(scripted):
    ctx = _ctx()
    ok = run(vl.run_scenario(ctx, "loan_check", {"name": "Small", "input": {"amount": 10},
                                                 "expectations": [{"path": "step_assess_output.decision",
                                                                   "equals": "APPROVE"}]}))
    assert ok["passed"] and ok["steps_run"] == 2 and ok["steps_completed"] == 2
    assert scripted["runs"][0][2].startswith("dryrun-")

    scripted["decisions"][20] = None  # the agent returns the wrong shape
    bad = run(vl.run_scenario(ctx, "loan_check", {"name": "Typed", "input": {"amount": 20}, "expectations": [
        {"path": "step_assess_output.decision", "exists": True}]}))
    assert not bad["passed"]
    assert any(p.startswith("Step 'assess' output:") for p in bad["problems"])
    assert bad["expectation_misses"][0]["why"] == "is missing"

    miss = run(vl.run_scenario(ctx, "loan_check", {"name": "Big", "input": {"amount": 900000}, "expectations": [
        {"path": "step_assess_output.decision", "in": ["decline"]}, {"path": "step_ghost_output.x", "equals": 1}]}))
    assert miss["expectation_misses"][0]["actual"] == "refer" and miss["unreached"] == 1
    assert miss["problems"] == [] and not miss["passed"]


def test_compare_operators():
    assert vl._compare(5, {"min": 1, "max": 10}) is None
    assert vl._compare(11, {"max": 10}) == "expected max 10, got 11"
    assert vl._compare("3.0", {"equals": 3}) is None
    assert vl._compare(None, {"exists": False}, missing=None) is None
    assert vl._compare(1, {"exists": False}) == "exists but should not"


def test_failures_are_repaired_and_the_scenarios_run_again(scripted, monkeypatch):
    from app.services import workflow_revision_service as revisions
    from app.services.workflow_engine import engine

    ctx = _ctx()
    ctx.metadata[vl.SCENARIOS_KEY] = [{"name": "Big", "input": {"amount": 900000}, "expectations": [
        {"path": "step_assess_output.decision", "equals": "refer"}]}]
    scripted["decisions"][900000] = None  # round 1: the wrong shape
    applied = []

    async def propose(client, name, instruction, **kw):
        assert "Scenario 'Big':" in instruction and "do not add steps" in instruction
        return {"id": "rev-1", "summary": "Return the decision field"}

    def apply(name, revision_id):
        applied.append(revision_id)
        scripted["decisions"].pop(900000)  # the repair fixed the agent

    monkeypatch.setattr(revisions, "propose", propose)
    monkeypatch.setattr(revisions, "apply", apply)
    monkeypatch.setattr(engine, "get_workflow", lambda name: _definition())
    result = run(vl.run_verification(ctx))
    assert applied == ["rev-1"]
    assert result["passed"] is True and result["rounds"] == 2 and result["rolled_back"] == 0
    assert result["passed_count"] == 1 and len(scripted["runs"]) == 2
    assert ctx.metadata[vl.RESULT_KEY] is result


def test_a_repair_that_does_not_help_is_undone(scripted, monkeypatch):
    from app.services import workflow_revision_service as revisions
    from app.services.workflow_engine import engine

    ctx = _ctx()
    ctx.metadata[vl.SCENARIOS_KEY] = [{"name": "Big", "input": {"amount": 900000}, "expectations": []}]
    scripted["decisions"][900000] = None
    restored = []

    async def propose(client, name, instruction, **kw):
        return {"id": "rev-2", "summary": "no real change"}

    monkeypatch.setattr(revisions, "propose", propose)
    monkeypatch.setattr(revisions, "apply", lambda name, rid: None)
    monkeypatch.setattr(engine, "get_workflow", lambda name: _definition())
    monkeypatch.setattr(engine, "save_workflow", lambda d: restored.append(d.name))
    result = run(vl.run_verification(ctx))
    assert result["passed"] is False and result["rolled_back"] == 1
    assert restored == ["loan_check"]
    assert any("did not improve" in n for n in result["expectation_notes"])


# --------------------------------------------------------------------------- dry runs
def test_connectors_and_reviews_are_stubbed_and_mcp_tools_are_not_called(monkeypatch):
    from app.services.workflow_engine import step_runners

    async def must_not_call(step, variables):
        raise AssertionError("a connector (MCP tool) was called during a dry run")

    monkeypatch.setitem(step_runners.STEP_RUNNERS, StepType.CONNECTOR, must_not_call)
    connector = WorkflowStep(id="post", type="connector", config={
        "connector_name": "CRM", "tool_name": "update_record", "arguments": {"id": "{{case_id}}"}})
    review = WorkflowStep(id="approve", type="human_review", config={"title": "Approve"})

    async def main():
        with dry_run.enabled():
            assert dry_run.active()
            got = await step_runners.run_step(connector, {"case_id": "C-9"})
            ok = await step_runners.run_step(review, {})
        assert not dry_run.active()
        return got, ok

    got, ok = run(main())
    assert got.status == "completed"
    assert got.output == {"dry_run": True, "connector": "CRM", "tool": "update_record", "would_send": {"id": "C-9"}}
    assert ok.output["review"]["decision"] == "approved" and ok.output["review"]["dry_run"] is True
    assert not dry_run.stubs(connector)  # outside a dry run nothing is stubbed


def test_agents_with_connectors_are_flagged(scripted):
    ctx = _ctx()
    ctx.workflow_spec.provisioned_agents = {"assess": {"agent_id": "a1", "connectors": ["crm"]}}
    out = run(vl.run_scenario(ctx, "loan_check", {"name": "s", "input": {"amount": 1}}))
    assert out["warnings"] == ["Step 'assess' uses live connectors — they were not stubbed."]

    builder = _ctx()
    builder.metadata["agents_with_connectors"] = {"a1": ["crm"]}
    out = run(vl.run_scenario(builder, "loan_check", {"name": "s", "input": {"amount": 1}}))
    assert out["warnings"] == ["Step 'assess' uses live connectors — they were not stubbed."]


# --------------------------------------------------------------------------- issue routing
def test_validation_issues_go_back_to_the_layer_that_made_them():
    assert issue_owners.owner_of("dataflow.unwired") == "data_flow"
    assert issue_owners.owner_of("tool.bad_arguments") == "data_flow"
    assert issue_owners.owner_of("condition.dangling_branch") == "step_topology"
    assert issue_owners.owner_of("condition.cannot_evaluate") == "data_flow"
    assert issue_owners.owner_of("human_review.no_reviewer") == "oversight_placement"
    assert issue_owners.owner_of("input.bad_field") == "input_schema"
    assert issue_owners.owner_of("workflow.bad_name") is None
    grouped = issue_owners.by_owner([{"code": "step.unreachable", "step_id": "x", "message": "never reached"},
                                     {"code": "workflow.bad_name", "message": "ignored"}])
    assert grouped == {"step_topology": ["[step.unreachable] step 'x': never reached"]}


# --------------------------------------------------------------------------- the builder
def _failing(name="Big"):
    return [{"name": name, "execution_id": "dryrun-1", "hard_problems": ["Step 'assess' failed: boom"],
             "expectation_misses": []}]


def test_a_builder_repair_is_put_to_the_user_and_can_be_declined(monkeypatch):
    from app.services import workflow_revision_service as revisions

    asked = []

    async def propose(client, name, instruction, **kw):
        return {"id": "rev-3", "summary": "Fix the prompt", "plan": {"items": [{"title": "Rewrite the prompt"}]}}

    def apply(*a):
        raise AssertionError("a declined repair was applied")

    async def confirm(fix_summary, fix_items, scenario_failures):
        asked.append((fix_summary, fix_items, scenario_failures))
        return False

    monkeypatch.setattr(revisions, "propose", propose)
    monkeypatch.setattr(revisions, "apply", apply)
    ctx = _ctx()
    ctx.metadata[vl.CONFIRM_REPAIR_KEY] = confirm
    out = run(vl.repair(ctx, "loan_check", "workflow_dry_run", 1, _failing()))
    assert out == {"applied": False, "declined": True}
    assert asked == [("Fix the prompt", [{"title": "Rewrite the prompt"}],
                      [{"name": "Big", "problems": ["Step 'assess' failed: boom"]}])]


def test_an_accepted_repair_is_applied(monkeypatch):
    from app.services import workflow_revision_service as revisions
    from app.services.workflow_engine import engine

    applied = []

    async def propose(client, name, instruction, **kw):
        return {"id": "rev-4", "summary": "Fixed", "code_fixes": [
            {"tool_id": "t-7", "tool_name": "score", "created": True, "version": 3}]}

    monkeypatch.setattr(revisions, "propose", propose)
    monkeypatch.setattr(revisions, "apply", lambda name, rid: applied.append(rid))
    monkeypatch.setattr(engine, "get_workflow", lambda name: _definition())
    ctx = _ctx()
    ctx.metadata[vl.CONFIRM_REPAIR_KEY] = lambda *a: True
    out = run(vl.repair(ctx, "loan_check", "workflow_dry_run", 1, _failing()))
    assert out["applied"] is True and out["revision_id"] == "rev-4" and applied == ["rev-4"]
    created = vl.plan_control.created(ctx)
    assert created[0]["kind"] == "activity" and created[0]["ref"] == "t-7" and created[0]["version"] == 3


def test_the_builders_verify_run_designs_runs_and_reports(scripted, monkeypatch):
    from app.runs import runners
    from app.runs.manager import LiveRun
    from app.services import agent_service
    from app.services.workflow_engine import engine

    monkeypatch.setattr(engine, "get_workflow", lambda name: _definition() if name == "loan_check" else None)

    async def get_agent(client, agent_id):
        return {"id": agent_id, "connectors": ["crm"]}

    monkeypatch.setattr(agent_service, "get_agent", get_agent)
    clean = [dict(SCENARIOS["scenarios"][0], expectations=SCENARIOS["scenarios"][0]["expectations"][:1]),
             SCENARIOS["scenarios"][1]]
    scripted["answers"].append({"scenarios": clean})
    live = LiveRun(id="r1", kind="workflow_verify")
    outcome = run(runners.workflow_verify(live, object(), "loan_check"))
    assert outcome.status == "completed", outcome.error
    assert outcome.result == {"workflow_name": "loan_check", "passed": True, "scenarios": 2,
                              "scenarios_passed": 2, "repairs_applied": 0}
    layers = [(e["data"]["name"], e["data"]["state"]) for e in live.events if e["event"] == "layer"]
    assert ("scenario_design", "completed") in layers and ("workflow_dry_run", "completed") in layers
    assert len(scripted["runs"]) == 2

    missing = run(runners.workflow_verify(LiveRun(id="r2", kind="workflow_verify"), object(), "nope"))
    assert missing.status == "failed" and "save it first" in missing.error
