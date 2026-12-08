"""Three planning failures from the claim workflow, and what now prevents each:

1. "Output Safety and Delivery" failed its build at example_mismatch: its worked examples stated composed text the code
   could not reproduce word for word.
2. Step fraud_risk_scoring failed every dry run: its agent has the code interpreter, and the agents completion
   endpoint answers 400 "CodeInterpreterTool connector is not supported".
3. The dry run's repair gave up with "the model did not answer": a timed-out or unreadable decision was final.

Every model, Tool Service and agent call is stubbed."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app import llm_routes
from app.config import settings
from app.core import decision, model_speed
from app.core.context import PipelineContext
from app.core.specs import CodeNeed, CodeRequirement
from app.layers.codegen import layers as code_layers
from app.layers.codegen.profiles import PROFILES, drop_composed_text
from app.services.workflow_engine import step_runners
from app.services.workflow_engine.models import WorkflowStep


def run(coro):
    return asyncio.run(coro)


LETTER = "Dear customer, your claim has been approved and payment will follow shortly."


def _delivery_requirement():
    return CodeRequirement.from_dict({
        "name": "output_safety_and_delivery", "purpose": "activity", "kind": "pure",
        "description": "Check the decision letter for unsafe content and choose a delivery channel.",
        "input_schema": {"type": "object", "properties": {"decision": {"type": "string"},
                                                          "letter": {"type": "string"}}},
        "output_schema": {"type": "object", "properties": {
            "channel": {"type": "string", "enum": ["email", "post"]}, "safe": {"type": "boolean"},
            "summary": {"type": "string"}, "echo": {"type": "string"}}},
        "examples": [{"input": {"decision": "approved", "letter": LETTER},
                      "output": {"channel": "email", "safe": True, "echo": LETTER,
                                 "summary": "The claim was approved and the customer is told payment follows.",
                                 "notes": ["Payment will follow in five working days from approval."]}}],
    })


# --------------------------------------------------------------------------- 1. composed text
def test_composed_text_is_left_out_of_example_outputs():
    req = _delivery_requirement()
    dropped = drop_composed_text(req)
    assert dropped == ["example 1 output.summary"]
    out = req.examples[0]["output"]
    assert out["channel"] == "email" and out["safe"] is True  # short values and enum values stay
    assert out["echo"] == LETTER  # text copied from the input is reproducible, so it stays
    assert out["notes"] == []  # composed text inside a list goes too
    assert "summary" not in out


def test_the_activity_profile_strips_composed_text_before_the_build():
    req = _delivery_requirement()
    need = CodeNeed(purpose="activity", intent="deliver the decision")
    PROFILES["activity"].bind_contract(need, req)
    assert "summary" not in req.examples[0]["output"]
    assert req.examples[0]["output"]["channel"] == "email"


@pytest.fixture
def synthesis(monkeypatch):
    from app.services.tool_resolver import tool_resolver

    builds = []

    async def run_synthesis(request, on_event=None):
        builds.append(request)
        return {"status": "failed", "message": "Verification failed (last stage: example_mismatch)",
                "report": {"cases": [{"detail": "worked example 1: summary expected 'The claim was approved…' got "
                                                "'Approved.'"}, {"detail": "syntax ok"}]}}

    monkeypatch.setattr(tool_resolver, "run_synthesis", run_synthesis)
    return builds


def test_a_build_that_cannot_match_an_example_goes_back_to_its_author_once(synthesis):
    ctx = code_layers.RequirementContext(need=CodeNeed(purpose="activity"), profile=PROFILES["activity"])
    ctx.requirement = _delivery_requirement()
    layer = code_layers.SubmitAndTrackLayer()
    run(layer.run(ctx))
    assert ctx.example_reauthored is True and len(ctx.issues) == 1
    assert "could not reproduce these worked example outputs: worked example 1" in ctx.issues[0]
    assert "leave out any output field whose exact value cannot be computed" in ctx.issues[0]
    run(layer.run(ctx))  # the second mismatch is final
    assert len(ctx.issues) == 1 and len(synthesis) == 2


def test_example_mismatches_are_read_from_the_report_or_the_message():
    assert code_layers.example_mismatches(None) == []
    only_message = {"message": "Build failed (last stage: example_mismatch)"}
    assert code_layers.example_mismatches(only_message) == ["Build failed (last stage: example_mismatch)"]
    assert code_layers.example_mismatches({"message": "syntax error"}) == []


# --------------------------------------------------------------------------- 2. code interpreter
REFUSAL = ("Error 400: {\"object\":\"error\",\"message\":\"CodeInterpreterTool connector is not supported\","
           "\"type\":\"invalid_request_error\"}")


def test_connector_refusals_are_recognised():
    assert step_runners.needs_conversations(RuntimeError(REFUSAL))
    assert step_runners.needs_conversations(RuntimeError("400 invalid_tools: the web search connector"))
    assert not step_runners.needs_conversations(RuntimeError("429 rate limited"))
    assert not step_runners.needs_conversations(RuntimeError("invalid_tools: name too long"))


@pytest.fixture
def agent_step(monkeypatch):
    import app.dependencies as deps
    from app.rules import store as rules_store

    calls = {"complete": 0, "conversations": []}

    async def complete(client, agent_id, convo, step_id, base_kwargs, trace):
        calls["complete"] += 1
        raise RuntimeError(REFUSAL)

    async def run_with_handoffs(client, agent_id, query, step_id, max_rounds=10):
        calls["conversations"].append((agent_id, step_id))
        return '{"fraud_score": 0.12, "band": "low"}', 1, False, [agent_id]

    monkeypatch.setattr(deps, "get_ai_client", lambda *a, **k: object())
    monkeypatch.setattr(step_runners, "_resolve_agent_id", lambda client, ref: "ag-fraud")
    monkeypatch.setattr(step_runners, "_with_native_attachments", lambda client, messages, *a, **k: messages)
    monkeypatch.setattr(step_runners, "_agent_complete_with_backoff", complete)
    monkeypatch.setattr(step_runners, "run_with_handoffs", run_with_handoffs)
    monkeypatch.setattr(step_runners, "CONVERSATION_ONLY_AGENTS", set())
    monkeypatch.setattr(rules_store, "rules_for_agent", lambda agent_id: [])
    return calls


def test_a_code_interpreter_agent_step_runs_through_conversations(agent_step):
    step = WorkflowStep(id="fraud_risk_scoring", type="agent",
                        config={"agent_id": "ag-fraud", "query_template": "Score the claim",
                                "output_fields": ["fraud_score"]})
    result = run(step_runners.run_agent_step(step, {}))
    assert result.status == "completed", result
    assert result.output == {"fraud_score": 0.12, "band": "low"}
    assert agent_step["complete"] == 1 and agent_step["conversations"] == [("ag-fraud", "fraud_risk_scoring")]
    assert "ag-fraud" in step_runners.CONVERSATION_ONLY_AGENTS
    run(step_runners.run_agent_step(step, {}))  # remembered: straight to Conversations
    assert agent_step["complete"] == 1 and len(agent_step["conversations"]) == 2


# --------------------------------------------------------------------------- 3. decisions
class _Client:
    """Answers per model: a value is returned as the content; an exception is raised."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []
        self.chat = SimpleNamespace(complete=self.complete)

    def complete(self, **kw):
        self.calls.append(kw["model"])
        answer = self.answers[kw["model"]]
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=answer))])


@pytest.fixture
def quiet(monkeypatch):
    model_speed.reset()
    monkeypatch.setattr(settings, "DECISION_HEDGE_SECONDS", 0, raising=False)
    yield
    model_speed.reset()


def test_a_timed_out_decision_is_answered_by_the_fallback_model(quiet):
    route = llm_routes.route_for("workflow_revision")
    client = _Client({route.model: TimeoutError("Request timed out after 90s"),
                      route.fallback_model: '{"operations": []}'})
    assert run(decision.decide(client, route, "s", "u")) == '{"operations": []}'
    assert client.calls == [route.model, route.fallback_model]


def test_with_no_fallback_a_timeout_is_reported_as_a_timeout(quiet, monkeypatch):
    monkeypatch.setattr(settings, "ORCHESTRATOR_MODEL", "gemini-solo", raising=False)
    monkeypatch.setattr(settings, "ORCHESTRATOR_FALLBACK_MODEL", "none", raising=False)
    client = _Client({"gemini-solo": TimeoutError("Request timed out")})
    with pytest.raises(decision.DecisionTimeout):
        run(decision.decide(client, None, "s", "u", phase="repair"))


class _Layer(decision.DecisionLayer):
    name = "probe"
    route = "workflow_revision"

    def build_prompt(self, ctx):
        return "SYSTEM", "USER"

    def apply(self, ctx, data):
        ctx.metadata["applied"] = data

    def fallback(self, ctx):
        ctx.metadata["fell_back"] = True


def test_an_unreadable_decision_is_asked_again(quiet):
    route = llm_routes.route_for("workflow_revision")
    client = _Client({route.model: ["I think you should add a step.", '{"reasoning": "Second time lucky."}']})
    ctx = PipelineContext(query="q", client=client)

    async def done(c):
        return c

    run(_Layer().process(ctx, done))
    assert ctx.metadata["applied"] == {"reasoning": "Second time lucky."}
    assert "fell_back" not in ctx.metadata and client.calls == [route.model, route.model]


# --------------------------------------------------------------------------- repair
@pytest.fixture
def repair(monkeypatch):
    from app.layers.workflow import verify_layers
    from app.services import workflow_revision_service as revisions
    from app.services.workflow_engine import engine

    state = {"proposals": [], "applied": [], "answers": []}

    async def propose(client, name, instruction="", **kw):
        state["proposals"].append(instruction)
        answer = state["answers"].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(revisions, "propose", propose)
    monkeypatch.setattr(revisions, "apply", lambda name, rid: state["applied"].append((name, rid)))
    monkeypatch.setattr(engine, "get_workflow", lambda name: {"name": name})
    return state, verify_layers


FAILED = [{"name": "fraud", "passed": False, "steps_completed": 1, "execution_id": "ex-1",
           "hard_problems": ["step fraud_risk_scoring failed: connector is not supported"]}]


def test_a_repair_whose_fix_could_not_be_planned_is_tried_again(repair):
    from app.services.workflow_revision_service import RevisionError

    state, verify_layers = repair
    state["answers"] = [RevisionError("The request could not be interpreted right now — the model did not answer."),
                        {"id": "rev-2", "summary": "Run the fraud step through Conversations."}]
    ctx = PipelineContext(query="q", client=object())
    out = run(verify_layers.repair(ctx, "claims", "workflow_dry_run", 1, FAILED))
    assert out["applied"] is True and out["revision_id"] == "rev-2"
    assert len(state["proposals"]) == 2 and state["applied"] == [("claims", "rev-2")]
    assert "fraud_risk_scoring failed" in state["proposals"][0]


def test_a_repair_gives_up_after_its_attempts(repair):
    state, verify_layers = repair
    state["answers"] = [RuntimeError("the model did not answer")] * verify_layers.PROPOSE_ATTEMPTS
    ctx = PipelineContext(query="q", client=object())
    out = run(verify_layers.repair(ctx, "claims", "workflow_dry_run", 1, FAILED))
    assert out == {"applied": False, "error": "the model did not answer"}
    assert len(state["proposals"]) == verify_layers.PROPOSE_ATTEMPTS and state["applied"] == []
    assert json.dumps(out)  # serialisable for the run log
