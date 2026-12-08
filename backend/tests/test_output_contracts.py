"""Agent steps produce, and readers find, the fields later steps reference (workflow_engine.output_contracts)."""
from __future__ import annotations

import json

from app.layers.codegen.layers import clean_checks
from app.services.workflow_engine import output_contracts as oc
from app.services.workflow_engine import step_runners as sr
from app.services.workflow_engine.models import WorkflowStep


def _steps():
    return [
        WorkflowStep(id="assess", type="agent", config={"query_template": "Assess {{input.application}}"}),
        WorkflowStep(id="score", type="tool", config={
            "tool_name": "affordability_score",
            "arguments": {"income": "{{step_assess_output.monthly_income}}",
                          "debts": "{{ step_assess_output.monthly_debts }}"}}),
        WorkflowStep(id="letter", type="agent", config={
            "query_template": "Write to {{step_assess_output.applicant_name}} about {{step_score_output.score}}"}),
    ]


# --------------------------------------------------------------------------- attachment
def test_an_agent_step_is_told_the_fields_read_from_it():
    steps = oc.attach_output_contracts(_steps())
    assess, score, letter = steps
    assert assess.config["output_fields"] == ["applicant_name", "monthly_debts", "monthly_income"]
    assert "output_fields" not in score.config  # only agent steps are told
    assert "output_fields" not in letter.config  # nothing reads from the last step
    instruction = oc.contract_instruction(assess.config["output_fields"])
    assert '"applicant_name", "monthly_debts", "monthly_income"' in instruction
    assert "no wrapper object" in instruction


def test_existing_output_fields_are_kept_and_not_duplicated():
    steps = _steps()
    steps[0].config["output_fields"] = ["monthly_income", "risk_band"]
    oc.attach_output_contracts(steps)
    assert steps[0].config["output_fields"] == ["monthly_income", "risk_band", "applicant_name", "monthly_debts"]


def test_a_step_reading_itself_is_not_a_contract():
    steps = [WorkflowStep(id="loop", type="agent", config={"query_template": "{{step_loop_output.count}}"})]
    assert oc.referenced_fields(steps) == {}


def test_requirements_instruction():
    assert oc.requirements_instruction(None) == ""
    assert oc.requirements_instruction(["", None]) == ""
    text = oc.requirements_instruction([f"rule {i}" for i in range(20)])
    assert text.startswith("REQUIREMENTS")
    assert "- rule 11" in text and "- rule 12" not in text  # capped at 12


# --------------------------------------------------------------------------- extraction and lookup
def test_nested_json_after_prose_is_extracted():
    text = 'I reviewed the application. Result: {"decision": {"outcome": "approve", "limit": 5000}, "ok": true} Thanks.'
    assert oc.extract_json_object(text) == {"decision": {"outcome": "approve", "limit": 5000}, "ok": True}
    fenced = "Here you go:\n```json\n{\"a\": 1}\n```"
    assert oc.extract_json_object(fenced) == {"a": 1}
    assert oc.extract_json_object("no json here") is None
    assert oc.extract_json_object(None) is None


def test_the_object_with_the_wanted_fields_wins():
    text = ('Inputs were {"applicant": "A", "notes": "a long note that makes this object the largest one by far"}. '
            'Answer: {"score": 71, "band": "B"}')
    assert oc.extract_json_object(text, wanted=["score", "band"]) == {"score": 71, "band": "B"}
    # Without wanted fields the largest object wins.
    assert "applicant" in oc.extract_json_object(text)


def test_a_field_is_found_through_another_spelling_and_a_wrapper():
    assert oc.find_field({"monthlyIncome": 10}, "monthly_income") == 10
    assert oc.find_field({"Monthly-Income": 10}, "monthly_income") == 10
    assert oc.find_field({"result": {"monthly_income": 10}}, "monthly_income") == 10
    assert oc.find_field({"data": [{"x": 1}, {"score": 3}]}, "score") == 3
    # Ambiguous: two nested matches is not a find.
    assert oc.find_field({"a": {"score": 1}, "b": {"score": 2}}, "score") is oc.MISSING
    assert oc.find_field("text", "score") is oc.MISSING
    assert oc.find_field({"other": 1}, "score") is oc.MISSING


def test_lookup_resolves_agent_text_with_a_wrapped_field():
    variables = {"step_assess_output": 'Done. ```json\n{"result": {"monthly_income": 4200}}\n```'}
    assert sr._lookup("step_assess_output.monthly_income", variables) == 4200
    assert sr._lookup("step_assess_output.missing_field", variables) is sr._MISSING
    assert sr._lookup("step_other_output.x", variables) is sr._MISSING
    assert sr._lookup("input.amount", {"amount": 5}) == 5


def test_lookup_keeps_an_identifier_typed_record_whole():
    # `type` here is an identifier kind, not a JSON Schema type: the record is data.
    record = {"value": "AB123456C", "type": "national_id"}
    variables = {"step_x_output": {"id_document": record,
                                   "income": {"value": 4200, "type": "number", "description": "monthly income"},
                                   "total": {"value": {"amount": 3}, "type": "object"}}}
    assert sr._lookup("step_x_output.id_document", variables) == record
    missing: list = []
    assert sr._resolve_value("{{step_x_output.id_document}}", variables, missing) == record
    # A real schema echo still gives its value, as an argument and when walked into.
    assert sr._resolve_value("{{step_x_output.income}}", variables, missing) == 4200
    assert sr._lookup("step_x_output.total.amount", variables) == 3
    assert missing == []


# --------------------------------------------------------------------------- error hint
def test_the_error_hint_lists_what_the_step_returned():
    variables = {"step_assess_output": json.dumps({"income": 1, "debts": 2}), "step_loose_output": "just prose"}
    hint = sr._produced_fields_hint(
        ["step_assess_output.monthly_income", "step_assess_output.monthly_debts", "step_missing_output.x",
         "step_loose_output.y", "input.amount"], variables)
    assert "'assess' has: income, debts" in hint
    assert hint.count("'assess'") == 1
    assert "'missing' has not run" in hint
    assert "'loose' is str, not an object" in hint
    assert sr._produced_fields_hint(["input.amount"], variables) == ""


# --------------------------------------------------------------------------- checking-activity rules
def test_checking_activity_rules_reach_the_agent_whose_output_they_check():
    checks = clean_checks([
        {"code": "no_guarantees", "requirement": "The letter must not promise approval."},
        {"requirement": "The letter must name the applicant."},
        {"code": "empty"},  # no requirement: dropped
        "not a dict",
    ])
    assert checks == [{"code": "no_guarantees", "requirement": "The letter must not promise approval."},
                      {"code": "check_2", "requirement": "The letter must name the applicant."}]
    steps = [
        WorkflowStep(id="draft_letter", type="agent", config={"query_template": "Write the decision letter."}),
        WorkflowStep(id="moderate", type="tool", config={
            "tool_name": "moderate_letter", "arguments": {"letter": "{{step_draft_letter_output}}"},
            "code_requirement": {"name": "moderate_letter", "checks": checks}}),
    ]
    oc.attach_output_contracts(steps)
    assert steps[0].config["output_requirements"] == [c["requirement"] for c in checks]
    assert "output_fields" not in steps[0].config  # the whole output is read, no field contract
    instruction = oc.requirements_instruction(steps[0].config["output_requirements"])
    assert "- The letter must not promise approval." in instruction


def test_clean_checks_caps_and_truncates():
    raw = [{"requirement": "r" * 500, "code": "c" * 200} for _ in range(20)]
    out = clean_checks(raw)
    assert len(out) == 12
    assert len(out[0]["requirement"]) == 300 and len(out[0]["code"]) == 80
    assert clean_checks(None) == [] and clean_checks("x") == []
