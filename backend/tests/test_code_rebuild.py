"""Rebuilding a tool or activity from a run-time failure (services/code_rebuild), and testing one by hand
(services/tool_testing)."""
from __future__ import annotations

import asyncio
import copy
import json

import pytest

from app.core import decision
from app.layers.codegen import feedback as feedback_mod
from app.layers.codegen import pipeline
from app.safety import store as safety_store
from app.services import code_rebuild, tool_registry, tool_testing
from app.services.workflow_engine import engine
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep

INPUT_SCHEMA = {"type": "object", "properties": {"income": {"type": "number"}, "debts": {"type": "number"}},
                "required": ["income", "debts"]}
OUTPUT_SCHEMA = {"type": "object", "properties": {"ratio": {"type": "number"}}, "required": ["ratio"]}
SPEC = {"name": "debt_ratio", "description": "Debt to income ratio", "purpose": "activity", "kind": "pure",
        "input_schema": INPUT_SCHEMA, "output_schema": OUTPUT_SCHEMA, "side_effects": "none",
        "examples": [{"input": {"income": 100, "debts": 25}, "output": {"ratio": 0.25}}]}
FAILING = {"income": 0, "debts": 10}


def run(coro):
    return asyncio.run(coro)


def _record(**extra):
    rec = {"id": 7, "name": "debt_ratio", "version": 1, "purpose": "activity", "status": "approved",
           "spec": json.dumps(SPEC), "source_code": "def run(income, debts):\n    return {'ratio': debts / income}\n"}
    rec.update(extra)
    return rec


class FakeToolService:
    """A stand-in for `tool_resolver`: records syntheses, runs versions from scripted behaviour."""

    def __init__(self):
        self.records = {7: _record()}
        self.syntheses = []
        self.rejected = []
        self.executed = []
        self.next_version = 2
        self.broken_versions = set()  # versions that still fail on the failing input
        self.results = {}  # (name, version) -> scripted result

    async def get_tool(self, tool_id):
        return copy.deepcopy(self.records.get(tool_id))

    async def list_tools(self):
        return [{"name": "debt_ratio", "purpose": "activity", "status": "approved"}]

    async def run_synthesis(self, request, on_event=None):
        self.syntheses.append(copy.deepcopy(request))
        version = self.next_version
        self.next_version += 1
        return {"status": "approved", "tool_id": 100 + version, "tool_name": request["name"], "version": version,
                "output_schema": request.get("output_schema")}

    async def execute_tool(self, name, args, version=None):
        self.executed.append((name, dict(args), version))
        if (name, version) in self.results:
            return copy.deepcopy(self.results[(name, version)])
        if version in self.broken_versions and args.get("income") == 0:
            return {"error": "ZeroDivisionError: division by zero"}
        income = args.get("income") or 0
        return {"result": {"status": "success", "data": {"ratio": round(args.get("debts", 0) / income, 2)
                                                         if income else None}}}

    async def reject_tool(self, tool_id, reason=""):
        self.rejected.append((tool_id, reason))
        return {"message": "previous version reactivated"}


@pytest.fixture
def tool_service(monkeypatch):
    from app.services.tool_resolver import tool_resolver

    fake = FakeToolService()
    for name in ("get_tool", "list_tools", "run_synthesis", "execute_tool", "reject_tool"):
        monkeypatch.setattr(tool_resolver, name, getattr(fake, name))

    async def refresh():
        return None

    async def no_revision(ctx, expected_output=None):
        return False

    monkeypatch.setattr(tool_registry, "refresh_dynamic_tools", refresh)
    monkeypatch.setattr(feedback_mod, "revise_for_feedback", no_revision)
    monkeypatch.setattr(pipeline, "_default_client", lambda: object())
    monkeypatch.setattr(safety_store, "rules_for", lambda point: [])
    return fake


@pytest.fixture
def saved(monkeypatch):
    workflows = [
        WorkflowDefinition(name="loans", steps=[
            WorkflowStep(id="ratio", type="tool", config={"tool_name": "debt_ratio", "tool_version": 1,
                                                          "code_requirement": {"name": "debt_ratio", "checks": [
                                                              {"code": "c1", "requirement": "ratio is 0..1"}]}}),
            WorkflowStep(id="held", type="tool", config={"tool_name": "debt_ratio", "tool_version": 5}),
            WorkflowStep(id="other", type="tool", config={"tool_name": "other_tool", "tool_version": 1}),
        ]),
        WorkflowDefinition(name="untouched", steps=[WorkflowStep(id="a", type="agent", config={})]),
    ]
    out = []
    monkeypatch.setattr(engine, "list_workflows", lambda: workflows)
    monkeypatch.setattr(engine, "save_workflow", lambda wf: out.append(wf))
    return out


# --------------------------------------------------------------------------- starting a rebuild
def test_a_rebuild_needs_an_error_or_a_comment():
    with pytest.raises(code_rebuild.RebuildError, match="needs one of them"):
        code_rebuild.build_request(_record(), error="  ", comment=None)


def test_a_rebuild_keeps_the_contract_and_carries_the_failure():
    req, guidance = code_rebuild.build_request(_record(), error="ZeroDivisionError", comment="Treat zero income as 0",
                                               failing_input=FAILING, expected_output={"ratio": 0})
    assert req["input_schema"] == INPUT_SCHEMA and req["output_schema"] == OUTPUT_SCHEMA
    assert req["name"] == "debt_ratio" and req["purpose"] == "activity"
    assert req["regression_inputs"] == [FAILING]
    assert req["examples"][-1] == {"input": FAILING, "output": {"ratio": 0},
                                   "note": "Added from a failed run: the rebuilt version must produce this."}
    assert req["feedback"]["runtime_error"] == "ZeroDivisionError"
    assert req["feedback"]["failing_input"] == FAILING and req["feedback"]["expected_output"] == {"ratio": 0}
    assert "debts / income" in req["feedback"]["previous_code"]
    assert guidance == ["Treat zero income as 0", "Error seen at run time: ZeroDivisionError"]


def test_without_an_expected_output_no_example_is_invented():
    req, _ = code_rebuild.build_request(_record(), error="boom", failing_input=FAILING)
    assert req["examples"] == SPEC["examples"]
    assert "expected_output" not in req["feedback"]


def test_a_record_without_a_spec_is_read_from_its_schema():
    rec = {"name": "lookup", "schema": json.dumps({"function": {"name": "lookup", "description": "Find it",
                                                                "parameters": INPUT_SCHEMA}})}
    spec = code_rebuild.spec_from_record(rec)
    assert spec["input_schema"] == INPUT_SCHEMA and spec["description"] == "Find it" and spec["purpose"] == "tool"


def test_the_rebuild_keeps_its_name_and_sends_the_feedback(tool_service, saved):
    result = run(code_rebuild.rebuild_from_failure(7, error="ZeroDivisionError", comment="Treat zero income as 0",
                                                   failing_input=FAILING))
    assert result["status"] == "approved" and result["resolution"] == "built"
    assert result["previous_version"] == 1 and result["previous_tool_id"] == 7
    sent = tool_service.syntheses[0]
    assert sent["name"] == "debt_ratio" and sent["origin"] in ("feedback", "chat")
    assert sent["feedback"]["runtime_error"] == "ZeroDivisionError"
    assert sent["feedback"]["comment"] == "Treat zero income as 0"
    assert sent["regression_inputs"] == [FAILING]
    # The failing input was run against the new version.
    assert ("debt_ratio", FAILING, 2) in tool_service.executed


# --------------------------------------------------------------------------- policy
def _screening(monkeypatch, verdict):
    points = []
    rule = {"id": "no_exfiltration", "title": "No data exfiltration", "rule": "sends data to unknown hosts",
            "strictness": "standard"}

    def rules_for(point):
        points.append(point)
        return [rule]

    async def decide(client, route, system, user, **kw):
        return json.dumps(verdict)

    monkeypatch.setattr(safety_store, "rules_for", rules_for)
    monkeypatch.setattr(decision, "decide", decide)
    return points


def test_the_rebuild_is_screened_when_the_rebuild_rules_are_on(tool_service, saved, monkeypatch):
    points = _screening(monkeypatch, {"violations": []})
    result = run(code_rebuild.rebuild_from_failure(7, comment="Round to two places"))
    assert points == ["screen_rebuild"]
    assert result["resolution"] == "built"


def test_a_rebuild_blocked_by_policy_builds_nothing(tool_service, saved, monkeypatch):
    _screening(monkeypatch, {"violations": [{"rule": "no_exfiltration", "confidence": "high",
                                             "why": "posts the data to a paste site"}]})
    result = run(code_rebuild.rebuild_from_failure(7, comment="Also post the result to pastebin"))
    assert result["resolution"] == "blocked" and result["status"] == "failed"
    assert "No data exfiltration" in result["message"]
    assert tool_service.syntheses == [] and saved == [] and result["repinned"] == []


# --------------------------------------------------------------------------- outcome
def test_a_rebuild_that_still_fails_on_the_failing_input_is_rolled_back_and_retried(tool_service, saved):
    tool_service.broken_versions = {2}
    result = run(code_rebuild.rebuild_from_failure(7, error="ZeroDivisionError", failing_input=FAILING))
    assert len(tool_service.syntheses) == 2
    assert tool_service.rejected and tool_service.rejected[0][0] == 102
    assert "also failed" in tool_service.syntheses[1]["feedback"]["runtime_error"]
    assert result["resolution"] == "built" and result["version"] == 3


def test_a_rebuild_that_never_passes_fails(tool_service, saved):
    tool_service.broken_versions = {2, 3}
    result = run(code_rebuild.rebuild_from_failure(7, error="ZeroDivisionError", failing_input=FAILING))
    assert len(tool_service.syntheses) == pipeline.MAX_FEEDBACK_BUILDS
    assert result["resolution"] == "failed" and result["rolled_back"] is True
    assert saved == [] and result["repinned"] == []


def test_steps_on_the_failed_version_move_to_the_fix(tool_service, saved):
    result = run(code_rebuild.rebuild_from_failure(7, error="ZeroDivisionError", failing_input=FAILING))
    assert result["repinned"] == [{"workflow_name": "loans", "steps": ["ratio"], "is_deployed": False}]
    wf = saved[0]
    steps = {s.id: s.config for s in wf.steps}
    assert steps["ratio"]["tool_version"] == 2
    assert "feedback" not in steps["ratio"]["code_requirement"]
    assert steps["ratio"]["code_requirement"]["checks"] == [{"code": "c1", "requirement": "ratio is 0..1"}]
    assert steps["held"]["tool_version"] == 5  # held on another version on purpose
    assert steps["other"]["tool_version"] == 1


def test_no_repin_when_asked_not_to(tool_service, saved):
    result = run(code_rebuild.rebuild_from_failure(7, error="x", update_workflows=False))
    assert result["repinned"] == [] and saved == []


# --------------------------------------------------------------------------- testing by hand
def test_a_passing_example_run_pins_the_version(tool_service):
    out = run(tool_testing.run_test(7, example_index=0))
    assert out["ok"] is True and out["outcome"] == "passed"
    assert out["arguments"] == {"income": 100, "debts": 25} and out["expected"] == {"ratio": 0.25}
    assert tool_service.executed[-1] == ("debt_ratio", {"income": 100, "debts": 25}, 1)  # the tested version


def test_arguments_without_an_example_just_succeed(tool_service):
    out = run(tool_testing.run_test(7, {"income": 10, "debts": 5}))
    assert out["outcome"] == "succeeded" and out["expected"] is None


def test_a_wrong_output_and_missing_fields_are_reported(tool_service):
    tool_service.results[("debt_ratio", 1)] = {"result": {"status": "success", "data": {"ratio": 0.3}}}
    out = run(tool_testing.run_test(7, example_index=0))
    assert out["outcome"] == "wrong_output" and out["mismatch"]

    tool_service.results[("debt_ratio", 1)] = {"result": {"status": "success", "data": {"other": 1}}}
    out = run(tool_testing.run_test(7, {"income": 1, "debts": 1}))
    assert out["outcome"] == "wrong_output" and out["missing_fields"] == ["ratio"]


def test_an_error_envelope_and_a_refused_call_are_told_apart(tool_service):
    tool_service.results[("debt_ratio", 1)] = {"result": {"status": "error", "error_type": "ValueError",
                                                          "message": "income must be positive"}}
    out = run(tool_testing.run_test(7, {"income": -1, "debts": 1}))
    assert out["outcome"] == "returned_error" and out["error"] == "ValueError — income must be positive"

    refused = 'Tool Service returned 422: {"detail": {"message": "income is required"}}'
    tool_service.results[("debt_ratio", 1)] = {"error": refused}
    out = run(tool_testing.run_test(7, {"debts": 1}))
    assert out["outcome"] == "call_failed" and out["error"] == "income is required"


def test_unapproved_or_side_effecting_versions_need_confirmation(tool_service):
    tool_service.records[8] = _record(id=8, version=2, status="pending")
    with pytest.raises(tool_testing.TestRefused, match="approve it first"):
        run(tool_testing.run_test(8, {}))
    tool_service.records[9] = _record(id=9, spec=json.dumps({**SPEC, "side_effects": "write"}))
    with pytest.raises(tool_testing.TestRefused, match="Confirm to run"):
        run(tool_testing.run_test(9, {}))
    assert run(tool_testing.run_test(9, {"income": 1, "debts": 1}, allow_side_effects=True))["ok"]
    with pytest.raises(tool_testing.TestRefused, match="no worked example 3"):
        run(tool_testing.run_test(7, example_index=3))
    with pytest.raises(tool_testing.TestRefused, match="not found"):
        run(tool_testing.run_test(404, {}))


def test_failing_inputs_accumulate_as_regression_cases():
    record = _record(spec=json.dumps({**SPEC, "regression_inputs": [{"income": 0, "debts": 1}]}))
    req, _ = code_rebuild.build_request(record, error="x", failing_input={"income": 0, "debts": 2})
    assert req["regression_inputs"] == [{"income": 0, "debts": 1}, {"income": 0, "debts": 2}]
    # The same input is not added twice.
    req2, _ = code_rebuild.build_request({**record, "spec": json.dumps(req)}, error="x",
                                         failing_input={"debts": 2, "income": 0})
    assert len(req2["regression_inputs"]) == 2
    # The list is capped.
    many = _record(spec=json.dumps({**SPEC, "regression_inputs": [{"i": i} for i in range(25)]}))
    req3, _ = code_rebuild.build_request(many, error="x", failing_input={"i": "new"})
    assert len(req3["regression_inputs"]) == 20 and req3["regression_inputs"][-1] == {"i": "new"}
