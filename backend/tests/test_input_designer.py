"""The workflow input designer (workflow_inputs.designer) and InputSchemaLayer. No Google Cloud calls: `_Client` is a
fake model behind the real `decide`."""
from __future__ import annotations

import asyncio
import copy
import json
from types import SimpleNamespace

from app.core.context import PipelineContext
from app.core.specs import CapabilitySpec, WorkflowSpec
from app.layers.workflow.input_schema_layer import InputSchemaLayer
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep
from app.workflow_inputs import designer, run_input

SCORE_INPUT = {"type": "object", "required": ["applicant", "term_months"], "properties": {
    "applicant": {"type": "object", "required": ["name", "turnover"], "description": "The applicant",
                  "properties": {"name": {"type": "string"}, "turnover": {"type": "number", "minimum": 0}}},
    "term_months": {"type": "integer", "minimum": 6, "maximum": 84},
    "product": {"type": "string", "enum": ["Lease", "Hire purchase"]},
    "start": {"type": "string", "format": "date"},
}}
CATALOGUE = [{"name": "score_application", "input_schema": SCORE_INPUT}]


def run(coro):
    return asyncio.run(coro)


async def _next(ctx):
    return ctx


def _steps():
    return [
        {"id": "score", "type": "tool", "next_steps": ["review"], "config": {
            "tool_name": "score_application",
            "arguments": {"applicant": "{{applicant}}", "term_months": "{{term}}", "product": "{{product}}",
                          "start": "{{start_date}}"}}},
        {"id": "review", "type": "agent", "config": {
            "query_template": "Review {{step_score_output.score}} for {{applicant.name}}; note {{risk_notes}}"}},
    ]


# --------------------------------------------------------------------------- binding
def test_a_bound_input_takes_the_activity_parameters_type_and_nested_schema():
    out = designer.finalise_input_schema([{"name": "applicant", "type": "string"}, {"name": "term"}], _steps(),
                                         "score", catalogue=CATALOGUE)
    by = {f["name"]: f for f in out}
    applicant = by["applicant"]
    assert applicant["type"] == "object"
    assert applicant["schema"]["required"] == ["name", "turnover"]
    assert applicant["schema"]["properties"]["turnover"] == {"type": "number", "minimum": 0}
    assert by["term"]["type"] == "integer" and by["term"]["min"] == 6 and by["term"]["max"] == 84
    assert run_input.check_value(applicant, applicant["example"]) == []


def test_an_enum_comes_from_the_activity_and_examples_match_case_insensitively():
    out = designer.finalise_input_schema([{"name": "product", "example": "hire PURCHASE"}], _steps(), "score",
                                         catalogue=CATALOGUE)
    product = next(f for f in out if f["name"] == "product")
    assert product["enum"] == ["Lease", "Hire purchase"] and product["example"] == "Hire purchase"
    start = next(f for f in out if f["name"] == "start_date")
    assert start["format"] == "date"  # JSON Schema "date" maps to the run check's date format


# --------------------------------------------------------------------------- discovery
def test_inputs_nobody_declared_are_discovered_with_inferred_types():
    steps = _steps() + [{"id": "gate", "type": "condition", "config": {"expression": "{{credit_score}} >= 600"}}]
    steps[1]["next_steps"] = ["gate"]
    out = designer.finalise_input_schema([], steps, "score", catalogue=CATALOGUE,
                                         step_outputs={"score": ["score"], "review": ["summary"]})
    by = {f["name"]: f for f in out}
    assert set(by) == {"applicant", "term", "product", "start_date", "risk_notes", "credit_score"}
    assert by["credit_score"]["type"] == "number"  # compared with a number in a condition
    assert by["risk_notes"]["type"] == "string"
    assert all(f["required"] for f in out)


def test_without_known_agent_outputs_a_later_reference_is_not_assumed_to_be_an_input():
    steps = [{"id": "draft", "type": "agent", "next_steps": ["send"], "config": {"query_template": "Draft {{topic}}"}},
             {"id": "send", "type": "agent", "config": {"query_template": "Send {{letter_text}}"}}]
    assert [f["name"] for f in designer.finalise_input_schema([], steps, "draft")] == ["topic"]
    # Once the agent's outputs are known, an unproduced name is an input.
    out = designer.finalise_input_schema([], steps, "draft", step_outputs={"draft": ["letter"]})
    assert [f["name"] for f in out] == ["topic", "letter_text"]


# --------------------------------------------------------------------------- examples and normalisation
def test_every_example_passes_the_run_check_and_together_they_form_one_payload():
    definition = WorkflowDefinition(name="finance", entry_step="score", steps=[WorkflowStep(**s) for s in _steps()],
                                    input_schema=designer.finalise_input_schema(
                                        [{"name": "amount", "type": "number", "min": 1000, "max": 5000},
                                         {"name": "contact", "type": "string", "format": "e-mail"},
                                         {"name": "tags", "type": "list", "items": "integer"},
                                         {"name": "urgent", "type": "bool", "example": "yes"}],
                                        _steps(), "score", catalogue=CATALOGUE))
    payload = designer.example_payload_of(definition.input_schema)
    assert set(payload) == {f["name"] for f in definition.input_schema}
    assert run_input.check(definition, payload) == []
    assert 1000 <= payload["amount"] <= 5000
    assert payload["urgent"] is True and all(isinstance(t, int) for t in payload["tags"])


def test_labels_types_and_required_are_normalised():
    f = designer.finalise_field({"name": "annualTurnover_gbp", "type": "Decimal", "required": "optional",
                                 "min": 900, "max": 10})
    assert f["label"] == "Annual turnover gbp" and f["type"] == "number" and f["required"] is False
    assert f["min"] == 10 and f["max"] == 900  # swapped bounds
    assert designer.finalise_field({"name": "bad name"}) is None
    assert designer.finalise_field({"name": "x", "type": "string", "enum": [1, 2, 2]})["enum"] == ["1", "2"]


def test_finalise_is_idempotent():
    once = designer.finalise_input_schema([{"name": "notes"}], _steps(), "score", catalogue=CATALOGUE)
    twice = designer.finalise_input_schema(copy.deepcopy(once), _steps(), "score", catalogue=CATALOGUE)
    assert twice == once


def test_file_inputs_keep_no_example():
    f = designer.finalise_field({"name": "statement", "type": "document", "example": "x.pdf", "schema": {}})
    assert f["type"] == "file" and "example" not in f and "schema" not in f
    assert designer.example_payload_of([f]) == {}


# --------------------------------------------------------------------------- runs and saving
def test_the_nested_schema_is_enforced_on_a_run():
    definition = WorkflowDefinition(name="finance", entry_step="score", steps=[WorkflowStep(**s) for s in _steps()])
    definition.input_schema = designer.finalise_input_schema([], _steps(), "score", catalogue=CATALOGUE)
    payload = designer.example_payload_of(definition.input_schema)
    payload["applicant"] = {"name": "Acme"}  # turnover missing
    problems = run_input.check(definition, payload)
    assert any("'turnover' is a required property" in p for p in problems)


def test_finalise_definition_works_on_the_saved_object(monkeypatch):
    monkeypatch.setattr(designer, "registry_catalogue", lambda: CATALOGUE)
    definition = WorkflowDefinition(name="finance", entry_step="score", steps=[WorkflowStep(**s) for s in _steps()],
                                    input_schema=[{"name": "applicant", "type": "string"}])
    assert designer.finalise_definition(definition) is True
    assert definition.input_schema[0]["type"] == "object"
    assert designer.finalise_definition(definition) is False  # nothing left to change
    as_dict = {"steps": _steps(), "entry_step": "score", "input_schema": []}
    assert designer.finalise_definition(as_dict) is True and as_dict["input_schema"]


# --------------------------------------------------------------------------- the layer
class _Client:
    """A fake model: answers every JSON decision with a scripted reply, or fails."""

    def __init__(self, reply=None, fail=False):
        self.reply = reply
        self.fail = fail
        self.calls = []
        self.chat = SimpleNamespace(complete=self.complete)

    def complete(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise RuntimeError("model unavailable")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(self.reply)))])


def _ctx(client):
    ctx = PipelineContext(query="Assess equipment finance", client=client)
    ctx.workflow_spec = WorkflowSpec(goal="Assess equipment finance", workflow_name="finance",
                                     capabilities=[CapabilitySpec(id="score", outputs=["score"]),
                                                   CapabilitySpec(id="review", outputs=["summary"])])
    ctx.workflow_spec.inventory = {"activities": CATALOGUE}
    ctx.workflow_spec.dag = {"steps": _steps(), "entry_step": "score",
                             "input_schema": [{"name": "applicant"}, {"name": "term"}]}
    return ctx


def test_the_layer_cannot_rename_retype_or_invent_inputs():
    reply = {"properties": {
        "applicant": {"type": "string", "label": "The applicant", "description": "Who applies"},
        "term": {"type": "string", "label": "Loan term", "example": "36"},
        "invented_field": {"type": "string"},
    }, "required": ["applicant", "term"], "example_payload": {"term": 36}, "reasoning": "Records are bound."}
    client = _Client(reply)
    ctx = _ctx(client)
    run(InputSchemaLayer().process(ctx, _next))
    assert client.calls, "the model was asked"
    schema = {f["name"]: f for f in ctx.workflow_spec.dag["input_schema"]}
    assert "invented_field" not in schema
    assert schema["applicant"]["type"] == "object"  # the binding wins over the model's type
    assert schema["applicant"]["label"] == "The applicant"
    assert schema["term"]["type"] == "integer" and schema["term"]["example"] == 36
    assert {"product", "start_date", "risk_notes"} <= set(schema)  # discovered, not invented
    assert ctx.workflow_spec.rationale["input_schema"] == "Records are bound."
    event = [e for e in ctx.events if e.event == "input_schema"][-1]
    assert event.data["example_payload"]["term"] == 36


def test_the_fallback_still_produces_an_accurate_schema():
    ctx = _ctx(_Client(fail=True))
    run(InputSchemaLayer().process(ctx, _next))
    schema = {f["name"]: f for f in ctx.workflow_spec.dag["input_schema"]}
    assert schema["applicant"]["type"] == "object" and schema["term"]["type"] == "integer"
    assert all("example" in f for f in schema.values())
    assert ctx.layer_summary("input_schema") == f"{len(schema)} input(s)."


# --------------------------------------------------------------------------- the recording's raw_application
def test_nested_bindings_and_prompt_reads_are_declared_on_the_input_record():
    steps = [
        {"id": "affordability", "type": "tool", "next_steps": ["notes"], "config": {
            "tool_name": "affordability_calculation",
            "arguments": {"term": "{{raw_application.loan_term_months}}",
                          "amount": "{{raw_application.amount_gbp}}"},
            "code_requirement": {"name": "affordability_calculation", "input_schema": {
                "type": "object", "required": ["term", "amount"],
                "properties": {"term": {"type": "integer", "minimum": 12}, "amount": {"type": "number"}}}}}},
        {"id": "notes", "type": "agent", "config": {
            "query_template": "Write notes for {{raw_application.business_name}} ({{raw_application.sector}})"}},
    ]
    out = designer.finalise_input_schema([{"name": "raw_application", "type": "object"}], steps, "affordability")
    record = out[0]
    props = record["schema"]["properties"]
    assert props["loan_term_months"]["type"] == "integer" and props["loan_term_months"]["minimum"] == 12
    assert props["amount_gbp"]["type"] == "number"
    assert set(record["schema"]["required"]) == {"loan_term_months", "amount_gbp"}
    assert {"business_name", "sector"} <= set(props)  # read by the prompt: declared, optional
    assert run_input.check_value(record, record["example"]) == []
    assert isinstance(record["example"]["loan_term_months"], int)
