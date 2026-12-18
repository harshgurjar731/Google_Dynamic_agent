"""A rebuild follows the user's instructions, generated code is prompted for run-time robustness, and the
settings definitions are complete. Specs are built in-process (like ``test_feedback_rebuild``), so ``feedback``
being dropped at the HTTP schema would not be caught here."""
from __future__ import annotations

import pytest

from app import runtime_settings
from app.llm import client as llm_client
from app.llm import routes
from app.services.execution_service import coerce_arguments
from app.synthesis.prompts import common
from app.synthesis.prompts.repair import repair_request
from app.synthesis.profiles import get_profile
from app.synthesis.spec import SynthesisSpec, Verdict
from tests.samples import TOOL_SPEC, gst_spec

DIRECTIVES = ["Accept subtotals written with thousands separators", "Return gst_amount before grand_total"]


# --------------------------------------------------------------------------- directives
def test_directives_survive_normalisation_and_count_as_feedback():
    spec = gst_spec(feedback={"directives": DIRECTIVES + ["  ", 7, "x" * 900] + [f"d{i}" for i in range(20)]})
    kept = spec.feedback["directives"]
    assert kept[:2] == DIRECTIVES and len(kept) == 12 and len(kept[2]) == 500  # blanks and non-text dropped
    assert spec.content_hash() != gst_spec().content_hash()
    assert gst_spec(feedback={"directives": DIRECTIVES}).feedback == {"directives": DIRECTIVES}


@pytest.mark.parametrize("purpose", ["activity", "tool"])
def test_the_users_instructions_lead_the_system_prompt(purpose):
    spec = gst_spec(purpose=purpose, feedback={"directives": DIRECTIVES, "comment": "It broke on OCR output."})
    prompt = get_profile(purpose).system_prompt(spec, None)
    head = prompt.index("USER'S INSTRUCTIONS — MANDATORY")
    assert head < prompt.index("RETURN ENVELOPE") and head < prompt.index("ROBUSTNESS")
    assert f"[ ] 1. {DIRECTIVES[0]}" in prompt and f"[ ] 2. {DIRECTIVES[1]}" in prompt
    assert "The user's own words:\nIt broke on OCR output." in prompt


def test_the_comment_is_the_checklist_when_no_directives_were_given():
    spec = gst_spec(feedback={"comment": "Round half up, not to even."})
    assert common.directives_of(spec) == ["Round half up, not to even."]
    prompt = get_profile("activity").system_prompt(spec, None)
    assert "[ ] 1. Round half up, not to even." in prompt and "The user's own words" not in prompt


def test_there_is_no_instructions_section_without_feedback():
    assert "USER'S INSTRUCTIONS" not in get_profile("activity").system_prompt(gst_spec(), None)
    assert common.user_instructions(gst_spec()) == ""


def test_every_repair_round_restates_the_instructions():
    spec = gst_spec(feedback={"directives": DIRECTIVES})
    text = repair_request(spec, Verdict(ok=False, stage="example_mismatch", diagnostic="example_1 differs"))
    assert "The user's instructions still apply" in text and all(f"- {d}" in text for d in DIRECTIVES)
    assert "example_1 differs" in text and "recompute it following the specification" in text
    assert "instructions still apply" not in repair_request(gst_spec(), Verdict(ok=False, stage="static"))


def test_generated_code_is_prompted_for_run_time_robustness():
    prompt = get_profile("activity").system_prompt(gst_spec(), None)
    for must in ("optional fields that are absent or None", "division by zero", '"1,250.50"',
                 "never index kwargs directly", "isinstance(x, bool)` BEFORE int/float"):
        assert must in prompt, must


# --------------------------------------------------------------------------- plans
def test_the_failing_input_is_a_must_succeed_case_but_an_invalid_one_is_not_planned():
    profile = get_profile("activity")
    plan = profile.build_test_plan(gst_spec(feedback={"runtime_error": "boom", "failing_input": {"subtotal": 99.5}}))
    failed = next(c for c in plan.cases if c.case_id == "failed_input")
    assert failed.expect == "success" and failed.kwargs == {"subtotal": 99.5} and failed.check_repeat
    invalid = profile.build_test_plan(gst_spec(feedback={"runtime_error": "boom", "failing_input": {"subtotal": -3}}))
    assert "failed_input" not in {c.case_id for c in invalid.cases}
    already = profile.build_test_plan(gst_spec(feedback={"runtime_error": "boom", "failing_input": {"subtotal": 100}}))
    assert "failed_input" not in {c.case_id for c in already.cases}  # it is a worked example already


def test_activities_always_ask_for_realistic_inputs():
    many = gst_spec(examples=[{"input": {"subtotal": n}, "output": {"gst_amount": round(n * 0.18, 2),
                                                                    "grand_total": round(n * 1.18, 2)}}
                              for n in (1, 2, 3)])
    assert get_profile("activity").wants_llm_cases(many)
    tool = SynthesisSpec.from_request(**{**TOOL_SPEC, "examples": [{"input": {"text": "a"}}, {"input": {"text": "b"}}]})
    assert not get_profile("tool").wants_llm_cases(tool)  # a tool with two examples does not


def test_regression_inputs_are_cases_every_rebuild_must_pass():
    regs = [{"subtotal": 12.5}, {"subtotal": 12.5}, {"subtotal": "not a number"}, {"subtotal": 7, "gst_rate": 0.05}]
    spec = gst_spec(regression_inputs=regs)
    assert spec.regression_inputs == [{"subtotal": 12.5}, {"subtotal": "not a number"}, {"subtotal": 7, "gst_rate": 0.05}]
    assert spec.content_hash() != gst_spec().content_hash()
    plan = get_profile("activity").build_test_plan(spec)
    regression = [c for c in plan.cases if c.origin == "regression"]
    assert [c.kwargs for c in regression] == [{"subtotal": 12.5}, {"subtotal": 7, "gst_rate": 0.05}]  # schema-valid only
    assert all(c.expect == "success" for c in regression)
    assert len(gst_spec(regression_inputs=[{"subtotal": i} for i in range(30)]).regression_inputs) == 20


# --------------------------------------------------------------------------- models and policy
@pytest.mark.parametrize("message,rejected", [
    ("400 INVALID_ARGUMENT: thinking_level is not supported for this model", True),
    ("Thinking budget is invalid for gemini-3.5-flash-lite", True),
    ("reasoning_effort unsupported", True),
    ("429 RESOURCE_EXHAUSTED", False),
    ("thinking about it", False),
])
def test_rejected_effort_messages_are_recognised(message, rejected):
    assert llm_client._rejects_effort(RuntimeError(message)) is rejected


def test_code_jobs_reason_on_the_fast_model_with_a_different_fallback():
    for role in routes.CODE_ROLES:
        route = routes.route_for(role)
        assert route.model == routes.PRIMARY and route.reasoning_effort == "high", role
        assert route.fallback_model and route.fallback_model != route.model, role
    fallback = routes.route_for("runtime_fallback")
    assert fallback.model == routes.PRIMARY and fallback.fallback_model == routes.FALLBACK


def test_the_deployed_settings_are_the_tool_service_defaults(monkeypatch):
    """The deployed instance's Settings page (2026-12-17) are the code defaults."""
    from app.config import Settings

    assert routes.PRIMARY == "gemini-4-neon" and routes.FALLBACK == "gemini-4-argon"
    assert all(r.timeout_ms == 1_800_000 for r in routes._ROUTES.values())
    keys = {"TOOL_MODEL_HEDGE_SECONDS": 600, "SYNTHESIS_WALL_CLOCK_SECONDS": 7200, "SYNTHESIS_WORKERS": 7,
            "AUTO_APPROVE_DYNAMIC_TOOLS": True, "SANDBOX_TIMEOUT_SECONDS": 153, "SANDBOX_MEMORY_MB": 3202}
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    s = Settings(_env_file=None)
    for key, value in keys.items():
        assert getattr(s, key) == value, key


def test_the_strict_policy_accepts_thousands_separators_and_currency_signs():
    schema = gst_spec().input_schema
    strict = get_profile("activity").runtime_policy()
    assert strict.lenient_inputs is False and strict.allow_fallback is False
    for text, value in (("1,250.50", 1250.5), ("£1,250", 1250), ("-$3.5", -3.5), (" 42 ", 42)):
        assert coerce_arguments({"subtotal": text}, schema, strict.lenient_inputs) == {"subtotal": value}, text
    assert coerce_arguments({"subtotal": "twelve"}, schema, False) == {"subtotal": "twelve"}  # left for validation
    assert coerce_arguments({"subtotal": 5, "gst_rate": None}, schema, False) == {"subtotal": 5}


# --------------------------------------------------------------------------- settings
def test_every_numeric_setting_has_bounds_and_effects():
    numeric = [d for d in runtime_settings.all_defs() if d.type in ("int", "float")]
    assert numeric
    for d in numeric:
        assert d.minimum is not None and d.maximum is not None and d.minimum < d.maximum, d.key
        assert d.low_effect and d.high_effect, d.key
    keys = {d.key for d in runtime_settings.all_defs()}
    for role in routes._ROUTES:
        assert {f"ROUTE_{role.upper()}_{f}" for f in ("MODEL", "EFFORT", "TIMEOUT_MS", "FALLBACK")} <= keys
