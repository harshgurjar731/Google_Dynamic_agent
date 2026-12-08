"""Template v2 and the recommendation importer (process.recommendations), on the P2P export fixture."""
from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.process import recommendations as rec
from app.process import templates, validation

FIXTURE = Path(__file__).parent / "fixtures" / "p2p_recommendations.json"
L3 = ["Create Purchase Requisition", "Approve Purchase Requisition", "Supplier Selection", "Supplier Selection",
      "Maintain Vendor Master Data", "Maintain Vendor Master Data", "Invoice Extraction and Verification",
      "Payment Processing Optimization"]


@pytest.fixture
def raw() -> bytes:
    return FIXTURE.read_bytes()


@pytest.fixture
def db(monkeypatch):
    """Temporary catalog and process tables, with a 'Procure to Pay' domain."""
    for module in ("app.catalog.models", "app.process.models", "app.knowledge.models"):
        __import__(module)
    from app.catalog.models import Concept, ConceptScheme

    path = os.path.join(tempfile.mkdtemp(prefix="recs_"), "recs.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(bind=engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with Session() as s:
        s.add(ConceptScheme(id="domain", label="Domain"))
        s.add(Concept(id="domain.procure_to_pay", scheme_id="domain", label="Procure to Pay", synonyms=[]))
        s.add(Concept(id="domain.lending", scheme_id="domain", label="Lending", synonyms=[]))
        s.commit()
    monkeypatch.setattr(database, "SessionLocal", Session)
    yield engine
    engine.dispose()


def _check(doc):
    return validation.validate(doc, {"schema": templates.DEFAULT_SCHEMA})


# --------------------------------------------------------------------------- templates
def test_the_v1_example_is_still_valid_under_v2():
    report = _check(copy.deepcopy(templates.DEFAULT_EXAMPLE_V1))
    assert report["valid"], report["errors"]
    for example in (templates.DEFAULT_EXAMPLE, templates.KYC_ONBOARDING_EXAMPLE):
        assert _check(copy.deepcopy(example))["valid"]


def test_the_structured_shape_carries_the_v2_sections():
    structured = {"engagement": {"industry": "Retail"}, "recommendations": [{
        "id": "R-1", "process": {"l0": "Procure to Pay", "l1": "Procurement", "l2": "Invoice Processing",
                                 "l3": "Invoice Extraction and Verification"},
        "pain_point": "Invoices are keyed by hand.",
        "intervention": {"category": "IDP", "implementation_type": "agentic_workflow", "mode": "Automate",
                         "description": "Extract and match invoices."},
        "execution_profile": {"workflow_determinism": "fixed_steps", "interaction_mode": "autonomous",
                              "trigger": {"type": "document_arrival"}, "input_variability": "mixed_formats"},
        "integrations": {"systems": [{"id": "erp", "name": "ERP", "access": "read"}]},
        "governance": {"human_oversight": "Human in the loop", "action_authority": "recommend",
                       "reversibility": "correctable"},
        "validation": {"criteria": ["95% of lines matched"]},
        "value": {"metrics_impacted": ["First-time match rate"], "estimate": "£120k a year"},
        "evidence": {"source": "Pilot", "type": "Pilot result", "confidence": 0.9}}]}
    parsed = rec.parse(json.dumps(structured))
    assert parsed["shape"] == "structured" and parsed["engagement"] == {"industry": "Retail"}
    r = parsed["recommendations"][0]
    assert r["implementation_type"] == "agentic_workflow" and r["_inferred"] == []
    assert r["category"] == "idp"
    doc = rec.to_process_document(r, parsed["engagement"])
    assert doc["template_version"] == "2.0"
    assert doc["classification"]["industry"] == "Retail"
    assert doc["execution_profile"]["trigger"] == {"type": "document_arrival"}
    assert doc["integrations"]["systems"][0]["name"] == "ERP"
    assert doc["governance"]["human_oversight"] == {"model": "human_in_the_loop"}
    assert doc["governance"]["risk"] == {"rating": "high"}
    assert doc["value"]["estimate"] == "£120k a year"
    assert [s["id"] for s in doc["stages"]] == ["execute", "review"]
    assert doc["stages"][0]["execution"] == "agent"
    report = _check(doc)
    assert report["valid"], report["errors"]
    assert rec.missing_attributes(doc) == []  # every attribute a build needs is present
    assert doc["validation"] == {"criteria": ["95% of lines matched"]}  # carried into the document


# --------------------------------------------------------------------------- mapping
def test_the_flat_export_maps_and_infers(raw):
    parsed = rec.parse(raw)
    assert parsed["shape"] == "flat"
    recs = parsed["recommendations"]
    assert [r["l3"] for r in recs] == L3
    assert [r["id"] for r in recs] == [f"REC-{i:03d}" for i in range(1, 9)]

    first = recs[0]
    assert first["category"] == "ai" and first["implementation_type"] == "agent"
    assert "intervention.implementation_type" not in first["_inferred"]  # given as "Agent"
    assert first["evidence"]["confidence"] == "high"
    assert first["metrics_impacted"] == ["Requisition rework rate", "Requisition cycle time"]
    assert first["governance"]["human_oversight"] == {"model": "human_on_the_loop"}
    assert first["feasibility"]["rating"] == "high"

    approve = recs[1]
    # No intervention type: inferred from the category.
    assert approve["category"] == "workflow_automation"
    assert approve["implementation_type"] == "workflow_config"
    assert "intervention.implementation_type" in approve["_inferred"]
    assert approve["governance"]["human_oversight"] == {"model": "human_out_of_the_loop"}
    assert approve["evidence"]["confidence"] == "medium"  # "70%"

    assert recs[5]["category"] == "policy_change" and recs[5]["implementation_type"] == "manual_process_change"
    assert recs[6]["category"] == "idp"


def test_every_recommendation_becomes_a_valid_v2_document(raw):
    parsed = rec.parse(raw)
    for r in parsed["recommendations"]:
        doc = rec.to_process_document(r)
        report = _check(doc)
        assert report["valid"], (r["id"], report["errors"])
        assert doc["process"]["level"] == "subprocess"
        assert doc["process"]["id"] == rec.slug(r["l3"])
        assert doc["classification"]["domain"] == "Procure to Pay"
        assert doc["recommendation"]["id"] == r["id"]


def test_oversight_and_controls_shape_the_stages(raw):
    recs = rec.parse(raw)["recommendations"]
    invoice = rec.to_process_document(recs[6])
    assert [s["id"] for s in invoice["stages"]] == ["execute", "review"]
    assert invoice["stages"][1]["is_oversight_point"] is True
    # Control ids are slugs of the control text, at most 50 characters.
    assert [c["id"] for c in invoice["controls"]] == [
        "keep_the_source_document_next_to_every_extracted_v", "route_low_confidence_extractions_to_a_person"]
    assert invoice["stages"][0]["controls"] == [c["id"] for c in invoice["controls"]]
    assert invoice["exceptions"][0]["id"] == "needs_review"

    policy = rec.to_process_document(recs[5])
    assert [s["id"] for s in policy["stages"]] == ["execute"]
    assert policy["stages"][0]["execution"] == "activity"
    assert "controls" not in policy


# --------------------------------------------------------------------------- warnings and reports
def test_market_research_at_high_confidence_is_warned_about(raw):
    recs = rec.parse(raw)["recommendations"]
    selection = recs[2]
    assert selection["evidence"] == {"source": "Industry benchmark study", "type": "Market research",
                                     "confidence": "high"}
    report = _check(rec.to_process_document(selection))
    assert report["valid"]
    assert "overconfident_evidence" in [w["code"] for w in report["warnings"]]
    others = [_check(rec.to_process_document(r)) for r in recs if r is not selection]
    assert not any("overconfident_evidence" in [w["code"] for w in o["warnings"]] for o in others)


def test_missing_attributes_are_reported(raw):
    recs = rec.parse(raw)["recommendations"]
    missing = rec.missing_attributes(rec.to_process_document(recs[0]))
    paths = [m["path"] for m in missing]
    # The flat export cannot say how a run starts, which systems it touches, or how it is validated.
    assert "execution_profile.trigger.type" in paths
    assert "integrations.systems" in paths
    assert "validation.criteria" in paths
    assert "intervention.implementation_type" not in paths
    assert all(m["reason"] for m in missing)


def test_a_file_that_is_not_recommendations_is_refused():
    with pytest.raises(rec.ImportError_):
        rec.parse(b"not json")
    with pytest.raises(rec.ImportError_):
        rec.parse(json.dumps([{"Process": "x"}]))


# --------------------------------------------------------------------------- import
def test_each_recommendation_is_filed_under_its_l3_process(db, raw):
    from app.catalog import store as catalog_store
    from app.process import store as process_store

    out = rec.import_recommendations(raw, "domain.procure_to_pay", "p2p.json", save=True)
    assert out["errors"] == [] and out["needs_domain"] == []
    assert len(out["imported"]) == 8
    assert out["summary"] == "8 imported, 0 need a domain, 0 failed."
    by_title = {}
    for entry in out["imported"]:
        by_title.setdefault(entry["title"], set()).add(entry["concept_id"])
        assert entry["document_id"]
        assert "document" not in entry
    # The repeated L3 processes are filed under one node each.
    assert {t: len(ids) for t, ids in by_title.items()}["Supplier Selection"] == 1
    assert len({cid for ids in by_title.values() for cid in ids}) == 6
    concept = next(iter(by_title["Invoice Extraction and Verification"]))
    assert catalog_store.get_concept(concept)["label"] == "Invoice Extraction and Verification"
    path = [catalog_store.get_concept(c)["label"] for c in catalog_store.tree_path(concept)]
    assert path[-3:] == ["Procurement", "Invoice Processing", "Invoice Extraction and Verification"]
    assert len(process_store.list_documents()) >= 8


def test_without_a_domain_the_import_matches_l0_or_asks(db, raw):
    from app.catalog.models import Concept

    preview = rec.import_recommendations(raw, None, save=False)
    assert len(preview["imported"]) == 8 and preview["needs_domain"] == []
    assert {e["domain_id"] for e in preview["imported"]} == {"domain.procure_to_pay"}
    assert all("document" in e and "valid" in e["report"] for e in preview["imported"])

    with database.SessionLocal() as s:
        s.delete(s.get(Concept, "domain.procure_to_pay"))
        s.commit()
    asked = rec.import_recommendations(raw, None, save=True)
    assert asked["imported"] == [] and len(asked["needs_domain"]) == 8
    assert asked["needs_domain"][0]["candidates"] == []
    assert asked["needs_domain"][0]["document"]["process"]["name"] == "Create Purchase Requisition"
