"""Agent templates get every input their capability declares, and a legend of what they are handed."""
from __future__ import annotations

from app.core.specs import CapabilitySpec
from app.layers.workflow.template_context import LEGEND_MARKER, add_value_legend, ensure_capability_inputs

OBJ = "object"

# From the SME equipment finance run: the run-input record holds the internal credit file.
INPUTS = [{"name": "application", "type": "object", "description": "The finance application",
           "schema": {"type": OBJ, "properties": {
               "amount": {"type": "number", "description": "Amount requested in GBP"},
               "internal_credit_file": {"type": OBJ, "description": "The bank's own credit file"}}}}]


def _steps():
    return [
        {"id": "affordability", "type": "tool", "description": "Affordability check",
         "config": {"tool_name": "calc_affordability"}, "next_steps": ["credit_risk"]},
        {"id": "credit_risk", "type": "agent", "description": "Assess credit risk",
         "config": {"query_template": "Assess the credit risk.\n\n{{step_affordability_output}}"},
         "next_steps": ["policy"]},
        {"id": "policy", "type": "agent", "description": "Check the lending policy",
         "config": {"query_template": "Check the policy.\n\nRisk: {{step_credit_risk_output.risk_score}}\n"
                                      "Application: {{application}}"},
         "next_steps": []},
    ]


ACTIVITIES = {"calc_affordability": {"name": "calc_affordability", "output_schema": {"type": OBJ, "properties": {
    "dscr": {"type": "number", "description": "Debt service coverage ratio"},
    "affordable": {"type": "boolean", "description": "Whether the repayments are affordable"}}}}}


def _caps(**inputs):
    return [CapabilitySpec(id="affordability", name="Affordability check", kind="activity", outputs=["dscr"]),
            CapabilitySpec(id="credit_risk", name="Credit risk", kind="agent",
                           inputs=inputs.get("credit_risk", []), outputs=["risk_score"]),
            CapabilitySpec(id="policy", name="Policy", kind="agent", inputs=inputs.get("policy", []))]


def test_a_missing_capability_input_is_wired_from_the_run_input_record():
    steps = _steps()
    notes = ensure_capability_inputs(steps, _caps(credit_risk=["internal_credit_file"]), INPUTS, ACTIVITIES)
    template = steps[1]["config"]["query_template"]
    assert "Also provided:\n\nInternal credit file:\n{{internal_credit_file}}" not in template
    # 'internal_credit_file' is not a run-input name, so it is read from the single run-input record.
    assert "{{application.internal_credit_file}}" in template
    assert [(n["code"], n["step_id"]) for n in notes] == [("dataflow.input_wired", "credit_risk")]
    assert "make sure every run provides it" in notes[0]["message"]


def test_an_input_produced_upstream_is_wired_from_that_step():
    steps = _steps()
    steps[1]["config"]["query_template"] = "Assess the credit risk."
    notes = ensure_capability_inputs(steps, _caps(credit_risk=["dscr"]), INPUTS, ACTIVITIES)
    assert "{{step_affordability_output.dscr}}" in steps[1]["config"]["query_template"]
    assert notes[0]["code"] == "dataflow.input_wired" and "run input" not in notes[0]["message"]


def test_inputs_already_referenced_are_left_alone():
    steps = _steps()
    before = steps[2]["config"]["query_template"]
    notes = ensure_capability_inputs(steps, _caps(policy=["risk_score", "application"]), INPUTS, ACTIVITIES)
    assert steps[2]["config"]["query_template"] == before
    assert notes == []


def test_an_unbound_input_without_a_record_is_reported():
    steps = _steps()
    before = steps[1]["config"]["query_template"]
    notes = ensure_capability_inputs(steps, _caps(credit_risk=["bureau_report"]), [], ACTIVITIES)
    assert steps[1]["config"]["query_template"] == before
    assert [(n["code"], n["severity"]) for n in notes] == [("dataflow.input_unbound", "warning")]
    assert "bureau_report" in notes[0]["message"]


def test_wiring_is_idempotent():
    steps = _steps()
    caps = _caps(credit_risk=["internal_credit_file"])
    ensure_capability_inputs(steps, caps, INPUTS, ACTIVITIES)
    once = steps[1]["config"]["query_template"]
    assert ensure_capability_inputs(steps, caps, INPUTS, ACTIVITIES) == []
    assert steps[1]["config"]["query_template"] == once


def test_the_value_legend_explains_agent_and_activity_values():
    steps = _steps()
    agents = {"credit_risk": {"output_schema": {"type": OBJ, "properties": {
        "risk_score": {"type": "integer", "minimum": 0, "maximum": 100,
                       "description": "Risk score, higher is riskier (not a credit score)"}}}}}
    changed = add_value_legend(steps, agents, ACTIVITIES, INPUTS)
    assert changed == 2

    credit = steps[1]["config"]["query_template"]
    assert LEGEND_MARKER in credit
    assert "- dscr: Debt service coverage ratio" in credit

    policy = steps[2]["config"]["query_template"]
    # The policy agent is told the risk score's meaning and range, so it is not read as a credit score.
    assert "- risk_score: Risk score, higher is riskier (not a credit score); range 0–100" in policy
    assert "- application: The finance application" in policy
    assert "- application.amount: Amount requested in GBP" in policy

    # Idempotent: a template that already has a legend is not given another.
    assert add_value_legend(steps, agents, ACTIVITIES, INPUTS) == 0
    assert policy.count(LEGEND_MARKER) == 1


def test_an_agent_without_a_schema_is_described_by_its_contract():
    steps = _steps()
    steps[1]["config"]["output_contract_detail"] = "A short memo with a recommendation."
    add_value_legend(steps, {}, ACTIVITIES, [])
    assert "- step_credit_risk_output: A short memo with a recommendation." in steps[2]["config"]["query_template"]


def test_a_wired_input_lands_before_an_existing_legend():
    steps = _steps()
    add_value_legend(steps, {}, ACTIVITIES, INPUTS)
    ensure_capability_inputs(steps, _caps(credit_risk=["internal_credit_file"]), INPUTS, ACTIVITIES)
    template = steps[1]["config"]["query_template"]
    assert template.index("Also provided:") < template.index(LEGEND_MARKER)
