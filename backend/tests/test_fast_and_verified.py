"""Planning is fast, and a workflow is only "complete" once it has run. Each test reproduces a failure read from the
deployment's own runs: a 140-minute plan spent waiting out a slow model; unanswered questions taking defaults that
left the workflow broken ("finish without" a failed activity, then "accept" a workflow failing 0 of 3 scenarios);
transforms failing on "name 'mean_kwh' is not defined" and "string indices must be integers"; three specifications
rewritten over ``"email": null``; and an agent blocked by its own ``pii`` guardrail.

The model client is a fake whose answers are delayed per model; decisions and code resolutions are stubbed."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from types import SimpleNamespace

import pytest

from app.config import Settings, settings
from app.core import decision, model_speed
from app.core.context import PipelineContext
from app.core.specs import CapabilitySpec, CodeNeed, CodeResolution, WorkflowSpec
from app.layers.workflow import finalize_layers as fin
from app.layers.workflow import plan_control
from app.layers.workflow import verify_layers as vl
from app.llm_routes import ModelRoute
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep

SLOW, QUICK = "planner-large", "planner-quick"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _fresh_speed(monkeypatch):
    """Every test starts from the priors, with a hedge short enough to observe."""
    model_speed.reset()
    monkeypatch.setattr(settings, "DECISION_HEDGE_SECONDS", 0.3, raising=False)
    monkeypatch.setattr(settings, "DECISION_MAX_RETRIES", 1, raising=False)
    yield
    model_speed.reset()


class _Client:
    """``client.chat.complete`` answering after a per-model delay; records every call."""

    def __init__(self, delays):
        self.delays = delays
        self.calls = []
        self._lock = threading.Lock()
        self.chat = self

    def complete(self, **kwargs):
        with self._lock:
            self.calls.append(kwargs)
        time.sleep(self.delays[kwargs["model"]])
        msg = SimpleNamespace(content=json.dumps({"model": kwargs["model"]}))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    def models(self):
        return [c["model"] for c in self.calls]


ROUTE = ModelRoute(role="test", model=SLOW, reasoning_effort="high", timeout_ms=60000, fallback_model=QUICK)


async def _timed(client, route=ROUTE, **kw):
    started = time.monotonic()
    answer = json.loads(await decision.decide(client, route, "system", "user", phase="test", **kw))
    return answer["model"], time.monotonic() - started


# --------------------------------------------------------------------------- speed
def test_a_slow_model_is_raced_against_the_fallback():
    client = _Client({SLOW: 2.0, QUICK: 0.05})
    model, took = run(_timed(client))
    assert model == QUICK and took < 1.5  # hedged after 0.3 s instead of waiting out the slow model
    assert client.models()[:2] == [SLOW, QUICK]
    assert model_speed.skipped(SLOW)  # losing the race opens the breaker at once


def test_a_model_that_keeps_losing_is_skipped():
    model_speed.strike(SLOW, 40, "slow")
    assert not model_speed.skipped(SLOW)
    model_speed.strike(SLOW, 40, "slow")
    assert model_speed.skipped(SLOW) and model_speed.snapshot()[SLOW]["skipped_for"] > 800
    client = _Client({SLOW: 2.0, QUICK: 0.05})
    model, took = run(_timed(client))
    assert model == QUICK and client.models() == [QUICK] and took < 0.3  # not even tried
    model_speed.record(SLOW, 1.0)  # a late answer is not a recovery
    assert model_speed.skipped(SLOW)


def test_a_model_that_answers_in_time_is_not_hedged():
    client = _Client({SLOW: 0.05, QUICK: 0.05})
    model, _ = run(_timed(client))
    assert model == SLOW and client.models() == [SLOW] and model_speed.expected(SLOW) < 1
    model_speed.reset()
    slower_fallback = ModelRoute(role="test", model=QUICK, fallback_model=SLOW)
    client = _Client({QUICK: 0.5, SLOW: 0.05})
    model, _ = run(_timed(client, slower_fallback))
    assert model == QUICK and client.models() == [QUICK]  # a fallback expected to be slower is never raced


def test_fast_tier_decisions_do_not_reason_and_the_defaults_are_the_measured_ones():
    client = _Client({SLOW: 0.01, QUICK: 0.01})
    run(_timed(client))
    run(_timed(client, tier="fast"))
    assert client.calls[0]["reasoning_effort"] == "high" and "reasoning_effort" not in client.calls[1]
    assert decision._orchestrator_effort("gemini-3.8-flash", "fast") is None
    from app.layers import chat_pipeline, workflow_pipeline

    fast = {l.name for p in (chat_pipeline, workflow_pipeline) for l in p.layers
            if isinstance(l, decision.DecisionLayer) and l.tier == "fast"}
    assert {"capability_reuse", "guardrail_config", "rule_selection"} <= fast
    defaults = Settings.model_fields
    assert defaults["DECISION_HEDGE_SECONDS"].default == 45
    assert defaults["RUN_DECISION_TIMEOUT_SECONDS"].default == 120
    assert (model_speed.STRIKES, model_speed.OPEN_SECONDS, model_speed.PROBE_SECONDS) == (2, 900, 12.0)
    assert model_speed.expected("gemini-4-large") == 90.0 and model_speed.expected("gemini-3.8-flash") == 12.0


CONTRACT = {
    "records": [{"name": "loan", "schema": {"type": "object", "properties": {"amount": {"type": "number"}},
                                            "required": ["amount"]}},
                {"name": "quote", "schema": {"type": "object", "properties": {"payment": {"type": "number"}},
                                             "required": ["payment"]}}],
    "bindings": [{"capability_id": "load", "produces": "loan", "consumes": []},
                 {"capability_id": "price", "produces": "quote", "consumes": ["loan"]}]}


def _activity_ctx(contract=None, sink=None):
    ctx = PipelineContext(query="Quote a loan", client=None)
    ctx.workflow_spec = WorkflowSpec(goal="Quote a loan", data_contract=contract, capabilities=[
        CapabilitySpec(id="load", name="Load", kind="activity", purpose="Load the loan"),
        CapabilitySpec(id="price", name="Price", kind="activity", purpose="Price the loan", depends_on=["load"])])
    ctx.event_queue = sink
    return ctx


@pytest.fixture
def resolutions(monkeypatch):
    """Stubs the code-requirement pipeline; each call's needs are recorded, and the result per call comes from
    ``state["result"](need)``."""
    import app.layers.codegen as codegen

    state = {"calls": [], "result": lambda need: CodeResolution(status="built", name=need.name_hint.lower(),
                                                                 version=1, tool_id=need.name_hint, created=True)}

    async def resolve_code_needs(needs, client=None, on_event=None, concurrency=6, code_check=None):
        state["calls"].append([n.capability["id"] for n in needs])
        return [state["result"](n) for n in needs]

    monkeypatch.setattr(codegen, "resolve_code_needs", resolve_code_needs)
    monkeypatch.setattr(settings, "WORKFLOW_BUILD_AUTO_ATTEMPTS", 3, raising=False)
    return state


async def _done(ctx):
    return ctx


def test_contracted_activities_build_at_once(resolutions):
    from app.layers.workflow.tool_gap_layer import ActivityGapLayer

    run(ActivityGapLayer().process(_activity_ctx(CONTRACT), _done))
    assert resolutions["calls"] == [["load", "price"]]  # one wave: the contract fixes every schema
    resolutions["calls"].clear()
    ctx = _activity_ctx(None)
    run(ActivityGapLayer().process(ctx, _done))
    assert resolutions["calls"] == [["load"], ["price"]]  # without one, dependency order
    assert ctx.metadata["activity_bindings"] == {"load": "load", "price": "price"}


def test_reuse_is_pre_filtered_by_the_contract(monkeypatch):
    from app.layers.codegen import layers as R
    from app.layers.codegen.profiles import PROFILES

    fits = {"name": "loader", "purpose": "activity", "parameters": {"type": "object", "properties": {}},
            "output_schema": {"type": "object", "properties": {"loan": {"type": "object",
                                                                        "properties": {"amount": {}}}}}}
    wrong = {"name": "other", "purpose": "activity", "parameters": {"type": "object", "properties": {}},
             "output_schema": {"type": "object", "properties": {"quote": {"type": "object"}}}}
    lacking = {"name": "partial", "purpose": "activity", "parameters": {"type": "object", "properties": {}},
               "output_schema": {"type": "object", "properties": {"loan": {"type": "object",
                                                                           "properties": {"term": {}}}}}}
    contract = {"output_schema": {"type": "object", "properties": {"loan": CONTRACT["records"][0]["schema"]}}}
    assert R.contract_misfit(contract, fits) == []
    assert R.contract_misfit(contract, wrong) == ["returns no 'loan'"]
    assert R.contract_misfit(contract, lacking) == ["its 'loan' lacks amount"]
    asked = []

    async def decide_json(ctx, role, system, user):
        asked.append(user)
        return {"action": "new"}

    monkeypatch.setattr(R, "_decide_json", decide_json)
    need = CodeNeed(purpose="activity", origin="workflow", intent="load the loan", contract=contract)
    ctx = R.RequirementContext(need=need, profile=PROFILES["activity"], catalogue=[wrong, lacking])
    run(R.ReuseResolutionLayer().run(ctx))
    assert asked == []  # nothing fits: the model is not asked about the catalogue at all
    ctx = R.RequirementContext(need=need, profile=PROFILES["activity"], catalogue=[wrong, fits, lacking])
    run(R.ReuseResolutionLayer().run(ctx))
    assert len(asked) == 1 and '"name": "loader"' in asked[0] and '"other"' not in asked[0]


# --------------------------------------------------------------------------- defaults when nobody answers
class DefaultingRun:
    """A run where every question takes its recommended choice, as an unattended run does when the deadline passes."""

    def __init__(self):
        self.asked = []
        self.events = []

    def put_nowait(self, event):
        self.events.append(event)

    async def ask(self, kind, payload, options, default):
        self.asked.append((kind, default, list(options)))
        return {"choice": default, "by": "default"}

    def named(self, name):
        return [e.data for e in self.events if e.event == name]


def test_an_activity_nobody_can_build_is_retried_then_done_by_an_agent(resolutions):
    from app.layers.workflow.tool_gap_layer import AGENT_HANDOVER_NOTE, ActivityGapLayer

    resolutions["result"] = lambda need: CodeResolution(status="failed", message="its tests failed")
    sink = DefaultingRun()
    ctx = _activity_ctx(CONTRACT, sink)
    run(ActivityGapLayer().process(ctx, _done))
    assert [d for _, d, _ in sink.asked] == ["retry", "agent"]  # never "finish without" it
    assert len(resolutions["calls"]) == 3
    caps = {c.id: c for c in ctx.workflow_spec.capabilities}
    assert all(c.kind == "agent" and AGENT_HANDOVER_NOTE in c.purpose for c in caps.values())
    assert ctx.metadata["activity_bindings"] == {}
    assert not [i for i in ctx.metadata.get("build_issues") or [] if i["code"] == "activity.unbuilt"]
    assert plan_control.recommended_for_activities([{"status": "blocked"}], 1) == "manual"  # safety refusals stay


def _review_ctx(result, sink):
    ctx = PipelineContext(query="Quote a loan", client=None)
    ctx.workflow_spec = WorkflowSpec(goal="Quote a loan", workflow_name="quote")
    ctx.metadata[fin._DEFINITION_KEY] = WorkflowDefinition(name="quote", entry_step="a", steps=[
        WorkflowStep(id="a", type="agent", config={"agent_id": "x", "query_template": "Quote {{amount}}"})])
    if result is not None:
        ctx.metadata[vl.RESULT_KEY] = result
    ctx.event_queue = sink
    return ctx


@pytest.fixture
def review(monkeypatch):
    from app.services.workflow_engine import engine, plan_test

    state = {"retest": None, "tests": 0}

    async def test_workflow(definition, client):
        state["tests"] += 1
        return {"passed": False}

    async def run_verification(ctx):
        ctx.metadata[vl.RESULT_KEY] = state["retest"]
        return state["retest"]

    monkeypatch.setattr(engine, "get_workflow", lambda name: None)
    monkeypatch.setattr(plan_test, "test_workflow", test_workflow)
    monkeypatch.setattr(vl, "run_verification", run_verification)
    monkeypatch.setattr(settings, "WORKFLOW_DRY_RUN", True, raising=False)
    monkeypatch.setattr(settings, "WORKFLOW_REVIEW_AUTO_TESTS", 1, raising=False)
    return state


FAILING = {"passed": False, "total": 3, "passed_count": 0, "inconclusive": 0}
FLAKY = {"passed": False, "total": 3, "passed_count": 2, "inconclusive": 1}
PASSING = {"passed": True, "total": 3, "passed_count": 3, "inconclusive": 0}


def test_an_unverified_workflow_is_never_accepted_by_default(review):
    sink = DefaultingRun()
    ctx = _review_ctx(FAILING, sink)
    run(fin.WorkflowReviewLayer().process(ctx, _done))
    assert sink.asked == [("workflow_review", "draft", ["test", "draft", "accept", "rollback"])]
    assert ctx.metadata.get(fin.DRAFT_KEY) and not ctx.metadata.get(fin.ACCEPTED_KEY)
    assert sink.named("workflow_draft")[0]["reason"] == "0 of 3 test scenario(s) pass"


def test_the_automatic_retest_can_rescue_it_and_a_verified_workflow_is_accepted(review):
    review["retest"] = PASSING
    sink = DefaultingRun()
    ctx = _review_ctx(FLAKY, sink)
    run(fin.WorkflowReviewLayer().process(ctx, _done))
    assert [d for _, d, _ in sink.asked] == ["test", "accept"] and review["tests"] == 1
    assert ctx.metadata[fin.ACCEPTED_KEY] and sink.named("workflow_accepted")[0]["verified"] is True
    review["retest"] = FLAKY  # the retest did not help: only one automatic retest, then a draft
    sink = DefaultingRun()
    ctx = _review_ctx(FLAKY, sink)
    run(fin.WorkflowReviewLayer().process(ctx, _done))
    assert [d for _, d, _ in sink.asked] == ["test", "draft"] and ctx.metadata[fin.DRAFT_KEY]


def test_without_anyone_to_ask_an_unverified_workflow_is_a_draft(review, monkeypatch):
    async def register(definition):
        raise AssertionError("an unverified workflow must not be registered")

    monkeypatch.setattr(fin, "register_definition", register)
    ctx = _review_ctx(FAILING, None)
    assert not fin.WorkflowReviewLayer().should_run(ctx)
    run(fin.WorkflowRegistrationLayer().process(ctx, _done))
    assert ctx.metadata[fin.DRAFT_KEY]
    done = [e.data for e in ctx.events if e.event == "done"][0]
    assert done == {"workflow_name": "quote", "registry_workflow_id": None, "verified": False,
                    "not_verified_reason": "0 of 3 test scenario(s) pass"}


# --------------------------------------------------------------------------- data handling
def test_transform_code_sees_its_own_variables_and_parsed_records():
    from app.services.workflow_engine.expression_sandbox import run_transform
    from app.services.workflow_engine.step_runners import run_transform_step

    readings = json.dumps({"rows": [{"kwh": 2.0}, {"kwh": 4.0}]})  # a step output arrives as a JSON string
    code = ("rows = variables['step_load_output']['rows']\n"
            "mean_kwh = sum(r['kwh'] for r in rows) / len(rows)\n"
            "output = {'mean': mean_kwh, 'above': [r['kwh'] for r in rows if r['kwh'] > mean_kwh]}")
    assert run_transform(code, {"step_load_output": readings}) == {"mean": 3.0, "above": [4.0]}
    assert run_transform("json.loads(variables['x'])['a']", {"x": {"a": 1}}) == 1  # loads accepts a dict
    step = WorkflowStep(id="t", type="transform", config={"transform_code": code})
    result = run(run_transform_step(step, {"step_load_output": readings}))
    assert result.status == "completed" and result.output == {"mean": 3.0, "above": [4.0]}


def test_an_optional_field_sent_as_null_counts_as_absent():
    from app.core.specs import CodeRequirement
    from app.layers.codegen.profiles import normalise_example_nulls
    from app.services.workflow_engine.conform import drop_optional_nulls_deep
    from app.workflow_inputs import run_input

    schema = {"type": "object", "required": ["name"],
              "properties": {"name": {"type": "string"}, "email": {"type": "string"},
                             "contacts": {"type": "array", "items": {"type": "object", "properties": {
                                 "phone": {"type": "string"}}}}}}
    notes = []
    value = drop_optional_nulls_deep({"name": "Ada", "email": None, "contacts": [{"phone": None}]}, schema, notes)
    assert value == {"name": "Ada", "contacts": [{}]}
    assert notes == ["email: null left out (the field is optional)",
                     "contacts[0].phone: null left out (the field is optional)"]
    assert drop_optional_nulls_deep({"name": None}, schema, []) == {"name": None}  # required stays, and fails
    field = {"name": "person", "type": "object", "schema": schema}
    assert run_input.check_value(field, {"name": "Ada", "email": None}) == []
    assert run_input.check_value(field, {"email": "a@b.co"}) == ["'person': 'name' is a required property"]
    req = CodeRequirement(name="greet", input_schema=schema, output_schema=schema,
                          examples=[{"input": {"name": "Ada", "email": None}, "output": {"name": "Ada", "email": None}}])
    normalise_example_nulls(req)  # so the spec author is not sent back over "email": null
    assert req.examples == [{"input": {"name": "Ada"}, "output": {"name": "Ada"}}]


# --------------------------------------------------------------------------- PII
def test_the_pii_category_is_exempt_for_an_agent_handed_records_about_people():
    from app.layers.agent.guardrail_layer import handles_personal_data, parse_guardrails

    assert handles_personal_data("Summarise each customer's complaint and email address")
    assert not handles_personal_data("Forecast tomorrow's energy demand from meter readings")
    data = {"enabled": True, "version": "v2", "categories": {"pii": 0.5, "violence_and_threats": 0.5}}
    people = parse_guardrails(data, "Customer service", personal_data=True)
    assert people.thresholds["pii"] == 1.0 and people.thresholds["violence_and_threats"] == 0.5
    assert parse_guardrails(data, "Energy", personal_data=False).thresholds["pii"] == 0.5


def test_the_dry_run_exempts_the_data_category_on_agents_the_plan_created(monkeypatch):
    from app.services import agent_service

    updates = {}
    agents = {aid: {"guardrails": [{"moderation_llm_v2": {"custom_category_thresholds": {"pii": 0.5}}}]}
              for aid in ("made", "existing")}

    async def get_agent(client, agent_id):
        return agents[agent_id]

    async def update_agent(client, agent_id, patch):
        updates[agent_id] = patch

    monkeypatch.setattr(agent_service, "get_agent", get_agent)
    monkeypatch.setattr(agent_service, "update_agent", update_agent)
    ctx = PipelineContext(query="q", client=None)
    vl._set_definition(ctx, WorkflowDefinition(name="w", entry_step="a", steps=[
        WorkflowStep(id="a", type="agent", config={"agent_id": "made"}, next_steps=["b"]),
        WorkflowStep(id="b", type="agent", config={"agent_id": "existing"})]))
    plan_control.record_created(ctx, "agent", "made", "Drafter")
    failed = [{"guardrail_blocks": [{"step_id": "a", "categories": ["pii", "violence"]},
                                    {"step_id": "b", "categories": ["pii"]}]}]
    notes = run(vl.relax_blocking_guardrails(ctx, "workflow_dry_run", 0, failed))
    assert list(updates) == ["made"]  # never an agent the plan did not create
    th = updates["made"]["guardrails"][0]["moderation_llm_v2"]["custom_category_thresholds"]
    assert th == {"pii": 1.0} and notes[0].startswith("Relaxed pii on agent made")


# --------------------------------------------------------------------------- expectation review
def _outcome(name, misses, problems=()):
    return {"name": name, "passed": False, "problems": list(problems), "transient_problems": [],
            "expectation_misses": [{"path": "step_a_output.band", "expectation": {"equals": "low"},
                                    "actual": "LOW"}] if misses else [], "inconclusive": False}


def test_unmet_expectations_of_a_clean_run_are_reviewed(monkeypatch):
    seen = []

    async def decide(client, model, system, user, phase="decision", **kw):
        seen.append((phase, json.loads(user)))
        return json.dumps({"verdicts": [{"scenario": "Small", "path": "step_a_output.band", "verdict": "workflow",
                                         "why": "upper case is the activity's convention"}]})

    monkeypatch.setattr(vl, "decide", decide)
    scenarios = [{"name": "Small", "expectations": [{"path": "step_a_output.band", "equals": "low"}]}]
    outcomes = [_outcome("Small", True)]
    notes = run(vl.review_expectations(PipelineContext(query="q", client=None), "p", 0, scenarios, outcomes))
    assert seen[0][0] == "expectation_review" and seen[0][1][0]["scenario"] == "Small"
    assert outcomes[0]["passed"] and outcomes[0]["expectation_misses"] == []
    assert scenarios[0]["expectations"][0] == {"path": "step_a_output.band", "equals": "LOW",
                                               "note": "(expectation corrected after review)"}
    assert notes[0].startswith("Small: step_a_output.band — expectation corrected after review")


def test_a_run_with_a_failed_step_is_never_excused_by_an_expectation_review(monkeypatch):
    called = []

    async def decide(*a, **k):
        called.append(True)
        return json.dumps({"verdicts": [{"scenario": "Big", "path": "step_a_output.band", "verdict": "workflow"}]})

    monkeypatch.setattr(vl, "decide", decide)
    scenarios = [{"name": "Big", "expectations": [{"path": "step_a_output.band", "equals": "low"}]}]
    outcomes = [_outcome("Big", True, problems=["step b failed: KeyError"])]
    assert run(vl.review_expectations(PipelineContext(query="q", client=None), "p", 0, scenarios, outcomes)) == []
    assert called == [] and not outcomes[0]["passed"]
