"""Template v3: controls and KPIs split into business (required, mandatory) and technical (optional, advisory)
lists, across the schema, validation, planner context, view budget and coverage check. No database, no Google Cloud."""
from __future__ import annotations

import copy

import pytest

from app.config import settings
from app.core.context import PipelineContext
from app.core.specs import CapabilitySpec, WorkflowSpec
from app.process import context as pcontext
from app.process import levels, templates, validation
from app.process import pipeline as process_pipeline

MORTGAGE = templates.DEFAULT_EXAMPLE
KYC = templates.KYC_ONBOARDING_EXAMPLE


def _codes(doc):
    return [(i["code"], i["path"]) for i in validation.validate(doc)["issues"]]


def _doc():
    return copy.deepcopy(MORTGAGE)


def _without_technical(doc):
    tech = {c["id"] for c in doc["controls"].get("technical") or []}
    doc["controls"].pop("technical", None)
    doc["kpis"].pop("technical", None)
    for s in doc["stages"]:
        if s.get("controls"):
            s["controls"] = [c for c in s["controls"] if c not in tech]
    return doc


# --------------------------------------------------------------------------- schema and validation
def test_both_v3_examples_validate_and_count_levels():
    for doc, business, technical in ((MORTGAGE, 6, 4), (KYC, 8, 6)):
        report = validation.validate(doc)
        assert doc["template_version"].startswith("3") and report["issues"] == []
        stats = report["stats"]
        assert stats["business_controls"] == stats["mandatory_controls"] == business
        assert stats["technical_controls"] == technical and stats["controls"] == business + technical
        assert stats["business_kpis"] + stats["technical_kpis"] == stats["kpis"]
    old = validation.validate(templates.DEFAULT_EXAMPLE_V1)
    assert old["valid"] and old["issues"] == [] and old["stats"]["mandatory_controls"] == 1


def test_v3_needs_both_business_lists_and_technical_lists_are_optional():
    doc = _doc()
    del doc["controls"]["business"]
    assert ("missing_field", "controls.business") in _codes(doc)
    doc = _doc()
    doc["controls"]["business"] = []
    assert ("too_short", "controls.business") in _codes(doc)
    doc = _doc()
    doc["kpis"]["business"] = []
    assert ("too_short", "kpis.business") in _codes(doc)
    assert _codes(_without_technical(_doc())) == []


def test_v3_shape_errors():
    doc = _doc()
    doc["controls"] = [{k: v for k, v in c.items() if k not in ("level", "mandatory")}
                       for c in levels.leveled(doc["controls"], "controls")]
    assert ("wrong_type", "controls") in _codes(doc)  # a flat list is not allowed from 3.0
    doc = _doc()
    del doc["kpis"]
    assert _codes(doc) == [("missing_field", "kpis")]
    doc = _without_technical(_doc())
    doc["controls"]["busines"] = []
    assert _codes(doc) == [("unknown_field", "controls.busines")]
    doc = _doc()
    stage = next(s for s in doc["stages"] if s.get("decision"))
    stage["decision"]["outcomes"][0].pop("next_stage")
    path = f"stages[{doc['stages'].index(stage)}].decision.outcomes[0].next_stage"
    assert _codes(doc) == [("missing_field", path)]


def test_references_are_checked_in_both_levels():
    doc = _doc()
    doc["controls"]["technical"][0]["applies_to"] = ["nowhere"]
    assert _codes(doc) == [("unknown_stage", "controls.technical[0].applies_to[0]")]
    doc = _doc()
    doc["kpis"]["technical"][0]["applies_to"] = ["nowhere"]
    assert _codes(doc) == [("unknown_stage", "kpis.technical[0].applies_to[0]")]
    doc = _doc()
    doc["risks"][0]["applies_to"] = ["nowhere"]
    assert _codes(doc) == [("unknown_stage", "risks[0].applies_to[0]")]
    doc = _doc()
    doc["controls"]["technical"][0]["id"] = doc["controls"]["business"][0]["id"]
    assert ("duplicate_id", "controls.technical[0].id") in _codes(doc)


# --------------------------------------------------------------------------- levels
def test_the_level_decides_mandatory_and_lists_pass_through():
    raw = {"business": [{"id": "a", "mandatory": False}], "technical": [{"id": "b", "mandatory": True}]}
    out = levels.leveled(raw, "controls")
    assert [(c["id"], c["level"], c["mandatory"]) for c in out] == [("a", "business", True), ("b", "technical", False)]
    assert raw["business"][0] == {"id": "a", "mandatory": False}  # copied, never mutated
    flat = [{"id": "x", "mandatory": True}, "junk"]
    assert levels.leveled(flat, "controls") == [{"id": "x", "mandatory": True}]
    kpis = levels.leveled({"technical": [{"name": "p95"}], "business": [{"name": "TTD"}]}, "kpis")
    assert [k["name"] for k in kpis] == ["TTD", "p95"] and all("mandatory" not in k for k in kpis)
    assert levels.leveled({"other": []}, "controls") == [] and not levels.is_leveled([])


# --------------------------------------------------------------------------- planner context
@pytest.fixture
def mortgage():
    return pcontext.build([{"id": 1, "title": "Mortgage", "version": 3, "content": MORTGAGE}], "inventory")


def _section(text, title):
    lines = text.split(f"\n{title}:\n", 1)[1].split("\n\n", 1)[0].splitlines()
    return [line for line in lines if line.startswith("- [")]


def test_planner_context_marks_levels(mortgage):
    assert all(c["ref"].startswith("control:") for c in mortgage["controls"])
    mandatory = _section(pcontext.render(mortgage, "topology"), "Mandatory controls")
    business = [c["id"] for c in MORTGAGE["controls"]["business"]]
    assert [line.split("]", 1)[0][len("- [control:"):] for line in mandatory] == business
    assert all("(business, MANDATORY)" in line for line in mandatory)
    rules = _section(pcontext.render(mortgage, "rules"), "Controls")
    assert sum("(business, MANDATORY)" in line for line in rules) == 6
    assert sum("(technical, advisory)" in line for line in rules) == 4
    kpis = _section(pcontext.render(mortgage, "agent_instructions"), "KPIs")
    assert any("] (business) " in line for line in kpis) and any("] (technical) " in line for line in kpis)


def test_a_small_view_budget_keeps_every_business_control(monkeypatch):
    monkeypatch.setattr(settings, "PROCESS_VIEW_CHARS", 5000, raising=False)
    kyc = pcontext.build([{"id": 2, "title": "KYC", "version": 3, "content": KYC}], "inventory")
    for view in ("decomposition", "topology"):
        text = pcontext.render(kyc, view)
        for c in KYC["controls"]["business"]:
            assert f"[control:{c['id']}]" in text, (view, c["id"])
    assert "lines cut to fit)" in pcontext.render(kyc, "topology")


def test_fit_cuts_only_the_longest_section_and_never_mandatory_controls():
    parts = [("Short", ["- a", "- b"]), ("Long", [f"- {'x' * 80} {i}" for i in range(10)])]
    fitted = dict(pcontext._fit(parts, 500))
    assert fitted["Short"] == ["- a", "- b"]
    assert len(fitted["Long"]) < 10 and fitted["Long"][-1].endswith("more lines cut to fit)")
    controls = [f"- [control:c{i}] {'y' * 120}" for i in range(8)]
    fitted = dict(pcontext._fit([("Mandatory controls", controls), ("Stages", ["- s1", "- s2", "- s3"])], 300))
    assert fitted["Mandatory controls"] == controls  # over budget rather than drop an enforced control


# --------------------------------------------------------------------------- coverage
def test_the_coverage_check_flags_exactly_the_uncovered_business_controls(mortgage):
    from app.layers.workflow.finalize_layers import _process_coverage

    covered = ("intake", "identity_check", "affordability", "decision")
    ctx = PipelineContext(query="Approve mortgages", client=None)
    ctx.metadata[process_pipeline.CONTEXT_KEY] = mortgage
    ctx.workflow_spec = WorkflowSpec(goal="g", capabilities=[
        CapabilitySpec(id=f"do_{s}", name=s, kind="agent", process_stage=f"stage:{s}") for s in covered])
    issues = _process_coverage(ctx, "workflow_validation", [f"do_{s}" for s in covered])
    uncovered = {c["id"] for c in MORTGAGE["controls"]["business"]
                 if not set(c["applies_to"]) & set(covered)}
    assert uncovered == {"referral_human_review", "adverse_action_reasons"}
    assert sorted(i["message"].split("'")[1] for i in issues) == sorted(uncovered)
    assert all(i["message"].startswith("Business control") and i["code"] == "process_control_uncovered"
               for i in issues)


def test_the_blank_template_uses_the_leveled_shape():
    blank = templates.skeleton_from_schema(templates.DEFAULT_SCHEMA)
    for section in ("controls", "kpis"):
        assert set(blank[section]) == {"business", "technical"}
        assert isinstance(blank[section]["business"], list) and blank[section]["business"]
