"""The layered pipeline G1–G10 (``synthesis.pipeline.run_synthesis``) driven by a scripted model. The sandbox is
real, so these tests start subprocesses and are slower than the rest."""
from __future__ import annotations

import pytest

from app import llm
from app.config import settings
from app.database import SessionLocal
from app.synthesis import registry
from app.synthesis.pipeline import run_synthesis
from app.synthesis.spec import SynthesisSpec
from tests.samples import (ALWAYS_REJECTS, GOOD_GST, GOOD_WORD_COUNT, TOOL_SPEC, WRONG_RATE_GST, WRONG_SHAPE_GST,
                           gst_spec)

PLAN = {"testplan": {"cases": [{"input": {"subtotal": 999.99}, "note": "a large invoice"}]}}
REFERENCE_20 = GOOD_GST.replace("DEFAULT_RATE = 0.18", "DEFAULT_RATE = 0.20")


@pytest.fixture(autouse=True)
def _defaults(clean_db, monkeypatch):
    registry.clear_cache()
    monkeypatch.setattr(settings, "AUTO_APPROVE_DYNAMIC_TOOLS", True)
    monkeypatch.setattr(settings, "ORACLE_ARBITRATION", True)
    monkeypatch.setattr(settings, "ORACLE_AUTOCORRECT", True)
    monkeypatch.setattr(settings, "TOOL_SYNTHESIS_MAX_ATTEMPTS", 4)
    yield
    registry.clear_cache()


def _synth(spec):
    events = []
    result = run_synthesis(spec, SessionLocal, lambda stage, msg, data=None: events.append((stage, msg)))
    return result, events


def _wrong_example(**changes):
    """The GST spec whose first worked example has a wrong grand total."""
    first = {"input": {"subtotal": 100}, "output": {"gst_amount": 18.0, "grand_total": 119.0}}
    second = {"input": {"subtotal": 250.5}, "output": {"gst_amount": 45.09, "grand_total": 295.59}}
    return gst_spec(examples=[first, second], **changes)


# --------------------------------------------------------------------------- building and repair
def test_an_activity_is_built_first_time(fake_llm):
    model = fake_llm(codes=[GOOD_GST], json_answers=PLAN)
    result, events = _synth(gst_spec())
    assert result["status"] == "approved" and result["version"] == 1 and result["tool_id"]
    assert model.roles() == ["testplan", "codegen"]
    assert result["report"]["history"][0]["ok"] and result["corrected_examples"] == []
    assert [s for s, _ in events if s == "layer"] and ("verified", "verified on attempt 1") in events
    record = registry.resolve(SessionLocal(), "apply_gst")
    assert record.is_active and record.purpose == "activity" and record.status == "approved"


def test_repair_uses_the_diagnostic(fake_llm):
    model = fake_llm(codes=[WRONG_SHAPE_GST, GOOD_GST], json_answers=PLAN)
    result, _ = _synth(gst_spec())
    assert result["status"] == "approved" and model.roles() == ["testplan", "codegen", "repair"]
    repair = model.calls[2]["messages"]
    assert repair[2]["role"] == "assistant" and '"total": round(' in repair[2]["content"]  # the failed code
    assert "failed verification at the 'output_schema' check" in repair[3]["content"]
    assert "'grand_total' is a required property" in repair[3]["content"]


def test_the_same_failure_twice_restarts_fresh(fake_llm):
    model = fake_llm(codes=[WRONG_SHAPE_GST, WRONG_SHAPE_GST, GOOD_GST], json_answers=PLAN)
    result, events = _synth(gst_spec())
    assert result["status"] == "approved"
    assert model.roles() == ["testplan", "codegen", "repair", "codegen_fresh"]
    fresh = model.calls[3]["messages"]
    assert len(fresh) == 2 and "Earlier attempts kept failing the same way" in fresh[1]["content"]
    assert ("repair", "the same failure repeated — restarting from the specification") in events


def test_budget_exhaustion_reports_a_failure(fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "TOOL_SYNTHESIS_MAX_ATTEMPTS", 2)
    fake_llm(codes=[WRONG_SHAPE_GST, ALWAYS_REJECTS], json_answers=PLAN)
    result, _ = _synth(gst_spec())
    assert result["status"] == "failed" and result["fault"] == "code"
    assert result["message"].startswith("Verification failed after 2 attempt(s) (last stage: contract)")
    assert result["best_code"] and len(result["report"]["history"]) == 2  # the attempt that passed more cases is kept
    assert registry.versions_of(SessionLocal(), "apply_gst") == []


# --------------------------------------------------------------------------- spec problems
def test_an_invalid_spec_never_reaches_the_model(fake_llm):
    model = fake_llm()
    result, _ = _synth(gst_spec(name="Apply GST"))
    assert result["status"] == "spec_invalid" and result["fault"] == "spec" and model.calls == []
    assert any("snake_case" in i for i in result["issues"])


def test_an_example_contradicting_its_schema_is_a_spec_fault(fake_llm):
    model = fake_llm()
    spec = gst_spec(examples=[{"input": {"subtotal": 100}, "output": {"gst_amount": "eighteen", "grand_total": 118}},
                              {"input": {"subtotal": 1}, "output": {"gst_amount": 0.18, "grand_total": 1.18}}])
    result, _ = _synth(spec)
    assert result["status"] == "spec_invalid" and "example 1 output does not satisfy the output schema" in \
        result["message"] and model.calls == []


# --------------------------------------------------------------------------- the oracle
def test_a_reference_agreeing_with_the_code_corrects_the_example(fake_llm):
    model = fake_llm(codes=[GOOD_GST, GOOD_GST], json_answers=PLAN)  # code, then the reference
    result, _ = _synth(_wrong_example())
    assert result["status"] == "approved" and model.roles() == ["testplan", "codegen", "arbiter"]
    [fix] = result["corrected_examples"]
    assert fix["case_id"] == "example_1" and fix["was"]["grand_total"] == 119.0 and fix["now"]["grand_total"] == 118.0
    assert result["examples"][0]["output"]["grand_total"] == 118.0
    assert any("worked example example_1 corrected" in w for w in result["warnings"])
    assert GOOD_GST not in model.calls[2]["messages"][1]["content"]  # the reference is never shown the candidate


def test_the_corrected_request_is_still_recognised(fake_llm):
    fake_llm(codes=[GOOD_GST, GOOD_GST], json_answers=PLAN)
    first, _ = _synth(_wrong_example())
    again_model = fake_llm()  # no answers: any model call would fail the test
    again, _ = _synth(_wrong_example())
    assert again["status"] == "approved" and again["reused"] and again["tool_id"] == first["tool_id"]
    assert again_model.calls == []


def test_without_autocorrect_the_spec_goes_back(fake_llm, monkeypatch):
    monkeypatch.setattr(settings, "ORACLE_AUTOCORRECT", False)
    fake_llm(codes=[GOOD_GST, GOOD_GST], json_answers=PLAN)
    result, _ = _synth(_wrong_example())
    assert result["status"] == "spec_invalid" and result["fault"] == "spec"
    assert result["message"].startswith("A worked example appears to be wrong: example_1 expects")


def test_a_reference_agreeing_with_the_example_drives_repair(fake_llm):
    model = fake_llm(codes=[WRONG_RATE_GST, GOOD_GST, GOOD_GST], json_answers=PLAN)
    result, _ = _synth(gst_spec())
    assert result["status"] == "approved" and model.roles() == ["testplan", "codegen", "arbiter", "repair"]
    evidence = model.calls[3]["messages"][3]["content"]
    assert "An independent reference implementation agrees with the worked example for example_1" in evidence
    assert "The code is wrong." in evidence and result["corrected_examples"] == []


def test_three_different_answers_mean_an_ambiguous_spec(fake_llm):
    fake_llm(codes=[WRONG_RATE_GST, REFERENCE_20], json_answers=PLAN)  # example 0.18, code 0.15, reference 0.20
    result, _ = _synth(gst_spec())
    assert result["status"] == "spec_invalid" and "State the method precisely." in result["message"]
    assert [a.get("decision") for a in result["report"]["arbitration"] if a.get("decision")][0] == "ambiguous"


def test_the_reference_is_written_once_per_job(fake_llm):
    model = fake_llm(codes=[WRONG_RATE_GST, GOOD_GST, WRONG_RATE_GST, GOOD_GST], json_answers=PLAN)
    result, _ = _synth(gst_spec())
    assert result["status"] == "approved"
    assert model.roles() == ["testplan", "codegen", "arbiter", "repair", "codegen_fresh"]
    assert model.roles().count("arbiter") == 1


# --------------------------------------------------------------------------- reuse and versions
def test_an_identical_spec_is_reused_and_a_respecified_tool_becomes_version_2(fake_llm):
    fake_llm(codes=[GOOD_GST], json_answers=PLAN)
    first, _ = _synth(gst_spec())
    second_model = fake_llm()
    second, _ = _synth(gst_spec())
    assert second["reused"] and second["version"] == 1 and second_model.calls == []
    fake_llm(codes=[GOOD_GST], json_answers=PLAN)
    changed, _ = _synth(gst_spec(description=gst_spec().description + " Used for Indian invoices."))
    assert changed["status"] == "approved" and changed["version"] == 2
    db = SessionLocal()
    try:
        assert registry.resolve(db, "apply_gst").version_no == 2
        assert [r.is_active for r in sorted(registry.versions_of(db, "apply_gst"), key=lambda r: r.version_no)] == [
            False, True]
    finally:
        db.close()


# --------------------------------------------------------------------------- review and plans
def test_write_side_effects_need_review(fake_llm):
    spec = SynthesisSpec.from_request(**{**TOOL_SPEC, "side_effects": "write",
                                         "examples": [{"input": {"text": "a b"}}, {"input": {"text": "c"}}]})
    fake_llm(codes=[GOOD_WORD_COUNT])
    result, _ = _synth(spec)
    assert result["status"] == "pending_approval" and result["review_required"]
    assert result["review_reason"] == "declares 'write' side effects"
    assert registry.resolve(SessionLocal(), "word_count").module_path is None  # not installed before approval


def test_a_tool_gets_realistic_inputs_from_the_test_plan_model(fake_llm):
    answers = {"testplan": {"cases": [{"input": {"text": "Quarterly revenue grew 12%"}},
                                      {"input": {"text": 5}},  # breaks the schema: dropped
                                      {"input": {"text": "Short", "unknown": 1}}]}}  # unknown key stripped
    model = fake_llm(codes=[GOOD_WORD_COUNT], json_answers=answers)
    result, events = _synth(SynthesisSpec.from_request(**TOOL_SPEC))
    assert result["status"] == "approved" and model.roles() == ["testplan", "codegen"]
    assert ("testplan", "dropped a generated input that breaks the schema") in events
    record = registry.resolve(SessionLocal(), "word_count")
    import json

    plan = json.loads(record.test_plan_json)
    realistic = [c["kwargs"] for c in plan["cases"] if c["origin"] == "llm"]
    assert realistic == [{"text": "Quarterly revenue grew 12%"}, {"text": "Short"}] and not plan["weak"]


# --------------------------------------------------------------------------- outage
def test_a_model_outage_is_a_transport_failure(fake_llm, monkeypatch):
    fake_llm(json_answers={"testplan": llm.LLMUnavailable("No model answered for 'testplan'")})

    def down(role, messages, json_mode=False):
        raise llm.LLMUnavailable(f"No model answered for '{role}': gemini: 503 UNAVAILABLE")

    monkeypatch.setattr(llm, "complete", down)
    result, _ = _synth(gst_spec())
    assert result["status"] == "failed" and result["fault"] == "transport"
    assert result["message"].startswith("Code model unavailable: No model answered for 'codegen'")
    assert any("realistic test inputs unavailable" in w for w in result["warnings"])
