"""A rebuild after a run-time failure carries its feedback to the generator, at the spec level
(``SynthesisSpec.from_request``). Over HTTP, ``SynthesizeRequest`` would have to keep ``feedback`` too; that path is
not covered here (see the open questions)."""
from __future__ import annotations

from app.synthesis.profiles import get_profile
from tests.samples import gst_spec

FEEDBACK = {
    "runtime_error": "TypeError: '<' not supported between instances of 'str' and 'int'",
    "comment": "Subtotals arrive as text like '1,250.00' from the OCR step.",
    "failing_input": {"subtotal": "1,250.00"},
    "unknown_key": "dropped",
}


def test_specs_without_feedback_keep_their_identity():
    plain = gst_spec()
    assert plain.feedback == {}
    for empty in ({}, None, {"previous_code": "def run(**kwargs): ..."}, {"failing_input": {"subtotal": 1}},
                  {"directives": ["   ", ""]}):
        same = gst_spec(feedback=empty)
        assert same.feedback == {} and same.content_hash() == plain.content_hash(), empty


def test_feedback_creates_a_new_identity_and_reaches_the_prompt():
    plain, rebuilt = gst_spec(), gst_spec(feedback=FEEDBACK)
    assert rebuilt.content_hash() != plain.content_hash()
    assert set(rebuilt.feedback) == {"runtime_error", "comment", "failing_input"}  # unknown keys are dropped
    prompt = get_profile("activity").user_prompt(rebuilt)
    assert "## The previous version failed — fix it" in prompt
    assert FEEDBACK["comment"] in prompt and FEEDBACK["runtime_error"] in prompt
    assert '"subtotal": "1,250.00"' in prompt and "Failing input (must now succeed)" in prompt
    assert "The previous version failed" not in get_profile("activity").user_prompt(plain)
    assert gst_spec(feedback={"comment": "use banker's rounding"}).content_hash() != rebuilt.content_hash()


def test_feedback_is_bounded_and_needs_an_error_or_a_comment():
    big = gst_spec(feedback={"runtime_error": "x" * 9000, "comment": "c" * 5000, "previous_code": "p" * 20000})
    assert len(big.feedback["runtime_error"]) == 4000
    assert len(big.feedback["comment"]) == 2000 and len(big.feedback["previous_code"]) == 12000
    assert gst_spec(feedback={"runtime_error": "boom"}).feedback == {"runtime_error": "boom"}
    assert gst_spec(feedback={"comment": "make it faster"}).feedback == {"comment": "make it faster"}
    assert gst_spec(feedback="not a dict").feedback == {}
    round_trip = type(big).from_dict(big.to_dict())
    assert round_trip.feedback == big.feedback and round_trip.content_hash() == big.content_hash()
