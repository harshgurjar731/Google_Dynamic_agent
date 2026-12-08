"""Step arguments are reshaped to a strict activity's input schema at every depth (workflow_engine.conform)."""
from __future__ import annotations

import pytest

from app.services.workflow_engine.conform import argument_problem, argument_problems, conform_arguments

OBJ = "object"
TASK = {"type": OBJ, "required": ["owner", "task", "priority"], "additionalProperties": False,
        "properties": {"owner": {"type": "string"}, "task": {"type": "string"},
                       "priority": {"type": "string", "enum": ["High", "Medium", "Low"]}}}
TASKS = {"type": OBJ, "required": ["tasks"], "properties": {"tasks": {"type": "array", "items": TASK}}}


def _ok(args, params):
    return argument_problems(args, params) == []


# --------------------------------------------------------------------------- grouping
def test_a_grouped_object_becomes_records_with_an_owner_and_a_priority():
    grouped = {"Alice": {"high": ["Fix the login"], "low": ["Tidy the docs"]}, "Bob": {"medium": ["Review PR"]}}
    args, notes = conform_arguments({"tasks": grouped}, TASKS)
    assert args["tasks"] == [
        {"task": "Fix the login", "owner": "Alice", "priority": "High"},
        {"task": "Tidy the docs", "owner": "Alice", "priority": "Low"},
        {"task": "Review PR", "owner": "Bob", "priority": "Medium"},
    ]
    assert _ok(args, TASKS)
    assert any("grouped object flattened into a list of 3 (group keys kept as owner, priority)" in n for n in notes)


def test_priority_without_an_enum_and_the_assignee_field():
    item = {"type": OBJ, "required": ["assignee", "description", "priority"],
            "properties": {"assignee": {"type": "string"}, "description": {"type": "string"},
                           "priority": {"type": "string"}}}
    params = {"type": OBJ, "properties": {"items": {"type": "array", "items": item}}}
    args, _ = conform_arguments({"items": {"Carol": {"urgent": ["Call the bank"]}}}, params)
    assert args["items"] == [{"description": "Call the bank", "assignee": "Carol", "priority": "urgent"}]
    assert _ok(args, params)


def test_string_items_keep_the_group_as_a_label():
    params = {"type": OBJ, "properties": {"lines": {"type": "array", "items": {"type": "string"}}}}
    args, _ = conform_arguments({"lines": {"Risks": ["FX exposure"], "Actions": ["Hedge", "Report"]}}, params)
    assert args["lines"] == ["[Risks] FX exposure", "[Actions] Hedge", "[Actions] Report"]


# --------------------------------------------------------------------------- valid values
def test_valid_values_are_untouched():
    args = {"tasks": [{"owner": "Ann", "task": "Ship", "priority": "High"}]}
    out, notes = conform_arguments(dict(args), TASKS)
    assert out == args and notes == []


def test_an_enum_spelling_is_read_as_the_allowed_value():
    out, notes = conform_arguments({"tasks": [{"owner": "Ann", "task": "Ship", "priority": "high"}]}, TASKS)
    assert out["tasks"][0]["priority"] == "High"
    assert "tasks[0].priority: 'high' read as the allowed value 'High'" in notes


# --------------------------------------------------------------------------- recovering required fields
def test_a_required_field_under_another_spelling_is_recovered():
    out, notes = conform_arguments({"tasks": [{"Owner": "Ann", "task": "Ship", "priority": "Low"}]}, TASKS)
    assert out["tasks"][0] == {"owner": "Ann", "task": "Ship", "priority": "Low"}
    assert any("'owner' taken from 'Owner'" in n for n in notes)
    assert _ok(out, TASKS)


def test_a_required_field_nested_one_level_down_is_recovered():
    params = {"type": OBJ, "properties": {"applicant": {
        "type": OBJ, "required": ["income"], "properties": {"income": {"type": "number"}}}}}
    out, notes = conform_arguments({"applicant": {"financials": {"income": 52000}}}, params)
    assert out["applicant"]["income"] == 52000
    assert any("'income' taken from 'a nested field'" in n for n in notes)


# --------------------------------------------------------------------------- records and upstream marks
def test_a_record_marked_invalid_upstream_is_left_out():
    records = [{"owner": "Ann", "task": "Ship", "priority": "High"},
               {"task": "Unknown owner", "priority": "Low", "is_valid": False, "errors": ["no owner"]}]
    out, notes = conform_arguments({"tasks": records}, TASKS)
    assert out["tasks"] == [records[0]]
    assert "tasks: 1 record(s) marked rejected and missing required fields left out" in notes


def test_an_incomplete_record_not_marked_invalid_is_kept_and_explained():
    records = [{"owner": "Ann", "task": "Ship", "priority": "High"}, {"task": "No owner", "priority": "Low"}]
    out, _ = conform_arguments({"tasks": records}, TASKS)
    assert len(out["tasks"]) == 2  # records are never silently lost
    problem = argument_problem(out, TASKS)
    assert problem.startswith("tasks.1: 'owner' is a required property")
    assert '"No owner"' in problem


def test_every_record_rejected_is_kept_for_the_tool_to_refuse():
    records = [{"task": "a", "status": "invalid"}, {"task": "b", "status": "rejected"}]
    out, _ = conform_arguments({"tasks": records}, TASKS)
    assert out["tasks"] == records


# --------------------------------------------------------------------------- scalar and wrapper shapes
@pytest.mark.parametrize("schema, given, expected", [
    ({"type": "number"}, "£1,250.50", 1250.5),
    ({"type": "integer"}, "42", 42),
    ({"type": "integer"}, 3.0, 3),
    ({"type": "integer"}, {"value": 7}, 7),
    ({"type": "boolean"}, "Yes", True),
    ({"type": "boolean"}, "off", False),
    ({"type": "boolean"}, 1, True),
    ({"type": "string"}, {"text": "hello"}, "hello"),
    ({"type": "string"}, 12, "12"),
    ({"type": "string"}, {"a": 1, "b": 2}, '{"a": 1, "b": 2}'),
    ({"type": "array", "items": {"type": "string"}}, "solo", ["solo"]),
    ({"type": "array", "items": {"type": "string"}}, {"items": ["a", "b"]}, ["a", "b"]),
    ({"type": "array", "items": {"type": "string"}}, '["x", "y"]', ["x", "y"]),
    ({"type": "array", "items": {"type": OBJ, "properties": {"n": {"type": "integer"}}}}, {"n": 1}, [{"n": 1}]),
    ({"type": OBJ, "properties": {"n": {"type": "integer"}}}, [{"n": 2}], {"n": 2}),
    ({"type": OBJ, "properties": {"n": {"type": "integer"}}}, '```json\n{"n": 3}\n```', {"n": 3}),
])
def test_scalar_and_wrapper_shapes(schema, given, expected):
    params = {"type": OBJ, "properties": {"v": schema}}
    out, notes = conform_arguments({"v": given}, params)
    assert out["v"] == expected
    assert _ok(out, params)


@pytest.mark.parametrize("schema, given", [
    ({"type": "integer"}, 2.5),
    ({"type": "number"}, "about ten"),
    ({"type": "boolean"}, "maybe"),
    ({"type": "number"}, True),
])
def test_no_safe_reshape_leaves_the_value_for_the_tool_to_refuse(schema, given):
    params = {"type": OBJ, "properties": {"v": schema}}
    out, notes = conform_arguments({"v": given}, params)
    assert out["v"] == given and notes == []
    assert argument_problems(out, params)


def test_optional_nulls_are_left_out_and_required_ones_kept():
    params = {"type": OBJ, "required": ["a"], "properties": {"a": {"type": "string"}, "b": {"type": "string"},
                                                             "c": {"type": ["string", "null"]}}}
    out, notes = conform_arguments({"a": None, "b": None, "c": None}, params)
    assert out == {"a": None, "c": None}
    assert notes == ["b: null left out (the field is optional)"]


def test_non_dict_inputs_pass_through():
    assert conform_arguments("text", TASKS) == ("text", [])
    assert conform_arguments({"x": 1}, None) == ({"x": 1}, [])
    assert argument_problem({"x": 1}, None) == ""
