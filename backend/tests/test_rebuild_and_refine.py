"""The rebuild-from-error spec revision (codegen.feedback), the Refine-with-AI repair loop (RevisionRepairLayer, behind
workflow_revision_service.propose), and model routing for reasoning effort."""
from __future__ import annotations

import asyncio
import copy
import json
from types import SimpleNamespace

import pytest

from app import llm_routes
from app.config import settings
from app.core import decision
from app.core.context import PipelineContext
from app.core.specs import CodeRequirement, WorkflowRevisionSpec
from app.layers.codegen import feedback
from app.layers.revision import repair_layer, review_layers
from app.layers.revision.intent_layer import RevisionIntentLayer

OUT = {"type": "object", "properties": {"ratio": {"type": "number"}, "band": {"type": "string"}},
       "required": ["ratio", "band"]}
IN = {"type": "object", "properties": {"income": {"type": "number"}, "debts": {"type": "number"}},
      "required": ["income", "debts"]}
EXAMPLES = [{"input": {"income": 100, "debts": 25}, "output": {"ratio": 0.25, "band": "B"}}]


def run(coro):
    return asyncio.run(coro)


async def _next(ctx):
    return ctx


def _original(**extra):
    spec = {"name": "debt_ratio", "input_schema": IN, "output_schema": OUT, "examples": copy.deepcopy(EXAMPLES)}
    spec.update(extra)
    return spec


# --------------------------------------------------------------------------- revision soundness
def test_a_sound_revision_passes():
    revised = {"output_schema": {**OUT, "properties": {**OUT["properties"], "note": {"type": "string"}}},
               "examples": [{"input": {"income": 100, "debts": 25}, "output": {"ratio": 0.25, "band": "B",
                                                                              "note": "ok"}}]}
    assert feedback.check_revision(_original(), revised) == []


def test_dropping_an_output_field_unasked_is_refused():
    revised = {"output_schema": {"type": "object", "properties": {"ratio": {"type": "number"}}}}
    assert feedback.check_revision(_original(), revised) == ["output field(s) removed without being asked: band"]
    assert feedback.check_revision(_original(), revised, "Please drop the BAND field") == []


def test_examples_must_satisfy_the_revised_schemas_and_not_shrink():
    broken = {"examples": [{"input": {"income": "lots", "debts": 25}, "output": {"ratio": "high", "band": "B"}}]}
    problems = feedback.check_revision(_original(), broken)
    assert any(p.startswith("example 1 input breaks input_schema") for p in problems)
    assert any(p.startswith("example 1 output breaks output_schema") for p in problems)
    assert feedback.check_revision(_original(), {"examples": []}) == ["the revision dropped worked examples"]
    assert "example 1 has no input object" in feedback.check_revision(_original(), {"examples": [{"output": {}}]})


def test_python_type_names_in_a_revision_are_fixed_not_refused():
    revised = {"output_schema": {"type": "dict", "properties": {"ratio": {"type": "float"}, "band": {"type": "str"}}}}
    assert feedback.check_revision(_original(), revised) == []


def test_directives_fall_back_to_the_comment_and_the_error():
    assert feedback.directives_from(["  Round to 2 dp ", "Round to 2 dp", ""]) == ["Round to 2 dp"]
    assert feedback.directives_from(None, "Use GBP", "ZeroDivisionError") == [
        "Use GBP", "Make sure this run-time error cannot happen again: ZeroDivisionError"]
    assert len(feedback.directives_from([f"d{i}" for i in range(30)])) == 12


# --------------------------------------------------------------------------- the revision context
class _Ctx:
    def __init__(self, requirement):
        self.requirement = requirement
        self.client = object()
        self.events = []

    def emit(self, stage, message, **data):
        self.events.append((stage, message))


def _requirement(comment="Return the band as a letter", error=""):
    req = CodeRequirement.from_dict({**_original(), "purpose": "activity"})
    req.feedback = {"comment": comment, "runtime_error": error}
    return req


@pytest.fixture
def revision(monkeypatch):
    state = {"reply": None, "asked": []}

    async def decide(client, model, system, user, **kw):
        state["asked"].append((getattr(model, "role", model), system, user))
        if isinstance(state["reply"], Exception):
            raise state["reply"]
        return json.dumps(state["reply"])

    monkeypatch.setattr(decision, "decide", decide)
    return state


def test_the_revision_is_applied_and_directives_are_set(revision):
    revision["reply"] = {
        "specification": {"output_schema": {"type": "object", "properties": {
            "ratio": {"type": "float"}, "band": {"type": "string", "enum": ["A", "B", "C"]}}},
            "examples": EXAMPLES, "name": "renamed_is_ignored"},
        "directives": ["Return the band as one capital letter."], "contract_changed": True, "reasoning": "Enum."}
    ctx = _Ctx(_requirement())
    assert run(feedback.revise_for_feedback(ctx)) is True
    req = ctx.requirement
    assert req.output_schema["properties"]["band"]["enum"] == ["A", "B", "C"]
    assert req.output_schema["properties"]["ratio"]["type"] == "number"  # Python type name fixed
    assert req.name == "debt_ratio"  # only revisable fields change
    assert req.feedback["directives"] == ["Return the band as one capital letter."]
    assert revision["asked"][0][0] == "spec_revision" and "workflow activity" in revision["asked"][0][1]
    assert ctx.events[-1][1].startswith("specification revised — inputs/outputs changed")


def test_an_unsound_revision_keeps_the_spec_but_still_sends_directives(revision):
    revision["reply"] = {"specification": {"output_schema": {"type": "object", "properties": {
        "ratio": {"type": "number"}}}}, "directives": ["Never divide by zero."]}
    ctx = _Ctx(_requirement(comment="", error="ZeroDivisionError"))
    assert run(feedback.revise_for_feedback(ctx)) is False
    assert ctx.requirement.output_schema == OUT
    assert ctx.requirement.feedback["directives"] == ["Never divide by zero."]
    assert "did not check out" in ctx.events[-1][1]

    revision["reply"] = RuntimeError("model down")
    ctx = _Ctx(_requirement(comment="Use GBP"))
    assert run(feedback.revise_for_feedback(ctx)) is False
    assert ctx.requirement.feedback["directives"] == ["Use GBP"]


def test_nothing_to_revise_without_a_comment_or_an_error(revision):
    ctx = _Ctx(_requirement(comment="", error=""))
    assert run(feedback.revise_for_feedback(ctx)) is False and revision["asked"] == []


def test_the_rebuild_sends_the_revised_spec_and_directives(revision, monkeypatch):
    from app.layers.codegen import pipeline
    from app.safety import store as safety_store
    from app.services import code_rebuild, tool_registry
    from app.services.tool_resolver import tool_resolver

    sent = []
    record = {"id": 7, "name": "debt_ratio", "version": 1, "purpose": "activity", "status": "approved",
              "spec": json.dumps({**_original(), "purpose": "activity", "kind": "pure", "side_effects": "none",
                                  "description": "Divide debts by income and band the ratio: A below 0.2, B from "
                                                 "0.2 to 0.4, C above."})}

    async def get_tool(tool_id):
        return copy.deepcopy(record)

    async def run_synthesis(request, on_event=None):
        sent.append(request)
        return {"status": "approved", "tool_id": 8, "tool_name": request["name"], "version": 2}

    async def execute_tool(name, args, version=None):
        return {"result": {"status": "success", "data": {"ratio": 0.25, "band": "B"}}}

    async def nothing(*a, **k):
        return []

    for name, fn in (("get_tool", get_tool), ("run_synthesis", run_synthesis), ("execute_tool", execute_tool),
                     ("list_tools", nothing)):
        monkeypatch.setattr(tool_resolver, name, fn)
    monkeypatch.setattr(tool_registry, "refresh_dynamic_tools", nothing)
    monkeypatch.setattr(pipeline, "_default_client", lambda: object())
    monkeypatch.setattr(safety_store, "rules_for", lambda point: [])
    monkeypatch.setattr("app.services.workflow_engine.engine.list_workflows", lambda: [])
    revision["reply"] = {"specification": {"output_schema": {**OUT, "properties": {
        **OUT["properties"], "band": {"type": "string", "enum": ["A", "B"]}}}},
        "directives": ["Bands are A or B only."]}
    result = run(code_rebuild.rebuild_from_failure(7, comment="Only bands A and B exist"))
    assert result["resolution"] == "built", result.get("message")
    assert sent[0]["output_schema"]["properties"]["band"]["enum"] == ["A", "B"]
    assert sent[0]["feedback"]["directives"] == ["Bands are A or B only."]


# --------------------------------------------------------------------------- the Refine-with-AI loop
BASE = {"name": "loans", "entry_step": "a", "input_schema": [], "steps": [
    {"id": "a", "type": "agent", "config": {"agent_id": "x", "query_template": "Assess"}, "next_steps": []}]}


@pytest.fixture
def repair(monkeypatch, revision):
    monkeypatch.setattr(RevisionIntentLayer, "build_prompt", lambda self, ctx: ("SYSTEM", "USER"))
    state = {"introduced": []}

    async def validation_of(base_issues, proposed, client=None):
        return {"introduced": list(state["introduced"])}

    monkeypatch.setattr(review_layers, "validation_of", validation_of)
    return state


def _revision_ctx(outcomes, operations=None):
    spec = WorkflowRevisionSpec(workflow_name="loans", instruction="Improve step a", base=copy.deepcopy(BASE),
                                operations=operations or [{"op": "update_step", "step_id": "zz",
                                                           "changes": {"description": "x"}}],
                                proposed=copy.deepcopy(BASE), outcomes=outcomes, summary="first try")
    ctx = PipelineContext(query="Improve step a", client=object())
    ctx.revision_spec = spec
    return ctx


FAILED = [{"index": 0, "op": "update_step", "ok": False, "note": "There is no step 'zz'."}]


def test_failed_edits_are_sent_back_and_a_better_set_is_kept(repair, revision):
    revision["reply"] = {"operations": [{"op": "update_step", "step_id": "a",
                                         "changes": {"description": "Assess the application"}}],
                         "summary": "Edited the right step."}
    ctx = _revision_ctx(FAILED)
    run(repair_layer.RevisionRepairLayer().process(ctx, _next))
    _, system, user = revision["asked"][0]
    sent = json.loads(user.split("YOUR PREVIOUS ATTEMPT AND WHAT WENT WRONG:\n", 1)[1])
    assert sent["what_happened_to_each"] == FAILED
    spec = ctx.revision_spec
    assert spec.operations[0]["step_id"] == "a" and all(o["ok"] for o in spec.outcomes)
    assert spec.proposed["steps"][0]["description"] == "Assess the application"
    assert spec.summary == "Edited the right step."
    assert ctx.layer_summary("revision_repair") == "Repaired in 1 round(s): 0 → 0 new error(s), 1 → 0 failed edit(s)."


def test_a_repair_that_is_not_better_is_discarded(repair, revision):
    revision["reply"] = {"operations": [{"op": "update_step", "step_id": "still_wrong",
                                         "changes": {"description": "x"}}]}
    ctx = _revision_ctx(FAILED)
    run(repair_layer.RevisionRepairLayer().process(ctx, _next))
    spec = ctx.revision_spec
    assert spec.operations[0]["step_id"] == "zz" and spec.summary == "first try"
    assert ctx.layer_summary("revision_repair") == "Nothing could be improved."


def test_clean_edits_are_not_repaired(repair, revision):
    ctx = _revision_ctx([{"index": 0, "op": "update_step", "ok": True}])
    run(repair_layer.RevisionRepairLayer().process(ctx, _next))
    assert revision["asked"] == []
    assert ctx.layer_summary("revision_repair") == "Nothing to repair."
    ctx.revision_spec.operations_given = True  # edits chosen in the UI are never second-guessed
    assert not repair_layer.RevisionRepairLayer().should_run(ctx)


# --------------------------------------------------------------------------- routing
class _Client:
    def __init__(self, refuse_effort=None):
        self.calls = []
        self.refuse_effort = refuse_effort
        self.chat = SimpleNamespace(complete=self.complete)

    def complete(self, **kw):
        self.calls.append(kw)
        if self.refuse_effort and "reasoning_effort" in kw:
            raise RuntimeError(self.refuse_effort)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))])


@pytest.fixture
def orchestrator(monkeypatch):
    monkeypatch.setattr(settings, "ORCHESTRATOR_MODEL", "gemini-4-argon", raising=False)
    monkeypatch.setattr(settings, "ORCHESTRATOR_REASONING_EFFORT", "high", raising=False)
    monkeypatch.setattr(settings, "ORCHESTRATOR_FALLBACK_MODEL", "none", raising=False)


def test_orchestrator_decisions_reason_on_a_reasoning_model(orchestrator, monkeypatch):
    monkeypatch.setattr(decision, "reasoning_capable", lambda m: True)
    client = _Client()
    assert run(decision.decide(client, None, "s", "u")) == '{"ok": true}'
    assert client.calls[0]["model"] == "gemini-4-argon" and client.calls[0]["reasoning_effort"] == "high"
    fast = _Client()
    run(decision.decide(fast, None, "s", "u", tier="fast"))
    assert "reasoning_effort" not in fast.calls[0] and fast.calls[0]["temperature"] == 0.1


def test_no_effort_is_sent_for_a_model_the_catalog_says_cannot_reason(orchestrator, monkeypatch):
    monkeypatch.setattr(decision, "reasoning_capable", lambda m: False)
    client = _Client()
    run(decision.decide(client, None, "s", "u"))
    assert "reasoning_effort" not in client.calls[0]


def test_a_rejected_effort_is_recognised():
    assert decision.rejects_effort(RuntimeError("400 reasoning_effort is not supported by this model"))
    assert decision.rejects_effort(RuntimeError("thinking_budget is not supported"))
    assert decision.rejects_effort(RuntimeError("Thinking is not enabled for gemini-x"))
    assert not decision.rejects_effort(RuntimeError("429 quota exceeded"))


def test_a_not_enabled_effort_is_dropped_not_sent_to_the_fallback():
    route = llm_routes.route_for("spec_author")
    client = _Client(refuse_effort="400 reasoning_effort is not enabled for this model")
    run(decision.decide(client, route, "s", "u"))
    assert [c["model"] for c in client.calls] == [route.model, route.model]
    assert "reasoning_effort" in client.calls[0] and "reasoning_effort" not in client.calls[1]
    assert route.fallback_model not in [c["model"] for c in client.calls]


def test_design_routes_reason_on_the_measured_fast_model_and_picking_routes_do_not():
    # spec_revision runs on Gemini 4 Neon since the 2026-12-17 defaults (the deployed Settings).
    for role in ("spec_author", "spec_revision", "input_schema", "workflow_revision", "capability_gap"):
        route = llm_routes.route_for(role)
        want = llm_routes.NEON if role == "spec_revision" else llm_routes.PRIMARY
        assert route.model == want and route.reasoning_effort == "high", role
        assert route.fallback_model == llm_routes.FALLBACK
    assert llm_routes.route_for("policy_gate").reasoning_effort == "high"
    for role in ("need_normalise", "reuse_resolution", "prerequisite_analysis"):
        assert llm_routes.route_for(role).reasoning_effort is None, role
    with pytest.raises(KeyError):
        llm_routes.route_for("nope")


def test_a_route_can_be_overridden_from_the_environment(monkeypatch):
    monkeypatch.setenv("ROUTE_SPEC_AUTHOR_EFFORT", "omit")
    monkeypatch.setenv("ROUTE_SPEC_AUTHOR_TIMEOUT_MS", "5000")
    route = llm_routes.route_for("spec_author")
    assert route.reasoning_effort is None and route.timeout_ms == 5000
