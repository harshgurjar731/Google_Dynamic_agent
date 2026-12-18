"""A slow model cannot fail a run, and a repair cannot make a workflow worse. Every test is a failure read from one
deployed plan (85 minutes, 18 dry runs, 17 failed): each failed run ended at the same agent step with "The read
operation timed out" after 120 s (its model took 148 s to write 77 characters; the fallback took 1.5 s); the repair
loop was handed those timeouts and rewrote three working activities until the workflow no longer validated; a
scenario expected ``decision.outcome`` where the activity returns ``decision.outcome_code``; the agent's prompt named
a few fields while its instructions required whole records; and a template's ``| abs`` was reported "not produced".

The agent runtime is a fake client with per-model delays; the engine, the step runs and the repairs are stubbed."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from types import SimpleNamespace

import pytest

import app.providers.errors  # noqa: F401 - imported up front: a first import in a thread outlasts the short hedge
from app.config import Settings, settings
from app.core import model_speed
from app.core.context import PipelineContext
from app.core.specs import CapabilitySpec, CodeNeed, CodeRequirement, WorkflowSpec
from app.layers.workflow import verify_layers as vl
from app.services.workflow_engine import agent_call, failures
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep

OWN, FB = "agent-large", "agent-quick"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    """Model-speed state and agent profiles start empty; the agent hedge is short enough to observe."""
    model_speed.reset()
    agent_call._profiles.clear()
    monkeypatch.setattr(settings, "AGENT_HEDGE_SECONDS", 0.3, raising=False)
    monkeypatch.setattr(settings, "AGENT_FALLBACK_MODEL", FB, raising=False)
    yield
    model_speed.reset()
    agent_call._profiles.clear()


def _answer(text):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


class _Runtime:
    """``client.agents`` (get, complete) and ``client.chat.complete``. ``own`` and ``fallback`` are lists of
    behaviours consumed per call: a number is a delay before answering, an exception is raised."""

    def __init__(self, own, fallback=(0.01,), tools=(), guardrails=()):
        agent_call.forget("a1")  # each fake runtime is a fresh agent profile
        self.own, self.fb = list(own), list(fallback)
        self.agent = {"id": "a1", "model": OWN, "instructions": "Assess the loan.", "tools": list(tools),
                      "guardrails": list(guardrails), "completion_args": {"temperature": 0.2}}
        self.own_calls, self.fb_calls, self.gets = [], [], 0
        self._lock = threading.Lock()
        self.agents = SimpleNamespace(get=self._get, complete=self._own)
        self.chat = SimpleNamespace(complete=self._fallback)

    def _get(self, agent_id):
        self.gets += 1
        return self.agent

    def _behave(self, queue, who):
        with self._lock:
            b = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(b, Exception):
            raise b
        time.sleep(b)
        return _answer(who)

    def _own(self, agent_id, messages, timeout_ms=None, **extra):
        self.own_calls.append(messages)
        return self._behave(self.own, "own")

    def _fallback(self, **kwargs):
        self.fb_calls.append(kwargs)
        return self._behave(self.fb, "fallback")


MESSAGES = [{"role": "user", "content": "Assess loan 42"}]


def _complete(rt, trace=None):
    return run(agent_call.complete(rt, "a1", MESSAGES, "assess", trace=trace)).choices[0].message.content


# --------------------------------------------------------------------------- failures and hedging
def test_a_failure_has_a_kind():
    assert failures.kind("The read operation timed out", "agent") == failures.TRANSIENT
    assert failures.kind("Error code: 503 - service unavailable") == failures.TRANSIENT
    assert failures.kind("Blocked by guardrail: pii") == failures.GUARDRAIL
    assert failures.kind("Execution timed out after 30s", "tool") == failures.DESIGN  # its own code, not the model
    assert failures.kind("KeyError: 'amount'", "tool") == failures.DESIGN
    assert failures.kind("") == failures.DESIGN
    assert failures.describe("429 Too Many Requests") == "the model service was rate limited"
    assert failures.describe("The read operation timed out") == "the model did not answer in time"


def test_a_silent_agent_model_is_raced_against_the_same_agent_on_the_fallback_model():
    rt = _Runtime(own=[2.0], fallback=[0.05])
    trace = {}
    started = time.monotonic()
    assert _complete(rt, trace) == "fallback"
    assert time.monotonic() - started < 2.0 + 0.5  # the thread finishes, but the answer came from the fallback
    assert trace["fallback"] is True and trace["model"] == FB
    sent = rt.fb_calls[0]
    assert sent["model"] == FB and sent["messages"][0] == {"role": "system", "content": "Assess the loan."}
    assert sent["messages"][1:] == MESSAGES and sent["temperature"] == 0.2
    assert model_speed.skipped(OWN)
    rt2 = _Runtime(own=[0.01])
    assert _complete(rt2) == "fallback" and rt2.own_calls == []  # skipped: the fallback goes first


def test_an_agent_that_answers_in_time_runs_on_its_own_model():
    rt = _Runtime(own=[0.05])
    trace = {}
    assert _complete(rt, trace) == "own" and rt.fb_calls == [] and trace == {}
    assert model_speed.expected(OWN) < 1


def test_a_timeout_falls_back_and_a_refusal_does_not():
    rt = _Runtime(own=[TimeoutError("The read operation timed out")])
    assert _complete(rt) == "fallback"
    model_speed.reset()
    rt = _Runtime(own=[ValueError("Blocked by guardrail: violence_and_threats")])
    with pytest.raises(ValueError, match="Blocked by guardrail"):
        _complete(rt)
    assert rt.fb_calls == []


def test_an_agent_with_built_in_connectors_is_retried_on_its_own_model():
    rt = _Runtime(own=[TimeoutError("The read operation timed out"), 0.01], tools=[{"type": "connector"}])
    assert _complete(rt) == "own"
    assert len(rt.own_calls) == 2 and rt.fb_calls == []  # not portable to a plain model call
    rt = _Runtime(own=[TimeoutError("timed out"), 0.01], tools=[{"type": "function", "function": {"name": "f"}}])
    assert _complete(rt) == "fallback"  # function tools travel with it


def test_the_fallback_carries_the_agents_guardrails_and_can_be_turned_off(monkeypatch):
    prof = {"model": OWN, "instructions": "Be careful.", "tools": [{"type": "function"}],
            "guardrails": [{"block_on_error": True, "moderation_llm_v2": {"custom_category_thresholds": {"pii": 0.4}}}],
            "completion_args": {"temperature": 0.1, "max_tokens": 300, "unrelated": 1}}
    kwargs = agent_call.fallback_kwargs(prof, FB, MESSAGES, 5000)
    assert kwargs["guardrails"] and kwargs["tools"] == prof["tools"]
    assert (kwargs["temperature"], kwargs["max_tokens"], kwargs["timeout_ms"]) == (0.1, 300, 5000)
    assert "unrelated" not in kwargs
    assert agent_call.fallback_model(FB) == settings.AGENT_MODEL_SMALL  # never "falls back" to itself
    monkeypatch.setattr(settings, "AGENT_FALLBACK_MODEL", "off", raising=False)
    assert agent_call.fallback_model(OWN) is None
    rt = _Runtime(own=[0.5])
    assert _complete(rt) == "own" and rt.gets == 0 and rt.fb_calls == []  # waits for its own model


# --------------------------------------------------------------------------- model health
def test_an_agent_is_not_created_on_a_model_that_is_not_answering(monkeypatch):
    from app.layers.workflow.provisioning_layer import _responsive_model

    monkeypatch.setattr(model_speed, "PROBE_SECONDS", 0.1)
    monkeypatch.setattr(settings, "AGENT_MODEL_HEALTH_CHECK", True, raising=False)
    delays = {OWN: 0.4, FB: 0.01}
    probed = []

    def probe(**kwargs):
        probed.append(kwargs["model"])
        time.sleep(delays.get(kwargs["model"], 0.01))
        return _answer('{"reply": "Hello Alex."}')

    ctx = PipelineContext(query="q", client=SimpleNamespace(chat=SimpleNamespace(complete=probe)))
    model, note = run(_responsive_model(ctx, OWN))
    assert (model, probed) == (FB, [OWN, FB])
    assert note.startswith(f"{OWN} is answering too slowly right now") and f"using {FB} instead" in note
    assert model_speed.skipped(OWN)
    run(_responsive_model(ctx, FB))
    assert probed == [OWN, FB]  # a recent probe is reused
    monkeypatch.setattr(settings, "AGENT_MODEL_HEALTH_CHECK", False, raising=False)
    assert run(_responsive_model(ctx, OWN)) == (OWN, "")


def test_a_model_that_keeps_losing_is_paused_for_longer_each_time():
    model_speed.strike(OWN, 40, "lost", decisive=True)
    first = model_speed.snapshot()[OWN]["skipped_for"]
    model_speed._stats[OWN]["open_until"] = 0  # the pause runs out
    model_speed.strike(OWN, 40, "lost again", decisive=True)
    second = model_speed.snapshot()[OWN]["skipped_for"]
    assert 895 <= first <= 900 and 1795 <= second <= 1800
    for _ in range(6):
        model_speed._stats[OWN]["open_until"] = 0
        model_speed.strike(OWN, 40, "lost", decisive=True)
    assert model_speed.snapshot()[OWN]["skipped_for"] <= model_speed.MAX_OPEN_SECONDS


def test_the_default_agent_model_is_the_measured_fast_one():
    from app import config

    fields = Settings.model_fields
    # The deployed instance's Settings (2026-12-17): agents default to Gemini 4 Argon.
    assert fields["DEFAULT_AGENT_MODEL"].default == "gemini-4-argon" == config.MODEL_LARGE
    assert fields["AGENT_HEDGE_SECONDS"].default == 40 and fields["AGENT_CALL_TIMEOUT_SECONDS"].default == 180
    assert fields["AGENT_MODEL_HEALTH_CHECK"].default is True


# --------------------------------------------------------------------------- templates and inputs
def test_template_filters_are_applied_not_reported_missing():
    from app.services.workflow_engine.step_runners import substitute_double_brackets

    variables = {"step_calc_output": {"delta": -12.5, "rate": 3.14159, "name": "ada"}}
    missing = []
    text = ("Change {{ step_calc_output.delta | abs }}, rate {{step_calc_output.rate | round(2)}}, "
            "{{step_calc_output.name|upper}}, note {{step_calc_output.note | default('none')}}")
    assert substitute_double_brackets(text, variables, missing) == "Change 12.5, rate 3.14, ADA, note none"
    assert missing == []
    assert substitute_double_brackets("{{step_x_output.y | abs}}", {}, missing) == "{{step_x_output.y | abs}}"
    assert missing == ["step_x_output.y | abs"]


def test_an_agent_step_is_handed_its_whole_input_records():
    from app.services.workflow_engine.step_runners import input_records_block

    loan = {"amount": 250000, "term_years": 25, "applicant": {"name": "Ada", "income": 52000}}
    variables = {"step_load_output": json.dumps({"loan": loan})}
    missing = []
    block = input_records_block({"loan": "{{step_load_output.loan}}", "rates": "{{step_rates_output.rates}}"},
                                variables, missing)
    assert block.startswith("\n\n## Input records (complete")
    body = block.split("```json\n", 1)[1].split("\n```", 1)[0]
    assert json.loads(body) == {"loan": loan}  # the whole record, not the few fields the prompt names
    assert block.endswith("Not available: rates ({{step_rates_output.rates}})")
    assert missing == ["{{step_rates_output.rates}}"]
    assert input_records_block(None, variables) == ""


def test_the_data_contract_decides_an_agents_input_records():
    from app.layers.workflow.dataflow_layer import DataFlowLayer

    ctx = PipelineContext(query="q", client=None)
    ctx.workflow_spec = WorkflowSpec(goal="g", data_contract={
        "records": [{"name": "application", "origin": "run_input", "schema": {"type": "object"}},
                    {"name": "loan", "origin": "load", "schema": {"type": "object"}},
                    {"name": "assessment", "origin": "assess", "schema": {"type": "object", "properties": {
                        "decision": {"type": "string"}}}}],
        "bindings": [{"capability_id": "load", "produces": "loan", "consumes": ["application"]},
                     {"capability_id": "assess", "produces": "assessment", "consumes": ["application", "loan"]}]},
        capabilities=[CapabilitySpec(id="assess", name="Assess", kind="agent")])
    steps = [{"id": "load", "type": "tool", "config": {"tool_name": "load_loan"}},
             {"id": "assess", "type": "agent", "config": {"agent_id": "a1"}}]
    DataFlowLayer()._apply_contract(ctx, steps, [])
    cfg = steps[1]["config"]
    assert cfg["input_records"] == {"application": "{{application}}", "loan": "{{step_load_output.loan}}"}
    assert cfg["output_schema"]["required"] == ["assessment"]
    assert steps[0]["config"]["arguments"] == {"application": "{{application}}"}


# --------------------------------------------------------------------------- repair
def _definition(errors=False):
    steps = [WorkflowStep(id="a", type="agent", next_steps=["b"],
                          config={"agent_id": "x", "query_template": "Assess {{amount}}",
                                  "output_schema": {"type": "object", "properties": {"decision": {
                                      "type": "object", "properties": {"outcome_code": {"type": "string"},
                                                                       "reason": {"type": "string"}}}}}}),
             WorkflowStep(id="b", type="agent", config={"agent_id": "y", "query_template": "Tell {{amount}}"}
                          if not errors else {})]
    return WorkflowDefinition(name="loan", entry_step="a", steps=steps,
                              input_schema=[{"name": "amount", "type": "number", "required": True}])


def test_expectations_must_name_fields_the_step_returns():
    scenarios = [{"name": "Small", "expectations": [
        {"path": "step_a_output.decision.outcome", "equals": "approve"},
        {"path": "step_a_output.decision.reason", "exists": True},
        {"path": "step_a_output.score", "min": 1},
        {"path": "step_b_output.text", "exists": True}]}]
    notes = vl.check_expectation_paths(_definition(), {}, scenarios)
    assert [e["path"] for e in scenarios[0]["expectations"]] == [
        "step_a_output.decision.outcome_code", "step_a_output.decision.reason", "step_b_output.text"]
    assert notes == ["Small: 'step_a_output.decision.outcome' → 'step_a_output.decision.outcome_code'",
                     "Small: dropped 'step_a_output.score' — the step does not return that field"]


def test_a_step_the_model_did_not_answer_counts_as_inconclusive_and_unreached_steps_are_not_failures(monkeypatch):
    from app.services.workflow_engine import engine
    from app.services.workflow_engine.models import StepResult, WorkflowRun

    async def execute(name, payload, execution_id=None, wait_for_result=True):
        return WorkflowRun(execution_id=execution_id, workflow_name=name, status="FAILED", variables={
            "step_a_output": {"decision": {"outcome_code": "approve"}}}, step_results=[
            StepResult(step_id="a", status="completed", output={"decision": {"outcome_code": "approve"}}),
            StepResult(step_id="b", status="failed", error="The read operation timed out")])

    monkeypatch.setattr(engine, "execute_workflow", execute)
    ctx = PipelineContext(query="q", client=None)
    ctx.workflow_spec = WorkflowSpec(goal="g")
    vl._set_definition(ctx, _definition())
    out = run(vl.run_scenario(ctx, "loan", {"name": "Small", "input": {"amount": 1}, "expectations": [
        {"path": "step_a_output.decision.outcome_code", "equals": "approve"},
        {"path": "step_b_output.text", "exists": True}]}))
    assert out["inconclusive"] and out["transient_steps"] == ["b"] and out["hard_problems"] == []
    assert out["unreached"] == 1 and out["expectation_misses"] == [] and not out["passed"]
    assert vl.design_problems(out) == []


def _outcome(name, passed=False, transient=(), hard=(), completed=1, misses=()):
    return {"name": name, "passed": passed, "problems": list(hard), "transient_problems": list(transient),
            "hard_problems": list(hard), "expectation_misses": list(misses), "inconclusive": bool(transient) and not hard,
            "steps_completed": completed, "execution_id": f"x-{name}", "failed_steps": []}


@pytest.fixture
def verify(monkeypatch):
    """``run_verification`` over scripted outcomes; the engine is in memory and every repair is recorded."""
    from app.services.workflow_engine import engine

    state = {"outcomes": {}, "runs": 0, "repairs": [], "saved": [], "repaired": None}

    async def run_scenario(ctx, name, scenario):
        state["runs"] += 1
        return state["outcomes"][scenario["name"]].pop(0)

    async def repair(ctx, name, parent, round_no, failed):
        state["repairs"].append([o["name"] for o in failed])
        if state["repaired"] is None:
            return {"applied": False}
        vl._set_definition(ctx, state["repaired"])
        return {"applied": True}

    monkeypatch.setattr(vl, "run_scenario", run_scenario)
    monkeypatch.setattr(vl, "repair", repair)
    monkeypatch.setattr(vl, "TRANSIENT_WAIT", 0.0)
    monkeypatch.setattr(engine, "save_workflow", lambda d: state["saved"].append(d) or d.name)
    monkeypatch.setattr(settings, "WORKFLOW_DRY_RUN_REPAIRS", 1, raising=False)
    monkeypatch.setattr(settings, "WORKFLOW_DRY_RUN_TRANSIENT_RETRIES", 2, raising=False)
    ctx = PipelineContext(query="q", client=None)
    ctx.workflow_spec = WorkflowSpec(goal="g")
    vl._set_definition(ctx, _definition())
    ctx.metadata[vl.SCENARIOS_KEY] = [{"name": "Small", "input": {"amount": 1}, "expectations": []}]
    state["ctx"] = ctx
    return state


TIMEOUT = "Step 'b' failed: The read operation timed out"


def test_a_step_the_model_did_not_answer_is_run_again_not_repaired(verify):
    verify["outcomes"] = {"Small": [_outcome("Small", transient=[TIMEOUT]), _outcome("Small", passed=True, completed=2)]}
    result = run(vl.run_verification(verify["ctx"]))
    assert result["passed"] and verify["runs"] == 2 and verify["repairs"] == []


def test_a_model_that_never_answers_leaves_the_workflow_untouched(verify):
    verify["outcomes"] = {"Small": [_outcome("Small", transient=[TIMEOUT]) for _ in range(3)]}
    before = vl._definition(verify["ctx"])
    result = run(vl.run_verification(verify["ctx"]))
    assert verify["runs"] == 3 and verify["repairs"] == [] and verify["saved"] == []
    assert result["inconclusive"] == 1 and not result["passed"]
    assert "Only transient failures remain — the model service did not answer; nothing to repair." in \
        result["expectation_notes"]
    assert vl._definition(verify["ctx"]) is before


def test_a_repair_that_does_not_help_is_undone(verify):
    repaired = _definition()
    repaired.description = "repaired"
    verify["repaired"] = repaired
    verify["outcomes"] = {"Small": [_outcome("Small", hard=["Step 'a' output: decision missing"], completed=1),
                                    _outcome("Small", hard=["Step 'a' output: decision missing"], completed=1)]}
    result = run(vl.run_verification(verify["ctx"]))
    assert verify["repairs"] == [["Small"]] and result["rolled_back"] == 1
    assert "Repair 1 undone — it did not improve the test results" in result["expectation_notes"]
    assert vl._definition(verify["ctx"]).description == "" and verify["saved"][-1].description == ""


def test_a_repair_that_gets_further_is_kept(verify):
    repaired = _definition()
    repaired.description = "repaired"
    verify["repaired"] = repaired
    verify["outcomes"] = {"Small": [_outcome("Small", hard=["Step 'a' failed: KeyError"], completed=1),
                                    _outcome("Small", hard=["Step 'b' failed: KeyError"], completed=2)]}
    result = run(vl.run_verification(verify["ctx"]))
    assert result["rolled_back"] == 0 and vl._definition(verify["ctx"]).description == "repaired"
    assert result["scenarios"][0]["steps_completed"] == 2


def test_a_repair_that_breaks_validation_is_undone_before_anything_runs(verify):
    verify["repaired"] = _definition(errors=True)
    verify["outcomes"] = {"Small": [_outcome("Small", hard=["Step 'a' failed: KeyError"])]}
    result = run(vl.run_verification(verify["ctx"]))
    assert verify["runs"] == 1  # the broken repair was never dry-run
    assert "Repair 1 undone — it added validation errors" in result["expectation_notes"]
    assert vl._errors(vl._definition(verify["ctx"])) == 0 and result["rolled_back"] == 1


def test_the_repair_is_told_only_about_design_faults(verify):
    verify["ctx"].metadata[vl.SCENARIOS_KEY].append({"name": "Big", "input": {"amount": 2}, "expectations": []})
    verify["outcomes"] = {"Small": [_outcome("Small", transient=[TIMEOUT]) for _ in range(3)],
                          "Big": [_outcome("Big", hard=["Step 'a' failed: KeyError: 'amount'"])]}
    run(vl.run_verification(verify["ctx"]))
    assert verify["repairs"] == [["Big"]]
    text = vl._instruction([_outcome("Small", transient=[TIMEOUT]),
                            _outcome("Big", hard=["Step 'a' failed: KeyError: 'amount'"], misses=[
                                {"path": "step_a_output.decision", "why": "missing"}])])
    assert "timed out" not in text and "Scenario 'Small'" not in text
    assert "Scenario 'Big':\n- Step 'a' failed: KeyError: 'amount'\n- step_a_output.decision: missing" in text


def test_an_example_off_the_contract_is_left_out_when_enough_remain():
    from app.layers.codegen.profiles import _hold_to_contract

    contract = {"input_schema": {"type": "object", "required": ["amount"], "properties": {"amount": {"type": "number"}}},
                "output_schema": {"type": "object", "properties": {"payment": {"type": "number"}}}}
    good = [{"input": {"amount": 100}, "output": {"payment": 5.0}}, {"input": {"amount": 200}, "output": {"payment": 9.9}}]
    off = {"input": {"amount": "lots"}, "output": {"payment": 1.0}}
    need = CodeNeed(purpose="activity", origin="workflow", intent="price", contract=contract)
    req = CodeRequirement(name="price", examples=[good[0], off, good[1]])
    assert _hold_to_contract(need, req) == [] and req.examples == good
    assert req.input_schema == contract["input_schema"] and req.output_schema == contract["output_schema"]
    short = CodeRequirement(name="price", examples=[good[0], off])
    issues = _hold_to_contract(need, short)
    assert issues and "worked example 2 input does not match the data contract" in issues[0]
    assert short.examples == [good[0], off]  # too few left: the author is asked to fix it instead
