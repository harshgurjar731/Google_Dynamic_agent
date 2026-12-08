"""The verification ladder rejects code the old harness accepted (vacuous, wrong, wrongly shaped, nondeterministic
code) and accepts correct code. Uses the samples and the real sandbox."""
from __future__ import annotations

import pytest

from app.synthesis.profiles import get_profile
from app.synthesis.spec import SynthesisSpec
from app.synthesis.testplan import EXPECT_ERROR, EXPECT_SUCCESS
from app.synthesis.verifiers import values_match, verify_candidate
from tests.samples import ALWAYS_REJECTS, GOOD_GST, GOOD_WORD_COUNT, TOOL_SPEC, WRONG_RATE_GST, WRONG_SHAPE_GST, gst_spec


def _verify(spec, code, llm_inputs=None):
    profile = get_profile(spec.purpose)
    plan = profile.build_test_plan(spec, llm_inputs or [])
    return verify_candidate(spec, profile, plan, code), plan


# --------------------------------------------------------------------------- activities
def test_a_correct_activity_verifies():
    verdict, plan = _verify(gst_spec(), GOOD_GST)
    assert verdict.ok and verdict.stage == "verified" and verdict.cases_passed == len(plan.cases)
    origins = {c.origin for c in plan.cases}
    assert {"example", "schema_full", "boundary", "missing_required"} <= origins
    examples = [c for c in plan.cases if c.origin == "example"]
    assert all(c.expect == EXPECT_SUCCESS and c.check_repeat and c.expected for c in examples)
    assert [c.expect for c in plan.cases if c.origin == "missing_required"] == [EXPECT_ERROR]


def test_vacuous_code_is_rejected():
    verdict, _ = _verify(gst_spec(), ALWAYS_REJECTS)
    assert not verdict.ok and verdict.stage == "contract" and verdict.fault == "code"
    assert "expected success, got error 'validation_error'" in verdict.diagnostic


def test_wrong_values_are_an_example_mismatch():
    verdict, _ = _verify(gst_spec(), WRONG_RATE_GST)
    assert not verdict.ok and verdict.stage == "example_mismatch"
    first = verdict.mismatches[0]
    assert first["case_id"] == "example_1" and first["expected"] == {"gst_amount": 18.0, "grand_total": 118.0}
    assert first["actual"] == {"gst_amount": 15.0, "grand_total": 115.0}
    assert "data.gst_amount: expected 18.0, got 15.0" in verdict.diagnostic


def test_a_wrong_output_shape_fails_the_output_schema():
    verdict, _ = _verify(gst_spec(), WRONG_SHAPE_GST)
    assert not verdict.ok and verdict.stage == "output_schema" and "'grand_total' is a required property" in \
        verdict.diagnostic


def test_nondeterminism_is_caught():
    counter = GOOD_GST.replace('DEFAULT_RATE = 0.18', 'DEFAULT_RATE = 0.18\nCALLS = [0]').replace(
        '        gst = round(subtotal * rate, 2)\n',
        '        gst = round(subtotal * rate, 2)\n        CALLS[0] += 1\n').replace(
        '"grand_total": round(subtotal + gst, 2)}', '"grand_total": round(subtotal + gst, 2), "call": CALLS[0]}')
    verdict, _ = _verify(gst_spec(), counter)
    assert not verdict.ok and verdict.stage == "determinism" and "two runs with the same input differed" in \
        verdict.diagnostic


def test_a_missing_required_input_must_give_an_error_envelope():
    lenient = GOOD_GST.replace('        if raw is None or raw == "":\n'
                               '            return {"status": "error", "error_type": "validation_error", '
                               '"message": "subtotal is required"}\n',
                               '        if raw is None or raw == "":\n            raw = 0\n')
    assert lenient != GOOD_GST
    verdict, _ = _verify(gst_spec(), lenient)
    assert not verdict.ok and verdict.stage == "negative" and "missing_subtotal" in verdict.diagnostic


# --------------------------------------------------------------------------- agent tools
def test_a_tool_with_llm_inputs_verifies():
    spec = SynthesisSpec.from_request(**TOOL_SPEC)
    verdict, plan = _verify(spec, GOOD_WORD_COUNT, [{"text": "The quick brown fox"}])
    assert verdict.ok and not plan.weak
    realistic = next(c for c in verdict.cases if c.origin == "llm")
    assert realistic.actual["data"] == {"words": 4, "characters": 19}


def test_a_tool_without_valid_inputs_has_a_weak_plan():
    plan = get_profile("tool").build_test_plan(SynthesisSpec.from_request(**TOOL_SPEC), [])
    assert plan.weak and all(c.expect != EXPECT_SUCCESS for c in plan.cases)


# --------------------------------------------------------------------------- HTTP tools
RATE_SPEC = {
    "name": "get_exchange_rate",
    "description": "Look up the latest exchange rate between two currencies.",
    "purpose": "tool",
    "kind": "http",
    "api_details": "GET https://api.example.com/latest?base=<base> returns {\"rates\": {\"<code>\": <rate>}}.",
    "parameters": {"base": {"type": "string", "description": "Base currency code."},
                   "target": {"type": "string", "description": "Target currency code."}},
    "required": ["base", "target"],
    "http_fixtures": [{"for_input": {"base": "GBP", "target": "USD"}, "json": {"rates": {"USD": 1.27, "EUR": 1.17}}}],
}

RATE_CODE = '''import requests

REQUEST_TIMEOUT = 15
URL = "https://api.example.com/latest"


def run(**kwargs) -> dict:
    base, target = kwargs.get("base"), kwargs.get("target")
    if not base or not target:
        return {"status": "error", "error_type": "validation_error", "message": "base and target are required"}
    try:
        resp = requests.get(URL, params={"base": base}, timeout=REQUEST_TIMEOUT)
    except requests.exceptions.RequestException as e:
        return {"status": "error", "error_type": "network_error", "message": str(e)}
    if resp.status_code != 200:
        return {"status": "error", "error_type": "http_error", "message": f"HTTP {resp.status_code}"}
    try:
        rate = PARSE
    except (ValueError, KeyError, TypeError) as e:
        return {"status": "error", "error_type": "parse_error", "message": f"unexpected response: {e}"}
    return {"status": "success", "data": {"base": base, "target": target, "rate": rate}, "source": URL}
'''


def test_an_http_tool_may_report_transport_errors_under_the_stub():
    spec = SynthesisSpec.from_request(**RATE_SPEC)
    code = RATE_CODE.replace("PARSE", 'resp.json()["rates"][target]')
    verdict, plan = _verify(spec, code, [{"base": "GBP", "target": "JPY"}])  # not in the recorded response
    assert verdict.ok
    by_id = {c.case_id: c for c in verdict.cases}
    assert by_id["fixture_1"].actual["data"] == {"base": "GBP", "target": "USD", "rate": 1.27}
    assert by_id["realistic_1"].actual["error_type"] == "parse_error"  # a mismatch other inputs may have
    assert get_profile("tool").sandbox_options(spec).http_stub and not get_profile("tool").sandbox_options(
        spec).block_network


def test_broken_parsing_fails_the_fixture_case():
    spec = SynthesisSpec.from_request(**RATE_SPEC)
    verdict, _ = _verify(spec, RATE_CODE.replace("PARSE", 'resp.json()["rate"]'))
    assert not verdict.ok and verdict.stage == "contract"
    assert "fixture_1" in verdict.diagnostic and "parse_error" in verdict.diagnostic


# --------------------------------------------------------------------------- values_match
@pytest.mark.parametrize("expected,actual,ok", [
    (18.0, 18, True),
    (45.09, 45.0900000001, True),
    (45.09, 45.094, True),  # compared at the example's precision
    (45.09, 45.1, False),
    (1, True, False),  # a boolean is not a number
    (True, True, True),
    ("GBP", " GBP ", True),
    ("GBP", "USD", False),
    ("The claim was approved because the policy covers storm damage", "Approved: storm damage is covered", True),
    ("long enough sentence of six words", "", False),
    ({"a": 1}, {"a": 1, "extra": 2}, True),  # extra keys are allowed
    ({"a": 1, "b": 2}, {"a": 1}, False),
    ([1, 2], [1, 2, 3], False),
    ([{"x": 1.5}], [{"x": 1.5}], True),
    (None, None, True),
    (None, 0, False),
])
def test_values_match(expected, actual, ok):
    assert (values_match(expected, actual) is None) is ok
