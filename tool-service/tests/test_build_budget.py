"""A failed first attempt always gets its repair, and a failure message says what differed. The trigger was
"Output Safety and Delivery", which failed after 1 attempt: one slow model call used the whole time budget, and the
message showed only the tail of an input dump."""
from __future__ import annotations

import time

import pytest

from app.config import settings
from app.synthesis.layers.base import SynthesisContext
from app.synthesis.layers.build import MIN_ATTEMPTS, BuildLoopLayer
from app.synthesis.profiles import get_profile
from app.synthesis.verifiers import values_match
from tests.samples import GOOD_GST, WRONG_RATE_GST, gst_spec


@pytest.fixture
def late_ctx(monkeypatch):
    """An activity build whose time budget is already used up; no oracle (it would ask the model again)."""
    monkeypatch.setattr(settings, "ORACLE_ARBITRATION", False)
    monkeypatch.setattr(settings, "TOOL_SYNTHESIS_MAX_ATTEMPTS", 5)
    spec = gst_spec()
    profile = get_profile("activity")
    ctx = SynthesisContext(spec=spec, profile=profile, session_factory=lambda: None,
                           deadline=time.monotonic() - 1)
    ctx.plan = profile.build_test_plan(spec, [])
    return ctx


def _build(ctx):
    reached = []
    BuildLoopLayer().process(ctx, reached.append)
    return reached


def test_the_first_failure_gets_its_repair_even_past_the_deadline(late_ctx, fake_llm):
    llm = fake_llm(codes=[WRONG_RATE_GST, GOOD_GST])
    assert MIN_ATTEMPTS == 2 and late_ctx.seconds_left() < 0
    assert _build(late_ctx) == [late_ctx]  # verified: the pipeline goes on
    assert late_ctx.result is None and late_ctx.verdict.ok
    assert llm.roles() == ["codegen", "repair"]
    assert [a.ok for a in late_ctx.candidate.attempts] == [False, True]
    repair = llm.calls[1]["messages"][-1]["content"]
    assert "failed verification at the 'example_mismatch' check" in repair and "expected 18.0, got 15.0" in repair


def test_an_out_of_time_failure_says_so_and_leads_with_what_differed(late_ctx, fake_llm):
    llm = fake_llm(codes=[WRONG_RATE_GST, WRONG_RATE_GST, GOOD_GST])
    assert _build(late_ctx) == []
    result = late_ctx.result
    assert result["status"] == "failed" and result["fault"] == "code"
    assert len(llm.calls) == MIN_ATTEMPTS  # then it stopped: no third call
    msg = result["message"]
    assert msg.startswith("Verification failed after 2 attempt(s) (last stage: example_mismatch; stopped: the ")
    assert f"{settings.SYNTHESIS_WALL_CLOCK_SECONDS}s time budget was used up). Failing: example_1 (" in msg
    assert "data.gst_amount: expected 18.0, got 15.0" in msg
    assert msg.index("example_1") < msg.index("example_2")
    assert result["report"]["attempts"] == 2 and result["best_code"]
    assert llm.roles() == ["codegen", "repair"]


@pytest.mark.parametrize("expected,actual,ok", [
    ("Your claim C-1 is approved and the payout of 7,200.00 will be made within five working days.",
     "Claim C-1 approved: 7,200.00 is paid within 5 working days.", True),
    ("Dear customer, we regret to tell you the claim was declined.", "Declined.", True),
    ("Composed text still has to exist in the answer here", "   ", False),
    ("APPROVED", "approved", False),  # a short code is compared exactly
    ("approved", " approved ", True),
])
def test_composed_text_is_not_compared_word_for_word(expected, actual, ok):
    assert (values_match({"message": expected}, {"message": actual}) is None) is ok
