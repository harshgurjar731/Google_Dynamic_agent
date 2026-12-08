"""Planning stops and asks when something cannot be built, and the user drives testing, accepting and rolling back the
built workflow (layers/workflow/plan_control). codegen, tool_resolver, engine and plan_test are stubbed. The
default-on-timeout test depends on a short timeout."""
from __future__ import annotations

import asyncio

import pytest

import app.layers.codegen as codegen
from app.config import settings
from app.core.context import PipelineContext
from app.core.specs import AgentSpec, CapabilitySpec, CodeNeed, CodeRequirement, CodeResolution, WorkflowSpec
from app.layers.codegen.profiles import PROFILES
from app.layers.workflow import finalize_layers as fl
from app.layers.workflow import plan_control
from app.layers.workflow import tool_gap_layer as tg
from app.layers.workflow.provisioning_layer import _add_guidance
from app.runs.manager import LiveRun
from app.services.workflow_engine import engine, plan_test
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep


def run(coro):
    return asyncio.run(coro)


async def _next(ctx):
    ctx.metadata["next_called"] = True
    return ctx


class FakeRun:
    """An event sink that answers questions from a script: each entry is a choice or (choice, message)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []
        self.events = []

    def put_nowait(self, event):
        self.events.append(event)

    async def ask(self, kind, question, options, default):
        self.asked.append({"kind": kind, "options": list(options), "default": default, **question})
        if not self.answers:
            return {"choice": default, "by": "default"}
        answer = self.answers.pop(0)
        if isinstance(answer, tuple):
            return {"choice": answer[0], "by": "user", "data": {"message": answer[1]}}
        return {"choice": answer, "by": "user"}


# --------------------------------------------------------------------------- LiveRun questions
def test_a_live_run_waits_for_the_answer_and_carries_the_message():
    async def scenario():
        live = LiveRun(id="r1", kind="workflow")
        ctx = PipelineContext(query="q", event_queue=live)
        asking = asyncio.ensure_future(plan_control.ask_user_with_message(
            ctx, "build_failed", {"title": "1 activity could not be built"}, ["retry", "manual"], "manual"))
        for _ in range(50):
            await asyncio.sleep(0.01)
            if live.pending_decisions():
                break
        decision_id = live.pending_decisions()[0]
        with pytest.raises(ValueError, match="not one of"):
            live.answer(decision_id, "explode")
        live.answer(decision_id, "retry", {"message": "Amounts are in GBP pence."})
        return await asyncio.wait_for(asking, 5), live

    answer, live = run(scenario())
    assert answer["choice"] == "retry" and answer["by"] == "user" and answer["message"] == "Amounts are in GBP pence."
    required = live.payload("decision_required")
    assert required["options"] == ["retry", "manual"] and required["title"] == "1 activity could not be built"
    assert live.payload("decision_made")["by"] == "user"


def test_a_live_run_takes_the_default_when_nobody_answers():
    async def scenario():
        live = LiveRun(id="r2", kind="workflow")
        return await live.ask("workflow_review", {"title": "Review"}, ["test", "accept"], "accept", timeout=0.2), live

    answer, live = run(scenario())
    assert answer == {"by": "timeout", "choice": "accept"}
    assert live.pending_decisions() == []


def test_a_message_with_another_choice_is_ignored():
    ctx = PipelineContext(query="q", event_queue=FakeRun(("manual", "please ignore")))
    answer = run(plan_control.ask_user_with_message(ctx, "build_failed", {}, ["retry", "manual"], "retry"))
    assert answer["choice"] == "manual" and answer["message"] == ""


# --------------------------------------------------------------------------- when an activity fails
@pytest.fixture
def build(monkeypatch):
    """Scripts codegen.resolve_code_needs; stubs the Tool Service delete used by a roll-back."""
    state = {"script": [], "needs": [], "deleted": []}

    async def resolve_code_needs(needs, client=None, on_event=None, concurrency=3, code_check=None):
        state["needs"].append([(n.capability["id"], n.guidance) for n in needs])
        out = state["script"].pop(0)
        return [out[n.capability["id"]] for n in needs]

    from app.services.tool_resolver import tool_resolver

    async def delete_tool(ref):
        state["deleted"].append(ref)
        return {"status": "deleted"}

    monkeypatch.setattr(codegen, "resolve_code_needs", resolve_code_needs)
    monkeypatch.setattr(tool_resolver, "delete_tool", delete_tool)
    monkeypatch.setattr(settings, "WORKFLOW_BUILD_AUTO_ATTEMPTS", 3, raising=False)
    return state


def _built(name):
    return CodeResolution(status="built", name=name, version=1, tool_id=f"t-{name}", created=True,
                          requirement=CodeRequirement(name=name, purpose="activity"))


def _failed():
    return CodeResolution(status="failed", message="the code did not compile")


def _ctx(run_):
    ctx = PipelineContext(query="Assess loans", client=object(), event_queue=run_)
    ctx.workflow_spec = WorkflowSpec(goal="Assess loans", workflow_name="loans", capabilities=[
        CapabilitySpec(id="ratio", name="Debt ratio", purpose="Compute the ratio", kind="activity"),
        CapabilitySpec(id="band", name="Risk band", purpose="Assign the band", kind="activity")])
    return ctx


def test_a_failed_activity_is_retried_when_the_user_asks(build):
    build["script"] += [{"ratio": _built("debt_ratio"), "band": _failed()}, {"band": _failed()},
                        {"band": _built("risk_band")}]
    fake = FakeRun(("retry", "Bands are A to E."))
    ctx = _ctx(fake)
    run(tg.ActivityGapLayer().process(ctx, _next))
    assert [kind for kind in (a["kind"] for a in fake.asked)] == ["build_failed"]
    assert fake.asked[0]["failures"][0]["step"] == "band"
    # The message became guidance for the failed activity only.
    assert build["needs"][2] == [("band", "Bands are A to E.")]
    assert ctx.metadata["activity_bindings"] == {"ratio": "debt_ratio", "band": "risk_band"}


def test_roll_back_removes_what_the_plan_built_and_stops(build):
    build["script"] += [{"ratio": _built("debt_ratio"), "band": _failed()}, {"band": _failed()}]
    ctx = _ctx(FakeRun("rollback"))
    run(tg.ActivityGapLayer().process(ctx, _next))
    assert build["deleted"] == ["t-debt_ratio"]
    assert ctx.metadata[plan_control.ROLLED_BACK_KEY] is True and plan_control.created(ctx) == []
    assert ctx.error.startswith("Rolled back at your request (activities could not be built)")
    assert "activity_bindings" not in ctx.metadata  # nothing recorded after the roll-back


def test_manual_finishes_the_plan_without_the_failed_activity(build):
    build["script"] += [{"ratio": _built("debt_ratio"), "band": _failed()}, {"band": _failed()}]
    ctx = _ctx(FakeRun("manual"))
    run(tg.ActivityGapLayer().process(ctx, _next))
    assert ctx.error is None and ctx.metadata["next_called"]
    assert ctx.metadata["activity_bindings"] == {"ratio": "debt_ratio"}
    assert [i["step_id"] for i in ctx.metadata["build_issues"] if i["code"] == "activity.unbuilt"] == ["band"]


# --------------------------------------------------------------------------- review
@pytest.fixture
def review(monkeypatch):
    state = {"tests": [], "saved": [], "deleted": []}

    async def test_workflow(definition, client):
        state["tests"].append(definition.name)
        return {"workflow_name": definition.name, "passed": True, "summary": "2 passed"}

    monkeypatch.setattr(plan_test, "test_workflow", test_workflow)
    monkeypatch.setattr(engine, "get_workflow", lambda name: None)
    monkeypatch.setattr(engine, "save_workflow", lambda wf: state["saved"].append(wf) or wf.name)
    monkeypatch.setattr(engine, "delete_workflow", lambda name: state["deleted"].append(name) or True)
    monkeypatch.setattr(settings, "WORKFLOW_DRY_RUN", False, raising=False)
    monkeypatch.setattr(settings, "WORKFLOW_REVIEW_AUTO_TESTS", 1, raising=False)
    return state


def _review_ctx(run_):
    ctx = PipelineContext(query="q", client=object(), event_queue=run_)
    ctx.workflow_spec = WorkflowSpec(goal="g", workflow_name="loans")
    ctx.metadata[fl._DEFINITION_KEY] = WorkflowDefinition(name="loans", steps=[
        WorkflowStep(id="a", type="agent", config={"agent_id": "x"})])
    return ctx


def _event(ctx, name):
    return [e.data for e in ctx.events if e.event == name]


def test_testing_happens_only_when_asked_then_the_workflow_is_accepted(review):
    fake = FakeRun("accept")
    ctx = _review_ctx(fake)
    run(fl.WorkflowReviewLayer().process(ctx, _next))
    assert review["tests"] == [] and ctx.metadata[fl.ACCEPTED_KEY] is True
    assert fake.asked[0]["default"] == "accept" and fake.asked[0]["verified"] is True

    fake = FakeRun("test", "accept")
    ctx = _review_ctx(fake)
    run(fl.WorkflowReviewLayer().process(ctx, _next))
    assert review["tests"] == ["loans"] and len(fake.asked) == 2
    assert _event(ctx, "workflow_accepted") == [{"tested": True, "passed": True, "verified": True}]


def test_the_review_test_fails_when_a_dry_run_scenario_fails(review, monkeypatch):
    from app.layers.workflow import verify_layers

    monkeypatch.setattr(settings, "WORKFLOW_DRY_RUN", True)

    async def run_verification(ctx):
        ctx.metadata[verify_layers.RESULT_KEY] = {"passed": False, "total": 2, "passed_count": 1}

    monkeypatch.setattr(verify_layers, "run_verification", run_verification)
    fake = FakeRun("test", "draft")
    ctx = _review_ctx(fake)
    ctx.metadata[verify_layers.RESULT_KEY] = {"passed": True, "total": 2, "passed_count": 2}
    run(fl.WorkflowReviewLayer().process(ctx, _next))
    second = fake.asked[1]
    assert second["verified"] is False and second["not_verified_reason"] == "1 of 2 test scenario(s) pass"
    assert second["options"] == ["test", "draft", "accept", "rollback"]
    assert ctx.metadata[fl.DRAFT_KEY] is True and fl.ACCEPTED_KEY not in ctx.metadata


def test_review_roll_back_restores_an_overwritten_workflow(review):
    previous = WorkflowDefinition(name="loans", description="the user's own version").model_dump(mode="json")
    ctx = _review_ctx(FakeRun("rollback"))
    plan_control.record_created(ctx, "workflow", "loans", "loans", previous=previous)
    run(fl.WorkflowReviewLayer().process(ctx, _next))
    assert [wf.description for wf in review["saved"]] == ["the user's own version"]
    assert review["deleted"] == []  # restored, not deleted
    assert "next_called" not in ctx.metadata and ctx.error.startswith("Rolled back at your request")
    report = _event(ctx, "plan_rolled_back")[0]["items"]
    assert report[0]["removed"] is True and "previous" not in report[0]


def test_a_new_workflow_is_deleted_on_roll_back(review, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "GENERATED_WORKFLOWS_DIR", str(tmp_path), raising=False)
    compiled = tmp_path / "workflow_loans.py"
    compiled.write_text("# compiled", encoding="utf-8")
    ctx = _review_ctx(FakeRun("rollback"))
    plan_control.record_created(ctx, "workflow", "loans", "loans")
    run(fl.WorkflowReviewLayer().process(ctx, _next))
    assert review["deleted"] == ["loans"] and not compiled.exists()


# --------------------------------------------------------------------------- non-interactive runs
def test_without_an_interactive_run_nothing_is_asked(review):
    ctx = _review_ctx(None)
    assert not fl.WorkflowReviewLayer().should_run(ctx)
    answer = run(plan_control.ask_user(ctx, "build_failed", {}, ["retry", "manual"], "manual"))
    assert answer == {"choice": "manual", "by": "default"}
    answer = run(plan_control.ask_user_with_message(ctx, "build_failed", {}, ["retry"], "retry"))
    assert answer["message"] == ""


# --------------------------------------------------------------------------- messages and guidance
def test_the_guidance_reaches_the_spec_author():
    need = CodeNeed(purpose="activity", intent="Assign the band", name_hint="risk_band",
                    guidance="Bands are A to E.")
    prompt = PROFILES["activity"].author_user(need, None, [], None)
    assert "Bands are A to E." in prompt


def test_an_agent_retry_message_is_added_to_its_instructions():
    cap = CapabilitySpec(id="writer", kind="agent", spec=AgentSpec(agent_instructions="Write the letter."))
    _add_guidance(cap, "  Use plain English.  ")
    assert cap.spec.agent_instructions == ("Write the letter.\n\n## Additional guidance from the user\n"
                                           "Use plain English.")
    _add_guidance(cap, "")
    assert cap.spec.agent_instructions.endswith("Use plain English.")
    _add_guidance(CapabilitySpec(id="no_spec"), "ignored")  # no spec: nothing to do


def test_recommendations_for_failed_activities():
    rows = [{"status": "failed"}]
    assert plan_control.recommended_for_activities(rows, 1) == "retry"
    assert plan_control.recommended_for_activities(rows, 3) == "agent"
    assert plan_control.recommended_for_activities([{"status": "failed", "retry_requirement": True}], 3) == "manual"
    assert plan_control.recommended_for_activities([{"status": "blocked"}], 1) == "manual"
