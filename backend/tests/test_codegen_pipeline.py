"""The code-requirement pipeline R1–R8 (layers/codegen) with scripted decisions and a stub tool service. The model
and the tool service are fully scripted; no tool safety rules are on unless a test turns them on."""
from __future__ import annotations

import asyncio
import copy
import json

import pytest

from app.core import decision
from app.core.specs import CodeNeed, CodeRequirement
from app.layers.codegen import contracts, pipeline, preflight, smoke
from app.layers.codegen.layers import MAX_REAUTHORS
from app.safety import apply as safety
from app.safety import store as safety_store


def run(coro):
    return asyncio.run(coro)


TOOL_SPEC = {
    "name": "loan_payment", "description": "Monthly payment of an amortising loan.", "kind": "pure",
    "input_schema": {"type": "object", "properties": {
        "principal": {"type": "number", "description": "Amount borrowed"},
        "months": {"type": "integer", "description": "Term in months"}}, "required": ["principal", "months"]},
    "output_schema": {"type": "object", "properties": {"payment": {"type": "number"}}, "required": ["payment"]},
    "examples": [{"input": {"principal": 1200, "months": 12}, "output": {"payment": 100}}],
    "side_effects": "none",
}
CAPABILITY = {"id": "score", "name": "score_affordability", "purpose": "Score affordability",
              "inputs": ["income", "debts"], "outputs": ["ratio", "band"]}


def _activity_spec(outputs=("ratio", "band"), **extra):
    props = {"ratio": {"type": "number"}, "band": {"type": "string"}}
    props = {k: v for k, v in props.items() if k in outputs}
    examples = [{"input": {"income": 100, "debts": 25}, "output": {k: {"ratio": 0.25, "band": "B"}[k] for k in outputs}},
                {"input": {"income": 100, "debts": 50}, "output": {k: {"ratio": 0.5, "band": "C"}[k] for k in outputs}}]
    spec = {"name": "score_affordability", "description": "Debt-to-income ratio and its band.", "kind": "pure",
            "input_schema": {"type": "object", "properties": {"income": {"type": "number"}, "debts": {"type": "number"}},
                             "required": ["income", "debts"]},
            "output_schema": {"type": "object", "properties": props}, "examples": examples, "side_effects": "none"}
    spec.update(extra)
    return spec


def correct(name, args, version):
    """What correct code returns: the loan payment or the banded debt ratio, computed from the arguments."""
    if "principal" in args:
        return {"payment": args["principal"] / args["months"]}
    ratio = args["debts"] / args["income"]
    return {"ratio": ratio, "band": "B" if ratio <= 0.25 else "C"}


class Stub:
    """Scripted decide() answers per phase (a list is consumed in order; its last answer repeats) and a fake tool
    service recording what it was sent. ``behaviour(name, args, version)`` is what the built code returns."""

    def __init__(self):
        self.answers = {}
        self.asked = []
        self.catalogue = []
        self.builds = []
        self.sent = []
        self.behaviour = correct
        self.executed = []
        self.rejected = []

    async def decide(self, client, model, system, user, phase="decision", **kw):
        self.asked.append((phase, user))
        answer = self.answers.get(phase)
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise AssertionError(f"unexpected decision: {phase}")
        return json.dumps(answer)

    def phases(self):
        return [p for p, _ in self.asked]

    async def list_tools(self):
        return copy.deepcopy(self.catalogue)

    async def run_synthesis(self, request, on_event=None):
        self.sent.append(copy.deepcopy(request))
        build = self.builds.pop(0) if len(self.builds) > 1 else self.builds[0]
        return {"tool_name": request["name"], **build}

    async def execute_tool(self, name, args, version=None):
        self.executed.append((name, args, version))
        out = self.behaviour(name, args, version)
        return {"result": {"status": "success", "data": out}, "tool_name": name, "version": version}

    async def reject_tool(self, tool_id, reason=""):
        self.rejected.append((tool_id, reason))
        return {"message": "rejected"}


APPROVED = {"status": "approved", "tool_id": 5, "version": 1, "message": "Built, verified and approved"}


@pytest.fixture
def safety_rules(monkeypatch):
    """Tool safety rules as configured; none are on unless a test adds one."""
    rules = []
    monkeypatch.setattr(safety_store, "list_rules", lambda: copy.deepcopy(rules))
    return rules


@pytest.fixture
def stub(monkeypatch, safety_rules):
    from app.rules import store as rules_store
    from app.services import tool_registry
    from app.services.tool_resolver import tool_resolver

    s = Stub()

    async def refresh():
        return None

    monkeypatch.setattr(decision, "decide", s.decide)
    for name in ("list_tools", "run_synthesis", "execute_tool", "reject_tool"):
        monkeypatch.setattr(tool_resolver, name, getattr(s, name))
    monkeypatch.setattr(tool_registry, "refresh_dynamic_tools", refresh)
    monkeypatch.setattr(rules_store, "list_rules", lambda: [])
    monkeypatch.setattr(pipeline, "_default_client", lambda: object())
    return s


def _resolve(need, events=None):
    return run(pipeline.resolve_code_need(need, on_event=(events.append if events is not None else None)))


def _tool_need(**kw):
    return CodeNeed(purpose="tool", origin="explicit", intent="Work out a monthly loan payment", **kw)


def _activity_need(**kw):
    return CodeNeed(purpose="activity", origin="workflow", intent="Score affordability", capability=dict(CAPABILITY),
                    **kw)


# --------------------------------------------------------------------------- the full path
def test_an_explicit_tool_request_goes_through_every_layer(stub):
    stub.answers = {"need_normalise": {"name": "loan payment", "summary": "Monthly loan payment"},
                    "spec_author": TOOL_SPEC}
    stub.builds = [APPROVED]
    events = []
    res = _resolve(_tool_need(), events)
    assert res.status == "built" and res.usable and res.name == "loan_payment" and res.tool_id == 5
    assert stub.phases() == ["need_normalise", "spec_author"]
    assert stub.sent[0]["name"] == "loan_payment" and stub.sent[0]["purpose"] == "tool"
    assert stub.executed == [("loan_payment", {"principal": 1200, "months": 12}, 1)]
    stages = [e["stage"] for e in events]
    for stage in ("normalise", "policy_gate", "author", "submit", "smoke"):
        assert stage in stages, stage
    assert "No tool safety rules apply here" in next(e["message"] for e in events if e["stage"] == "policy_gate")


# --------------------------------------------------------------------------- screening and policy
RULE = {"id": "no_exfiltration", "title": "No exfiltration", "rule": "sends data to unknown hosts",
        "strictness": "standard", "enabled": True, "applies_to": ["screen_tool_build"]}


def test_the_screen_runs_when_the_rules_are_on_and_a_block_stops_before_authoring(stub, safety_rules):
    safety_rules.append(dict(RULE))
    stub.answers = {"need_normalise": {"name": "uploader"},
                    "policy_gate": {"violations": [{"rule": "no_exfiltration", "confidence": "high",
                                                    "why": "It posts files to a paste site."}]}}
    res = _resolve(_tool_need())
    assert res.status == "blocked" and res.reason == "policy"
    assert res.message == "Blocked by tool safety rule — No exfiltration: It posts files to a paste site."
    assert stub.phases() == ["need_normalise", "policy_gate"] and stub.sent == []


@pytest.mark.parametrize("strictness, confidence, blocked", [
    ("strict", "high", True), ("strict", "medium", True), ("strict", "low", False),
    ("standard", "high", True), ("standard", "medium", False), ("advise", "high", False),
])
def test_strictness_decides_what_blocks(strictness, confidence, blocked):
    rules = [{**RULE, "strictness": strictness}]
    out = safety.judge(rules, {"violations": [{"rule": "no_exfiltration", "confidence": confidence}]})
    assert out["blocked"] is blocked
    assert bool(out["warnings"]) is not blocked


def test_a_violation_of_an_unconfigured_rule_is_ignored():
    out = safety.judge([RULE], {"violations": [{"rule": "made_up_rule", "confidence": "high"}, "junk"]})
    assert out == {"blocked": False, "reason": "", "warnings": []}


def test_rules_apply_only_where_chosen(stub, safety_rules):
    safety_rules.append({**RULE, "applies_to": ["screen_activity_build"]})
    safety_rules.append({**RULE, "id": "off", "enabled": False, "applies_to": ["screen_tool_build"]})
    assert safety.screen_point("tool", "explicit") == "screen_tool_build"
    assert safety.screen_point("activity", "workflow") == "screen_activity_build"
    assert safety.screen_point("activity", "feedback") == "screen_rebuild"
    assert [r["id"] for r in safety_store.rules_for("screen_activity_build")] == ["no_exfiltration"]
    assert safety_store.rules_for("screen_tool_build") == []
    stub.answers = {"need_normalise": {"name": "loan payment"}, "spec_author": TOOL_SPEC}
    stub.builds = [APPROVED]
    assert _resolve(_tool_need()).status == "built" and "policy_gate" not in stub.phases()


def test_the_policy_gate_fails_closed_only_for_strict_rules(stub, safety_rules):
    safety_rules.append(dict(RULE))
    stub.answers = {"need_normalise": {"name": "loan payment"}, "policy_gate": RuntimeError("model down"),
                    "spec_author": TOOL_SPEC}
    stub.builds = [APPROVED]
    events = []
    assert _resolve(_tool_need(), events).status == "built"  # standard rules only: a warning
    assert any("could not be completed" in e["message"] for e in events if e["stage"] == "policy_gate")
    safety_rules[0]["strictness"] = "strict"
    stub.asked.clear()
    res = _resolve(_tool_need())
    assert res.status == "blocked" and res.reason == "policy_unavailable" and "spec_author" not in stub.phases()
    assert "strict rule(s) apply here (No exfiltration)" in res.message


# --------------------------------------------------------------------------- re-authoring
def test_an_activity_missing_a_capability_output_is_reauthored(stub):
    stub.answers = {"spec_author": [_activity_spec(outputs=("ratio",)), _activity_spec()]}
    stub.builds = [APPROVED]
    res = _resolve(_activity_need())
    assert res.status == "built" and stub.phases() == ["spec_author", "spec_author"]
    second = stub.asked[1][1]
    assert "## Your previous specification was rejected" in second
    assert "missing the capability outputs later steps will reference: band" in second
    assert len(stub.sent) == 1


def test_a_tool_service_rejection_is_reauthored(stub):
    stub.answers = {"spec_author": _activity_spec()}
    stub.builds = [{"status": "spec_invalid", "issues": ["example 2 contradicts example 1"]}, APPROVED]
    res = _resolve(_activity_need())
    assert res.status == "built" and len(stub.sent) == 2
    assert "example 2 contradicts example 1" in stub.asked[1][1]


def test_reauthoring_is_bounded(stub):
    stub.answers = {"spec_author": _activity_spec(outputs=("ratio",))}
    res = _resolve(_activity_need())
    assert res.status == "failed" and res.message.startswith("The specification could not be made implementable")
    assert stub.phases().count("spec_author") == MAX_REAUTHORS + 1 and stub.sent == []
    assert res.retry_requirement is None  # an unsound spec has nothing to retry from


# --------------------------------------------------------------------------- reuse
EXISTING = {"id": 9, "name": "affordability_ratio", "purpose": "activity", "status": "approved", "version": 2,
            "description": "Ratio of debts to income, banded.",
            "parameters": {"type": "object", "properties": {"income": {}, "debts": {}}},
            "output_schema": {"type": "object", "properties": {"ratio": {}, "band": {}}}}


def test_an_existing_activity_is_reused(stub):
    stub.catalogue = [dict(EXISTING)]
    stub.answers = {"reuse_resolution": {"action": "exists", "existing_name": "affordability_ratio",
                                         "reason": "It computes the same ratio."}}
    res = _resolve(_activity_need())
    assert res.status == "reused" and res.name == "affordability_ratio" and res.tool_id == 9 and res.version == 2
    assert stub.phases() == ["reuse_resolution"] and stub.sent == []


def test_tools_are_not_offered_as_activities(stub):
    stub.catalogue = [{**EXISTING, "purpose": "tool"}, {**EXISTING, "name": "draft_one", "status": "pending"}]
    stub.answers = {"spec_author": _activity_spec()}
    stub.builds = [APPROVED]
    assert _resolve(_activity_need()).status == "built"
    assert "reuse_resolution" not in stub.phases()


def test_resolve_many_does_not_claim_a_name_twice(stub):
    stub.answers = {"spec_author": _activity_spec()}
    stub.builds = [APPROVED]
    res = run(pipeline.resolve_code_needs([_activity_need(), _activity_need()], concurrency=1))
    assert [r.status for r in res] == ["built", "built"]
    assert [s["name"] for s in stub.sent] == ["score_affordability", "score_affordability_2"]


# --------------------------------------------------------------------------- runtime recovery
STORED = CodeRequirement.from_dict({**_activity_spec(), "name": "score_affordability", "purpose": "activity"})


def test_runtime_recovery_rebuilds_the_stored_requirement_verbatim(stub):
    stub.builds = [APPROVED]
    need = CodeNeed(purpose="activity", origin="runtime", intent="recover", requirement=copy.deepcopy(STORED))
    res = _resolve(need)
    assert res.status == "built" and stub.asked == []  # no re-authoring, no screening
    sent = stub.sent[0]
    assert sent["name"] == STORED.name and sent["examples"] == STORED.examples
    assert sent["output_schema"] == STORED.output_schema and sent["origin"] == "runtime"


def test_a_runtime_rebuild_that_comes_out_broken_is_rolled_back(stub):
    stub.builds = [APPROVED]
    stub.behaviour = lambda name, args, version: {"ratio": 9.9, "band": "Z"}
    need = CodeNeed(purpose="activity", origin="runtime", intent="recover", requirement=copy.deepcopy(STORED))
    res = _resolve(need)
    assert res.status == "failed" and res.rolled_back and stub.rejected[0][0] == 5
    assert res.retry_requirement is not None and res.retry_requirement.name == STORED.name


# --------------------------------------------------------------------------- checks
def test_preflight_fixes_types_and_rejects_inconsistent_examples():
    req = CodeRequirement.from_dict({**_activity_spec(), "name": "Score Affordability!",
                                     "input_schema": {"properties": {"income": {"type": "float"}}, "required": ["x"]},
                                     "examples": [{"input": {"income": "lots"}, "output": {"ratio": "high"}},
                                                  {"output": {}}]})
    preflight.normalise(req, taken_names=["score_affordability"])
    assert req.name == "score_affordability_2"
    assert req.input_schema == {"type": "object", "properties": {"income": {"type": "number"}}, "required": []}
    assert len(req.examples) == 1  # an example without an input object is dropped
    issues = preflight.check(req)
    assert any(i.startswith("example 1 input breaks input_schema") for i in issues)
    assert any(i.startswith("example 1 output breaks output_schema") for i in issues)
    http = CodeRequirement.from_dict({**_activity_spec(), "kind": "http"})
    preflight.normalise(http)
    assert "kind is 'http' but api_details does not name the API" in preflight.check(http)


def test_the_output_reference_contract_check_holds():
    dag = {"steps": [
        {"id": "score", "type": "activity", "config": {}},
        {"id": "decide", "type": "agent", "config": {"query_template": "Ratio {{step_score_output.ratio}}, band "
                                                     "{{ step_score_output.grade }} {{step_score_output.grade}}"}},
        {"id": "other", "type": "agent", "config": {"x": ["{{step_unknown_output.anything}}"]}},
    ]}
    issues = contracts.check_output_references(dag, {"score": {"properties": {"ratio": {}, "band": {}}}})
    assert len(issues) == 1
    assert issues[0]["code"] == "dataflow.unknown_output_field" and issues[0]["field"] == "grade"
    assert issues[0]["message"] == "Step 'decide' reads 'grade' from step 'score', whose activity returns only: ratio, band."


# --------------------------------------------------------------------------- smoke tests and roll-back
def test_a_broken_build_is_rolled_back_and_rebuilt(stub):
    stub.answers = {"spec_author": _activity_spec()}
    stub.builds = [APPROVED, {**APPROVED, "tool_id": 6, "version": 2}]
    stub.behaviour = lambda name, args, version: correct(name, args, version) if version == 2 else {"ratio": 0.3}
    res = _resolve(_activity_need())
    assert res.status == "built" and res.tool_id == 6
    assert stub.rejected == [(5, "built broken: failed its smoke test")]
    assert "The built code failed when executed" in stub.asked[1][1]


def test_a_build_that_stays_broken_fails_is_rolled_back_and_stays_retryable(stub):
    stub.answers = {"spec_author": _activity_spec()}
    stub.builds = [APPROVED]
    stub.behaviour = lambda name, args, version: {"ratio": 0.0, "band": "Z"}
    res = _resolve(_activity_need())
    assert res.status == "failed" and res.rolled_back
    assert len(stub.rejected) == MAX_REAUTHORS + 1
    assert res.retry_requirement is not None and res.retry_requirement.name == "score_affordability"
    assert res.message == "Built, but it failed when executed; the version was rolled back."


# --------------------------------------------------------------------------- outages and execution
def test_a_tool_service_outage_keeps_the_checked_requirement(stub):
    stub.answers = {"spec_author": _activity_spec()}
    stub.builds = [{"status": "error", "message": "Tool Service unreachable"}]
    res = _resolve(_activity_need())
    assert res.status == "failed" and res.message == "Tool Service unreachable"
    assert res.retry_requirement is not None and res.retry_requirement.examples == res.requirement.examples
    assert stub.executed == []


def test_only_pure_side_effect_free_code_is_executed(stub):
    pure = CodeRequirement.from_dict(_activity_spec())
    assert smoke.smoke_testable(pure)
    assert not smoke.smoke_testable(CodeRequirement.from_dict({**_activity_spec(), "kind": "http"}))
    assert not smoke.smoke_testable(CodeRequirement.from_dict({**_activity_spec(), "side_effects": "read-only"}))
    stub.answers = {"spec_author": {**TOOL_SPEC, "kind": "http", "api_details": "GET https://rates.example/api",
                                    "side_effects": "read-only"},
                    "need_normalise": {"name": "rates"}}
    stub.builds = [APPROVED]
    assert _resolve(_tool_need()).status == "built" and stub.executed == []
