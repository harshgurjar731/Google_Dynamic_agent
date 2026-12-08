"""Governance at run time: where oversight is placed, human review, reflection, and the checks on them. Reviews live
in a temporary database; model calls and Temporal signals are stubbed. A durable wait on a real Temporal worker is not
exercised here."""
from __future__ import annotations

import asyncio
import copy
import os
import tempfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.context import PipelineContext
from app.core.specs import CapabilitySpec, WorkflowSpec
from app.layers.workflow import governance_checks
from app.layers.workflow.oversight_layer import OversightPlacementLayer
from app.process import pipeline as process_pipeline
from app.services.workflow_engine import reviews, step_runners
from app.services.workflow_engine.execution_logs import CURRENT_EXECUTION
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep


def run(coro):
    return asyncio.run(coro)


async def _next(ctx):
    return ctx


# --------------------------------------------------------------------------- placement
def _arch(model="human_in_the_loop", applies="every_transaction", **oversight):
    return {"primary_type": "task", "patterns": ["tool_using_react"], "action_authority": "recommend",
            "reversibility": "reversible", "sub_agents": [],
            "oversight": {"model": model, "applies_to": applies, "reviewer_role": "underwriter",
                          "approval_sla": "4 hours", **oversight}}


def _agent(sid, next_steps, group=None):
    return {"id": sid, "type": "agent", "name": sid.title(), "next_steps": list(next_steps), "parallel_group": group,
            "config": {"agent_id": f"ag-{sid}"}}


def _placement_ctx(arch, steps=None, extra_caps=()):
    steps = steps or [_agent("intake", ["assess"]), _agent("assess", ["notify"]), _agent("notify", [])]
    caps = [CapabilitySpec(id="intake", name="Intake", kind="agent", archetype=_arch(model="not_applicable")),
            CapabilitySpec(id="assess", name="Assess", kind="agent", archetype=arch),
            CapabilitySpec(id="notify", name="Notify", kind="agent")] + list(extra_caps)
    ctx = PipelineContext(query="Assess claims", client=None)
    ctx.workflow_spec = WorkflowSpec(goal="Assess claims", workflow_name="claims", capabilities=caps,
                                     topology={"entry_step": steps[0]["id"], "steps": steps})
    return ctx


def _place(ctx):
    run(OversightPlacementLayer().process(ctx, _next))
    return {s["id"]: s for s in ctx.workflow_spec.topology["steps"]}


def test_every_transaction_review_follows_the_agent_and_steps_are_stamped():
    ctx = _placement_ctx(_arch())
    steps = _place(ctx)
    review = steps["review_assess"]
    assert steps["assess"]["next_steps"] == ["review_assess"] and review["next_steps"] == ["notify"]
    assert review["type"] == "human_review"
    assert review["config"] == {**review["config"], "review_of": "assess", "reviewer_role": "underwriter",
                                "sla_seconds": 14400, "on_timeout": "fail", "workflow_name": "claims",
                                "oversight": True}
    assert steps["assess"]["config"]["archetype"]["oversight"]["model"] == "human_in_the_loop"
    assert steps["intake"]["config"]["archetype"]["primary_type"] == "task"
    assert "archetype" not in steps["notify"]["config"]  # no archetype was decided for it
    assert ctx.layer_summary("oversight_placement") == "1 review(s)/gate(s) placed, 2 agent step(s) stamped."
    again = _place(ctx)  # a rewound re-run does not place a second review
    assert sorted(again) == sorted(steps)


def test_exceptions_only_review_gates_on_the_agents_flag():
    steps = _place(_placement_ctx(_arch(applies="exceptions_only")))
    gate = steps["gate_assess"]
    assert steps["assess"]["next_steps"] == ["gate_assess"] and gate["type"] == "condition"
    assert gate["config"]["expression"] == "{{step_assess_output.needs_review}} == True"
    assert gate["config"]["true_step"] == gate["config"]["fallback_step"] == "review_assess"
    assert gate["config"]["false_step"] == "notify"
    assert steps["review_assess"]["next_steps"] == ["notify"]


def test_a_threshold_gate_and_its_fall_back_to_every_case():
    steps = _place(_placement_ctx(_arch(applies="threshold_based", threshold="claim_amount > 5000")))
    assert steps["gate_assess"]["config"]["expression"] == "{{step_assess_output.claim_amount}} > 5000"
    ctx = _placement_ctx(_arch(applies="threshold_based", threshold="when the claim looks large"))
    steps = _place(ctx)
    assert "gate_assess" not in steps and steps["assess"]["next_steps"] == ["review_assess"]
    placed = next(e.data for e in ctx.events if e.event == "oversight")["placed"]
    assert placed[0]["kind"] == "note" and "every result is reviewed" in placed[0]["message"]


def test_sample_and_on_the_loop_modes():
    steps = _place(_placement_ctx(_arch(applies="sample", sample_rate=0.25)))
    assert steps["review_assess"]["config"]["sample_rate"] == 0.25
    steps = _place(_placement_ctx(_arch(model="human_on_the_loop")))
    assert "review_assess" not in steps and steps["assess"]["next_steps"] == ["notify"]
    assert steps["assess"]["config"]["archetype"]["oversight"]["model"] == "human_on_the_loop"


def test_review_goes_after_a_whole_parallel_group():
    steps = [_agent("intake", ["assess", "check"]), _agent("assess", ["notify"], group="g1"),
             _agent("check", ["notify"], group="g1"), _agent("notify", [])]
    placed = _place(_placement_ctx(_arch(), steps=steps,
                                   extra_caps=[CapabilitySpec(id="check", name="Check", kind="agent")]))
    assert placed["assess"]["next_steps"] == placed["check"]["next_steps"] == ["review_assess"]
    assert placed["review_assess"]["next_steps"] == ["notify"]
    assert placed["review_assess"]["parallel_group"] is None


def test_a_connector_that_needs_approval_gets_a_review_in_front_of_it():
    steps = [_agent("assess", ["pay"]),
             {"id": "pay", "type": "connector", "name": "Pay", "next_steps": [], "parallel_group": None,
              "config": {"connector_name": "Payments API", "operation": "create_payment"}}]
    ctx = _placement_ctx(_arch(model="not_applicable"), steps=steps)
    ctx.metadata[process_pipeline.CONTEXT_KEY] = {
        "enabled": True, "documents": [{"id": 1}],
        "integrations": {"connectors": [{"name": "Payments API", "requires_approval": True}]}}
    placed = _place(ctx)
    assert placed["assess"]["next_steps"] == ["review_pay"] and placed["review_pay"]["next_steps"] == ["pay"]
    assert placed["review_pay"]["name"] == "Approve before Payments API"
    assert sorted(_place(ctx)) == sorted(placed)  # an approval is placed once


# --------------------------------------------------------------------------- the review step
@pytest.fixture
def review_db(monkeypatch):
    path = os.path.join(tempfile.mkdtemp(prefix="reviews_"), "r.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    reviews.HumanReview.__table__.create(bind=engine)
    monkeypatch.setattr(reviews, "SessionLocal", sessionmaker(autocommit=False, autoflush=False, bind=engine))
    token = CURRENT_EXECUTION.set("ex-1")
    yield engine
    CURRENT_EXECUTION.reset(token)
    engine.dispose()


def _review_step(**cfg):
    return WorkflowStep(id="review_assess", type="human_review",
                        config={"review_of": "assess", "title": "Review Assess", "reviewer_role": "underwriter",
                                "editable_fields": ["claim_amount"], **cfg})


VARIABLES = {"step_assess_output": {"claim_amount": 900, "decision": "pay"}, "step_intake_output": {"x": 1}}


async def _decided(step, decision, **kw):
    task = asyncio.create_task(step_runners.run_human_review_step(step, dict(VARIABLES)))
    for _ in range(300):
        rows = reviews.list_reviews(execution_id="ex-1")
        if rows:
            break
        await asyncio.sleep(0.01)
    assert rows and rows[0]["payload"] == VARIABLES["step_assess_output"]
    await reviews.decide(rows[0]["id"], decision, **kw)
    return await task


def test_approve_continues(review_db):
    result = run(_decided(_review_step(), "approve", comment="fine", decided_by="ana"))
    assert result.status == "completed"
    assert result.output["review"] == {**result.output["review"], "decision": "approved", "comment": "fine",
                                       "decided_by": "ana"}


def test_edit_continues_with_the_corrections(review_db):
    result = run(_decided(_review_step(), "edit", edits={"claim_amount": 750}))
    assert result.status == "completed"
    assert result.output["review"]["decision"] == "corrected" and result.output["claim_amount"] == 750


def test_reject_stops_the_workflow(review_db):
    result = run(_decided(_review_step(), "reject", comment="Looks fraudulent"))
    assert result.status == "failed" and result.error == "Rejected by the reviewer: Looks fraudulent"


def test_a_timeout_fails_or_approves_as_configured(review_db):
    failed = run(step_runners.run_human_review_step(_review_step(sla_seconds=1), dict(VARIABLES)))
    assert failed.status == "failed" and failed.error == "No review decision within 1s."
    assert reviews.list_reviews(status="timed_out")[0]["comment"] == "No decision within the SLA."
    approved = run(step_runners.run_human_review_step(_review_step(sla_seconds=1, on_timeout="approve"),
                                                      dict(VARIABLES)))
    assert approved.status == "completed" and approved.output["review"]["comment"] == "approved on timeout"


def test_sampling_skips_most_runs(review_db, monkeypatch):
    monkeypatch.setattr(step_runners.random, "random", lambda: 0.6)
    result = run(step_runners.run_human_review_step(_review_step(sample_rate=0.25), dict(VARIABLES)))
    assert result.output == {"review": {"decision": "not_sampled"}} and reviews.list_reviews() == []
    monkeypatch.setattr(step_runners.random, "random", lambda: 0.1)
    result = run(_decided(_review_step(sample_rate=0.25), "approve"))
    assert result.output["review"]["decision"] == "approved"


def test_a_review_needs_a_running_execution(review_db):
    token = CURRENT_EXECUTION.set(None)
    try:
        result = run(step_runners.run_human_review_step(_review_step(), {}))
    finally:
        CURRENT_EXECUTION.reset(token)
    assert result.status == "failed" and "needs a running execution" in result.error


# --------------------------------------------------------------------------- decisions and routes
def test_decisions_are_checked(review_db, monkeypatch):
    row = reviews.open_review("ex-1", "review_assess", payload={"a": 1}, editable=["claim_amount"])
    assert reviews.open_review("ex-1", "review_assess")["id"] == row["id"]  # one pending review per step
    with pytest.raises(ValueError, match="Unknown decision"):
        run(reviews.decide(row["id"], "maybe"))
    with pytest.raises(ValueError, match="may not be edited: decision"):
        run(reviews.decide(row["id"], "edit", edits={"decision": "pay"}))
    with pytest.raises(LookupError):
        run(reviews.decide(999, "approve"))
    run(reviews.decide(row["id"], "approve"))
    with pytest.raises(PermissionError, match="already approved"):
        run(reviews.decide(row["id"], "reject"))
    with pytest.raises(ValueError, match="Unknown review engine"):
        reviews.open_review("ex-1", "s", engine="cloud")

    sent = []

    async def send_signal(execution_id, name, payload):
        sent.append((execution_id, name, payload))
        return {"sent": True}

    from app.services.workflow_engine import executions

    monkeypatch.setattr(executions, "send_signal", send_signal)
    durable = reviews.open_review("wf-9", "review_pay", engine="temporal")
    out = run(reviews.decide(durable["id"], "edit", comment="lower", edits={"amount": 10}, decided_by="ana"))
    assert out["signal"] == {"sent": True}
    assert sent == [("wf-9", "review_decision", {"step_id": "review_pay", "decision": "edit", "comment": "lower",
                                                 "edits": {"amount": 10}, "decided_by": "ana"})]
    watched = reviews.open_review("wf-9", "monitor_assess", engine="monitor")
    assert "signal" not in run(reviews.decide(watched["id"], "approve")) and len(sent) == 1


def test_the_review_routes(review_db):
    from fastapi.testclient import TestClient

    from app.main import app

    row = reviews.open_review("ex-7", "review_assess", payload={"claim_amount": 900}, title="Review Assess")
    client = TestClient(app)  # no lifespan
    listed = client.get("/api/reviews", params={"execution_id": "ex-7"}).json()
    assert listed["count"] == 1 and listed["reviews"][0]["title"] == "Review Assess"
    assert client.get(f"/api/reviews/{row['id']}").json()["payload"] == {"claim_amount": 900}
    assert client.get("/api/reviews/999").status_code == 404
    url = f"/api/reviews/{row['id']}/decision"
    assert client.post(url, json={"decision": "perhaps"}).status_code == 400
    assert client.post(url, json={"decision": "approve", "decided_by": "ana"}).json()["status"] == "approved"
    assert client.post(url, json={"decision": "reject"}).status_code == 409
    assert client.post("/api/reviews/999/decision", json={"decision": "approve"}).status_code == 404


# --------------------------------------------------------------------------- reflection
def test_reflection_passes_or_revises(monkeypatch):
    verdicts = []

    async def decide_json(client, model, system, user):
        return verdicts.pop(0)

    monkeypatch.setattr(step_runners, "_decide_json", decide_json)
    verdicts[:] = [{"verdict": "pass"}]
    out = run(step_runners.reflect(None, "assess", "Assess", "Pay 900", ["Cite the policy"]))
    assert out == {"verdict": "pass", "passes": 1, "answer": "Pay 900", "issues": []}
    verdicts[:] = [{"verdict": "revise", "revised": "Pay 750 (policy 4.2)", "issues": ["no citation"]},
                   {"verdict": "pass"}]
    out = run(step_runners.reflect(None, "assess", "Assess", "Pay 900", max_passes=2))
    assert out["answer"] == "Pay 750 (policy 4.2)" and out["revised"] is True and out["passes"] == 2

    async def broken(*a):
        raise RuntimeError("model down")

    monkeypatch.setattr(step_runners, "_decide_json", broken)
    out = run(step_runners.reflect(None, "assess", "Assess", "Pay 900"))
    assert out == {"verdict": "skipped", "answer": "Pay 900", "error": "model down"}


# --------------------------------------------------------------------------- validation and governance
def test_a_human_review_inside_a_parallel_group_is_invalid():
    from app.services.workflow_engine.validation import validate_workflow

    definition = WorkflowDefinition(name="claims", entry_step="assess", steps=[
        WorkflowStep(id="assess", type="agent", config={"agent_id": "a"}, next_steps=["review", "check"]),
        WorkflowStep(id="review", type="human_review", parallel_group="g", config={"review_of": "assess"}),
        WorkflowStep(id="check", type="agent", parallel_group="g", config={"agent_id": "b"}),
    ])
    codes = [i.code for i in validate_workflow(definition).issues if i.severity == "error"]
    assert "human_review.parallel" in codes


def _gov_spec(**arch):
    full = {"primary_type": "task", "patterns": [], "action_authority": "transact", "reversibility": "irreversible",
            "oversight": {"model": "human_in_the_loop"}, **arch}
    return WorkflowSpec(goal="g", capabilities=[CapabilitySpec(id="pay", name="Pay", kind="agent", archetype=full)])


def _gov_definition(reviewed):
    steps = [{"id": "pay", "type": "agent", "next_steps": ["review_pay"] if reviewed else ["done"],
              "config": {"archetype": {"primary_type": "task", "patterns": []}}},
             {"id": "done", "type": "agent", "next_steps": [], "config": {}}]
    if reviewed:
        steps.append({"id": "review_pay", "type": "human_review", "next_steps": ["done"],
                      "config": {"review_of": "pay"}})
    return {"steps": steps}


def test_governance_requires_review_for_hitl_and_risky_actions():
    issues = governance_checks.governance_issues(_gov_spec(), _gov_definition(reviewed=False))
    assert [i["code"] for i in issues] == ["governance.unchecked_action", "governance.missing_review"]
    assert all(i["severity"] == "error" and i["step_id"] == "pay" for i in issues)
    assert governance_checks.governance_issues(_gov_spec(), _gov_definition(reviewed=True)) == []
    reflective = _gov_definition(reviewed=False)
    reflective["steps"][0]["config"]["archetype"]["patterns"] = ["reflective"]
    issues = governance_checks.governance_issues(_gov_spec(oversight={"model": "not_applicable"}), reflective)
    assert issues == []  # checks its own output; no person required


def test_guidance_compliance():
    must = {"id": 5, "strength": "must", "title": "Reflect before paying",
            "effect": {"archetype.patterns.add": ["reflective"], "archetype.primary_type": "task"}}
    (issue,) = governance_checks.guidance_compliance(_gov_spec(), [must])
    assert issue["code"] == "guidance.not_followed" and issue["severity"] == "error"
    assert "lacks reflective" in issue["message"]
    (deliberate,) = governance_checks.guidance_compliance(_gov_spec(source="document"), [must])
    assert deliberate["severity"] == "warning" and "overrode it deliberately" in deliberate["message"]
    assert governance_checks.guidance_compliance(_gov_spec(), [{**must, "strength": "should"}]) == []
    unknown = {**must, "conditions": [{"attribute": "x", "op": "eq", "value": 1}], "applies": "unknown"}
    assert governance_checks.guidance_compliance(_gov_spec(), [unknown]) == []
    assert governance_checks.guidance_compliance(_gov_spec(patterns=["reflective"]), [must]) == []


# --------------------------------------------------------------------------- durable wait
def test_the_compiled_workflow_waits_for_reviews_durably():
    from app.services.temporal_workflows_compiler import compile_workflow_to_python

    definition = WorkflowDefinition(name="claims", entry_step="assess", steps=[
        WorkflowStep(id="assess", type="agent", config={"agent_id": "a", "query_template": "Assess"},
                     next_steps=["review_assess"]),
        WorkflowStep(id="review_assess", type="human_review", next_steps=[],
                     config={"review_of": "assess", "sla_seconds": 600, "on_timeout": "approve"}),
    ])
    source = compile_workflow_to_python(copy.deepcopy(definition))
    compile(source, "claims_workflow.py", "exec")  # valid Python
    assert "await workflow.wait_condition(lambda: 'review_assess' in self._reviews, timeout=timedelta(seconds=sla))" \
        in source
    assert "def review_decision(self, payload: dict) -> None:" in source
    assert "async def decide_review(self, payload: dict) -> dict:" in source
    assert "sla = int(opened.get('sla_seconds') or 600)" in source
    assert "if decision in ('reject', 'rejected', 'timed_out'):" in source
