"""Condition and transform steps run in the same scope they are checked against (expression_sandbox)."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.services.workflow_engine import expression_sandbox as sb
from app.services.workflow_engine import step_runners
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep
from app.services.workflow_engine.validation import validate_workflow


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- transforms
def test_statements_using_round_and_max_run():
    # The recorded failure: `round` was missing from the old sandbox, and the code assigned `output`.
    code = ("scores = variables['step_score_output']['scores']\n"
            "best = max(scores)\n"
            "output = {'best': best, 'average': round(sum(scores) / len(scores), 2)}")
    assert sb.check_transform(code) is None
    assert sb.run_transform(code, {"step_score_output": {"scores": [61, 74, 90]}}) == {"best": 90,
                                                                                       "average": 75.0}


def test_a_single_expression_is_the_output():
    code = "{'total': sum(x['amount'] for x in variables['lines'])}"
    assert sb.check_transform(code) is None
    assert sb.run_transform(code, {"lines": [{"amount": 2}, {"amount": 3}]}) == {"total": 5}


def test_a_json_string_upstream_output_is_readable():
    upstream = json.dumps({"applicant": {"income": 52000}})
    assert sb.run_transform("variables['step_a_output']['applicant']['income']", {"step_a_output": upstream}) == 52000
    # json.loads on an already-parsed record returns it unchanged.
    assert sb.run_transform("json.loads(variables['step_a_output'])['applicant']", {"step_a_output": upstream}) == {
        "income": 52000}
    assert sb.structured({"t": "[1, 2]", "bad": "{not json}", "n": 3}) == {"t": [1, 2], "bad": "{not json}", "n": 3}


def test_comprehension_and_loop_names_are_bound():
    code = ("limit = 100\n"
            "big = [x for x in variables['xs'] if x > limit]\n"
            "count = 0\n"
            "for item in big:\n"
            "    count += 1\n"
            "output = {'big': big, 'count': count}")
    assert sb.check_transform(code) is None
    assert sb.run_transform(code, {"xs": [50, 150, 300]}) == {"big": [150, 300], "count": 2}


def test_mappings_are_the_starting_output():
    assert sb.run_transform("output['x'] = 2", {}, {"x": 1, "y": 3}) == {"x": 2, "y": 3}


# --------------------------------------------------------------------------- checking
@pytest.mark.parametrize("code, problem", [
    ("", "transform code is empty"),
    ("import os\noutput = 1", "imports are not allowed"),
    ("output = (lambda x: x)(1)", "'lambda' is not allowed"),
    ("output = variables.__class__", "dunder attribute '__class__' is not allowed"),
    ("output = __import__('os')", "dunder name '__import__' is not allowed"),
    ("output = open('f')", "uses 'open', which the sandbox does not have"),
    ("x = 1", "statements must assign the result to `output`"),
    ("output = (", "syntax error on line 1"),
])
def test_the_check_rejects_what_would_fail_at_run_time(code, problem):
    found = sb.check_transform(code)
    assert found is not None and found.startswith(problem)


def test_what_the_check_rejects_really_fails_at_run_time():
    with pytest.raises(NameError):
        sb.run_transform("output = open('f')", {})
    with pytest.raises(Exception):
        sb.run_transform("__import__('os')", {})


# --------------------------------------------------------------------------- conditions
def test_condition_builtins_work_and_are_checked():
    assert sb.eval_condition("len([1, 2]) > 1 and round(2.6) == 3 and null is None and true") is True
    assert sb.check_condition("{{step_a_output.score}} >= 70 and len({{items}}) > 0") is None
    assert sb.check_condition("") == "the expression is empty"
    assert sb.check_condition("score > 70").startswith("uses 'score'")
    assert sb.check_condition("x = 1").startswith("not a single Python expression")
    assert sb.check_condition("__import__('os')") == "dunder name '__import__' is not allowed"


# --------------------------------------------------------------------------- validation
def _definition(*steps):
    return WorkflowDefinition(name="sandboxed", entry_step=steps[0]["id"], steps=[WorkflowStep(**s) for s in steps])


def _issues(result, step):
    return {(i.code, i.severity) for i in result.issues if i.step_id == step}


def test_validation_reports_transform_and_condition_problems():
    result = validate_workflow(_definition(
        {"id": "t", "type": "transform", "config": {"transform_code": "x = 1"}, "next_steps": ["c"]},
        {"id": "c", "type": "condition", "config": {"expression": "score > 70", "true_step": "t2",
                                                    "false_step": "t2"}},
        {"id": "t2", "type": "transform", "config": {}},
    ))
    assert ("transform.cannot_run", "error") in _issues(result, "t")
    assert ("condition.cannot_evaluate", "error") in _issues(result, "c")
    assert ("transform.empty", "error") in _issues(result, "t2")

    ok = validate_workflow(_definition(
        {"id": "t", "type": "transform", "config": {"transform_code": "{'n': round(1.5)}"}, "next_steps": ["c"]},
        {"id": "c", "type": "condition", "config": {"expression": "{{step_t_output.n}} > 1", "true_step": "t",
                                                    "false_step": "t"}},
    ))
    assert not _issues(ok, "t") and not [i for i in _issues(ok, "c") if i[0].startswith("condition.cannot")]


# --------------------------------------------------------------------------- runners
def test_the_runners_use_the_sandbox():
    cond = WorkflowStep(id="c", type="condition", config={
        "expression": "{{step_a_output.score}} >= 70 and {{flag}}", "true_step": "yes", "false_step": "no"})
    res = run(step_runners.run_condition_step(cond, {"step_a_output": {"score": 82}, "flag": "true"}))
    assert res.status == "completed" and res.output == {"condition_result": True, "next_step": "yes"}

    res = run(step_runners.run_condition_step(cond, {"step_a_output": {"score": 10}, "flag": True}))
    assert res.output["next_step"] == "no"

    bad = WorkflowStep(id="c2", type="condition", config={"expression": "open('x')", "true_step": "y"})
    assert run(step_runners.run_condition_step(bad, {})).status == "failed"
    bad.config["fallback_step"] = "safe"
    assert run(step_runners.run_condition_step(bad, {})).output == {"condition_result": False, "next_step": "safe"}

    transform = WorkflowStep(id="t", type="transform", config={
        "mappings": {"name": "$customer"},
        "transform_code": "output = {**output, 'score': round(max(variables['step_a_output']['scores']) / 10)}"})
    res = run(step_runners.run_transform_step(transform, {"customer": "Acme",
                                                          "step_a_output": '{"scores": [44, 87]}'}))
    assert res.status == "completed" and res.output == {"name": "Acme", "score": 9}

    broken = WorkflowStep(id="t2", type="transform", config={"transform_code": "output = open('x')"})
    res = run(step_runners.run_transform_step(broken, {}))
    assert res.status == "failed" and res.error.startswith("Transform failed:")
