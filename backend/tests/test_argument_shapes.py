"""Plan-time check of activity arguments against each activity's input schema (workflow_engine.argument_shapes).

Built from the SME equipment finance workflow, where `annual_turnover` versus `annual_turnover_gbp`, and an
`underwriter_review` record missing required fields, passed validation but failed the run.
"""
from __future__ import annotations

from app.services.workflow_engine.argument_shapes import (
    catalog_from_inventory, catalog_from_listing, check_argument_shapes)

APPLICATION = {
    "type": "object",
    "properties": {"business_name": {"type": "string"}, "annual_turnover": {"type": "number"},
                   "equipment_cost": {"type": "number"}},
    "required": ["business_name", "annual_turnover"],
}

AFFORDABILITY_INPUT = {
    "type": "object",
    "properties": {
        "financials": {"type": "object",
                       "properties": {"annual_turnover_gbp": {"type": "number"}, "equipment_cost_gbp": {"type": "number"}},
                       "required": ["annual_turnover_gbp", "equipment_cost_gbp"]},
        "review": {"type": "object",
                   "properties": {"underwriter": {"type": "string"}, "decision": {"type": "string"},
                                  "notes": {"type": "string"}},
                   "required": ["underwriter", "decision"]},
        "term_months": {"type": "integer"},
    },
    "required": ["financials", "term_months"],
}

ACTIVITIES = {"affordability_calculation": {"input": AFFORDABILITY_INPUT, "output": {"type": "object"}, "version": "1"}}


def _definition(arguments, steps_before=None, tool="affordability_calculation", config_extra=None):
    cfg = {"tool_name": tool, "arguments": arguments}
    cfg.update(config_extra or {})
    return {
        "input_schema": [{"name": "application", "schema": APPLICATION}, {"name": "term", "type": "integer"},
                         {"name": "comment", "type": "string"}],
        "steps": list(steps_before or []) + [{"id": "afford", "type": "tool", "config": cfg}],
    }


def _codes(issues):
    return [(i["field"], i["code"]) for i in issues]


# --------------------------------------------------------------------------- whole records
def test_a_whole_upstream_record_with_other_field_names_is_an_error():
    issues = check_argument_shapes(_definition({"financials": "{{application}}", "term_months": "{{term}}"}), ACTIVITIES)
    fields = [i["field"] for i in issues]
    assert "arguments.financials.annual_turnover_gbp" in fields
    assert "arguments.financials.equipment_cost_gbp" in fields
    assert all(i["severity"] == "error" and i["code"] == "dataflow.argument_shape" for i in issues)
    assert "{{application}}" in issues[0]["message"] and "afford" in issues[0]["message"]


def test_an_explicit_mapping_onto_the_parameter_names_passes():
    args = {"financials": {"annual_turnover_gbp": "{{application.annual_turnover}}",
                           "equipment_cost_gbp": "{{input.application.equipment_cost}}"},
            "term_months": "{{term}}"}
    assert check_argument_shapes(_definition(args), ACTIVITIES) == []


def test_a_reference_to_a_field_the_record_lacks_is_left_to_the_contract_check():
    args = {"financials": {"annual_turnover_gbp": "{{application.turnover_typo}}", "equipment_cost_gbp": 1},
            "term_months": 12}
    assert check_argument_shapes(_definition(args), ACTIVITIES) == []


# --------------------------------------------------------------------------- literal and scalar errors
def test_a_literal_record_missing_a_required_field_is_an_error():
    args = {"financials": {"annual_turnover_gbp": 1, "equipment_cost_gbp": 2},
            "review": {"underwriter": "Sam"}, "term_months": 12}
    issues = check_argument_shapes(_definition(args), ACTIVITIES)
    assert _codes(issues) == [("arguments.review.decision", "dataflow.argument_shape")]
    assert "is required by a record with underwriter, decision, notes" in issues[0]["message"]


def test_a_scalar_or_text_where_a_record_is_required_is_an_error():
    issues = check_argument_shapes(_definition({"financials": "{{term}}", "term_months": 12}), ACTIVITIES)
    assert [i["field"] for i in issues] == ["arguments.financials"]
    assert "but {{term}} is a integer" in issues[0]["message"]

    issues = check_argument_shapes(_definition({"financials": 5, "term_months": 12}), ACTIVITIES)
    assert "the literal 5" in issues[0]["message"]

    issues = check_argument_shapes(_definition({"financials": "Turnover {{application.annual_turnover}}",
                                                "term_months": 12}), ACTIVITIES)
    assert "embedded references" in issues[0]["message"]

    issues = check_argument_shapes(_definition({"financials": [1, 2], "term_months": 12}), ACTIVITIES)
    assert "given a list" in issues[0]["message"]

    issues = check_argument_shapes(_definition({"term_months": {"months": 12}}), ACTIVITIES)
    assert issues and "given a record" in issues[0]["message"]


def test_a_missing_required_nested_parameter_is_an_error_and_compatible_scalars_pass():
    review_up = {"id": "review_step", "type": "agent", "config": {"output_schema": {
        "type": "object", "properties": {"underwriter": {"type": "string"}}}}}
    args = {"financials": {"annual_turnover_gbp": "{{application.annual_turnover}}", "equipment_cost_gbp": "12"},
            "review": "{{step_review_step_output}}", "term_months": "{{comment}}"}
    issues = check_argument_shapes(_definition(args, [review_up]), ACTIVITIES)
    # The upstream record has no `decision`; a string into an integer is tolerated (coerced at run time).
    assert [i["field"] for i in issues] == ["arguments.review.decision"]


def test_unknown_sources_are_not_judged():
    untyped_agent = {"id": "summarise", "type": "agent", "config": {"query_template": "Summarise"}}
    args = {"financials": "{{step_summarise_output}}", "review": "{{step_summarise_output.review}}",
            "term_months": "{{workflow_name}}"}
    assert check_argument_shapes(_definition(args, [untyped_agent]), ACTIVITIES) == []
    # An activity with no listed or planned schema is not judged either.
    assert check_argument_shapes(_definition({"x": 1}, tool="unknown_activity"), ACTIVITIES) == []
    # Inputs outside `typed_inputs` are treated as unknown.
    whole = _definition({"financials": "{{application}}", "term_months": 1})
    assert check_argument_shapes(whole, ACTIVITIES, typed_inputs=["term"]) == []


def test_a_planned_requirement_is_used_when_the_activity_is_not_listed():
    planned = {"code_requirement": {"name": "affordability_calculation", "input_schema": AFFORDABILITY_INPUT,
                                    "output_schema": {"type": "object"}}}
    issues = check_argument_shapes(_definition({"financials": "{{application}}", "term_months": 6},
                                               config_extra=planned), {})
    assert {i["field"] for i in issues} == {"arguments.financials.annual_turnover_gbp",
                                           "arguments.financials.equipment_cost_gbp"}
    # A pinned version that is not the listed one prefers the step's own requirement.
    stale = {"affordability_calculation": {"input": {"type": "object", "properties": {"x": {"type": "string"}}},
                                           "version": "2"}}
    pinned = dict(planned, tool_version="3")
    assert check_argument_shapes(_definition({"financials": "{{application}}", "term_months": 6},
                                             config_extra=pinned), stale)


def test_an_upstream_activity_output_is_checked_against_the_next_input():
    upstream = {"id": "completeness", "type": "tool",
                "config": {"tool_name": "application_completeness_check", "arguments": {}}}
    activities = dict(ACTIVITIES, application_completeness_check={
        "input": {"type": "object", "properties": {}},
        "output": {"type": "object", "properties": {"equipment_cost": {"type": "number"},
                                                    "annual_turnover_gbp": {"type": "number"}}}})
    issues = check_argument_shapes(_definition({"financials": "{{step_completeness_output}}", "term_months": 1},
                                               [upstream]), activities)
    assert [i["field"] for i in issues] == ["arguments.financials.equipment_cost_gbp"]


# --------------------------------------------------------------------------- catalog adapters
def test_catalog_from_listing_picks_the_active_version():
    listing = [{"name": "afford", "versions": [
        {"version": "1", "status": "approved", "schema": {"function": {"parameters": {"type": "object",
                                                                                      "properties": {"a": {}}}}}},
        {"version": "2", "is_active": True, "tool_schema": {"parameters": {"type": "object", "properties": {"b": {}}}},
         "output_schema": {"type": "object"}},
        {"version": "3", "status": "pending", "schema": {"type": "object", "properties": {"c": {}}}},
    ]}, {"name": "flat", "version": "7", "schema": {"type": "object", "properties": {"d": {}}}}, {"versions": []}]
    out = catalog_from_listing(listing)
    assert set(out) == {"afford", "flat"}
    assert out["afford"] == {"input": {"type": "object", "properties": {"b": {}}}, "output": {"type": "object"},
                             "version": "2"}
    assert out["flat"]["input"] == {"type": "object", "properties": {"d": {}}} and out["flat"]["version"] == "7"


def test_catalog_from_inventory_wraps_bare_parameters():
    out = catalog_from_inventory([
        {"name": "a", "parameters": {"x": {"type": "string"}}, "version": "1"},
        {"name": "b", "input_schema": {"type": "object", "properties": {"y": {}}}, "output_schema": {"type": "object"}},
        {"name": "c"},
        {"parameters": {"z": {}}},
    ])
    assert out["a"]["input"] == {"type": "object", "properties": {"x": {"type": "string"}}}
    assert out["b"]["output"] == {"type": "object"}
    assert out["c"]["input"] is None
    assert len(out) == 3
