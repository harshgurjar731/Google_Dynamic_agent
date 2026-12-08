"""Process knowledge: the domain → process tree, validation, templates and documents, resolution, the pipeline
contract, views, coverage, the graph, the API and the classifier. A private SQLite database holds a small tree; no
Google Cloud and no tool service. Imports go through the legacy ``app.ontology`` and ``app.process_knowledge`` alias
paths on purpose: they must keep working.

Every document here is the v1 shape (one control list with mandatory flags), proving v1 keeps working; v3 is pinned
in ``test_process_levels.py``."""
from __future__ import annotations

import asyncio
import copy
import importlib
import json
import os
import tempfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.core.context import PipelineContext
from app.ontology import store as cstore
from app.process_knowledge import context as pcontext
from app.process_knowledge import pipeline as ppipeline
from app.process_knowledge import resolver, templates, validation
from app.process_knowledge import store as pstore
from app.process_knowledge.templates import DEFAULT_EXAMPLE_V1 as DEFAULT_EXAMPLE

MORTGAGE = "process.mortgage_approval"
VALUATION = "process.mortgage_approval.valuation"
CLAIMS = "process.claims_intake"
LENDING = "domain.banking.lending"
STRICT = {"type": "object", "required": ["process", "owner"],
          "properties": {"process": {"type": "object"}, "owner": {"type": "string"}}}


def run(coro):
    return asyncio.run(coro)


def _doc(**process):
    doc = copy.deepcopy(DEFAULT_EXAMPLE)
    doc["process"].update(process)
    return doc


def _valuation():
    return _doc(id="property_valuation", name="Property valuation", level="subprocess",
                parent_process="residential_mortgage_approval")


@pytest.fixture
def db(monkeypatch):
    """A private database with the domain and process schemes and a small tree:
    Banking › Lending › Mortgages ← Residential mortgage approval › Property valuation, and
    Healthcare › Claims ← Claims intake."""
    for module in ("app.catalog.models", "app.process.models", "app.knowledge.models"):
        importlib.import_module(module)
    path = os.path.join(tempfile.mkdtemp(prefix="process_"), "p.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(autocommit=False, autoflush=False, bind=engine))
    cstore.create_scheme("domain", "Domains")
    cstore.create_scheme("process", "Processes")
    cstore.create_concept("domain.banking", "domain", "Banking, financial services & insurance")
    cstore.create_concept(LENDING, "domain", "Lending", parent="domain.banking")
    cstore.create_concept("domain.banking.lending.mortgages", "domain", "Mortgages", parent=LENDING)
    cstore.create_concept("domain.health", "domain", "Healthcare")
    cstore.create_concept("domain.health.claims", "domain", "Claims", parent="domain.health")
    cstore.create_concept(MORTGAGE, "process", "Residential mortgage approval", synonyms=["home loan approval"])
    cstore.create_concept(VALUATION, "process", "Property valuation", parent=MORTGAGE)
    cstore.create_concept(CLAIMS, "process", "Claims intake")
    cstore.link_concepts(MORTGAGE, "domain.banking.lending.mortgages")
    cstore.link_concepts(CLAIMS, "domain.health.claims")
    yield engine
    engine.dispose()


def _save(raw=None, concept_id=MORTGAGE, **kw):
    return pstore.save_document(raw if raw is not None else _doc(), concept_id, **kw)["document"]


# --------------------------------------------------------------------------- levels and links
def test_process_levels_and_links(db):
    assert cstore.level_name("process", cstore.get_concept(VALUATION)["level"]) == "subprocess"
    assert cstore.level_name("domain", cstore.get_concept("domain.banking.lending.mortgages")["level"]) == "subdomain"
    assert cstore.domain_of(VALUATION) == "domain.banking.lending.mortgages"  # inherited from its process
    assert set(cstore.processes_under(["domain.banking"])) == {MORTGAGE, VALUATION}
    assert cstore.processes_under(["domain.health"]) == [CLAIMS]


def test_a_link_to_the_wrong_scheme_is_rejected(db):
    with pytest.raises(cstore.VocabularyError, match="source must be a process concept"):
        cstore.link_concepts(LENDING, "domain.banking")
    with pytest.raises(cstore.VocabularyError, match="is in scheme 'domain', not 'process'"):
        cstore.create_concept("process.x", "process", "X", parent=LENDING)


def test_deleting_a_domain_with_processes_is_refused_then_cascades(db):
    doc = _save(_doc(name="Claims intake"), CLAIMS)
    with pytest.raises(cstore.VocabularyError, match="1 linked process"):
        cstore.delete_concept("domain.health.claims")
    removed = cstore.delete_concept("domain.health.claims", cascade=True)["removed"]
    assert removed["documents"] == 1
    assert cstore.get_concept(CLAIMS) is None and pstore.get_document(doc["id"]) is None


# --------------------------------------------------------------------------- validation
def test_the_built_in_v1_example_is_valid():
    report = validation.validate(DEFAULT_EXAMPLE)
    assert report["valid"] and report["issues"] == [] and report["summary"] == "Matches the template."
    assert report["stats"]["stages"] == 4 and report["stats"]["mandatory_controls"] == 1


def test_invalid_json_reports_the_line_and_the_fix():
    report = validation.validate('{\n  "process": {"id": "x",}\n}')
    err = report["errors"][0]
    assert err["code"] == "invalid_json" and err["path"].startswith("line 2, column")
    assert err["found"] == '"process": {"id": "x",}'
    assert err["fix"] == "Remove the trailing comma before the closing bracket or brace."
    assert validation.validate("{'a': 1}")["errors"][0]["fix"].startswith("JSON needs double quotes")
    assert validation.validate("   ")["errors"][0]["code"] == "empty"
    assert validation.validate(b"\xff\xfe\x00")["errors"][0]["code"] == "encoding"
    assert validation.validate("[1, 2]")["errors"][0]["code"] == "wrong_type"


def test_schema_errors_are_specific():
    doc = copy.deepcopy(DEFAULT_EXAMPLE)
    doc["stages"][0]["id"] = "Bad Id"
    doc["actors"] = {"id": "applicant"}
    doc["colour"] = "blue"
    del doc["objective"]
    by_path = {i["path"]: i for i in validation.validate(doc)["issues"]}
    assert by_path["stages[0].id"]["code"] == "bad_format" and "lower_snake_case" in by_path["stages[0].id"]["fix"]
    assert by_path["actors"]["code"] == "wrong_type" and by_path["actors"]["fix"].startswith("Wrap the value")
    assert (by_path["colour"]["code"], by_path["colour"]["severity"]) == ("unknown_field", "warning")
    assert by_path["objective"]["code"] == "missing_field"


def test_semantic_checks_size_limit_and_placement(db):
    doc = copy.deepcopy(DEFAULT_EXAMPLE)
    doc["stages"][0]["depends_on"] = ["decision"]  # intake → decision → affordability → intake
    doc["stages"][1]["controls"] = ["affordability_check", "ghost_control"]
    doc["stages"][2]["decision"]["outcomes"][1]["next_stage"] = "nowhere"
    doc["stages"][3]["depends_on"] = ["manual_review"]
    codes = {(i["code"], i["path"]) for i in validation.validate(doc)["issues"]}
    assert ("dependency_cycle", "stages") in codes
    assert ("unknown_control", "stages[1].controls[1]") in codes
    assert ("unknown_stage", "stages[2].decision.outcomes[1].next_stage") in codes
    assert ("self_dependency", "stages[3].depends_on[0]") in codes
    assert validation.validate('{"a": "' + "x" * 3000 + '"}', max_kb=1)["errors"][0]["code"] == "too_large"
    placed = validation.validate(DEFAULT_EXAMPLE, concept_id=VALUATION)
    assert [(i["code"], i["severity"]) for i in placed["issues"]] == [("wrong_level", "error"),
                                                                      ("name_mismatch", "warning")]
    elsewhere = validation.validate(DEFAULT_EXAMPLE, concept_id=CLAIMS)
    assert elsewhere["valid"] and {i["path"] for i in elsewhere["warnings"]} >= {
        "process.name", "classification.industry", "classification.domain"}
    assert validation.validate(DEFAULT_EXAMPLE, concept_id="process.nope")["errors"][0]["code"] == "unknown_process"
    assert validation.validate(DEFAULT_EXAMPLE, concept_id=MORTGAGE)["issues"] == []


def test_an_inferred_template_accepts_its_example():
    example = {"process": {"id": "p", "name": "P"}, "steps": [{"name": "a", "owner": "x"}, {"name": "b"}]}
    schema = templates.infer_schema(example, "Mine")
    assert templates.check_schema(schema) == [] and schema["title"] == "Mine"
    assert validation.validate(example, {"schema": schema})["valid"]
    missing = validation.validate({"process": {"id": "p", "name": "P"}}, {"schema": schema})
    assert [(i["code"], i["path"]) for i in missing["errors"]] == [("missing_field", "steps")]


def test_a_skeleton_and_a_bad_schema_are_handled():
    skeleton = templates.skeleton_from_schema(STRICT)
    assert skeleton == {"process": {}, "owner": "<owner>"}
    assert templates.check_schema([]) == ["The template must be a JSON object."]
    assert templates.check_schema({"type": "array"}) == ["The template's root must describe an object "
                                                         "(\"type\": \"object\")."]
    assert templates.check_schema({"type": 5})[0].startswith("Not a valid JSON Schema")
    assert templates.looks_like_schema(STRICT) and not templates.looks_like_schema(DEFAULT_EXAMPLE)
    with pytest.raises(ValueError):
        templates.create_template("Broken", {"type": "array"})


# --------------------------------------------------------------------------- templates and documents
def test_a_new_default_template_marks_documents_stale(db):
    doc = _save()
    assert doc["status"] == "valid" and doc["is_active"]
    templates.create_template("Strict", STRICT)
    counts = pstore.revalidate_all()
    assert counts["checked"] == 1 and counts["stale"] == 1
    after = pstore.get_document(doc["id"])
    assert after["status"] == "stale" and not after["is_active"] and pstore.active_for([MORTGAGE]) == {}
    assert after["content"] == doc["content"]  # never deleted


def test_versions_and_activation(db):
    first = _save()
    second = _save()
    assert (first["version"], second["version"]) == (1, 2)
    assert [d["is_active"] for d in pstore.list_documents(concept_id=MORTGAGE)] == [True, False]
    pstore.activate(first["id"])
    assert pstore.active_for([MORTGAGE])[MORTGAGE]["id"] == first["id"]
    bad = _save('{"process": ')
    assert bad["status"] == "invalid" and not bad["is_active"] and bad["error_count"] == 1
    with pytest.raises(ValueError, match="Only a valid document"):
        pstore.activate(bad["id"])
    unfiled = _save(concept_id=None)
    with pytest.raises(ValueError, match="File the document"):
        pstore.activate(unfiled["id"])
    filed = pstore.file_document(unfiled["id"], MORTGAGE)["document"]
    assert filed["id"] == unfiled["id"] and filed["version"] == 3 and filed["is_active"]


def test_delete_is_refused_while_in_use(db):
    older = _save()
    doc = _save()
    pstore.record_usage([{"document_id": doc["id"], "document_version": 2, "concept_id": MORTGAGE,
                          "subject_type": "workflow", "subject_name": "loan_check", "layer": "planner",
                          "element": "stage:intake"}])
    with pytest.raises(PermissionError, match="Used by 1 build"):
        pstore.delete_document(doc["id"])
    assert pstore.delete_document(doc["id"], force=True)
    assert pstore.usage(document_id=doc["id"]) == []
    assert pstore.get_document(older["id"])["is_active"]  # the newest valid version is promoted


def test_templates_inherit_down_the_classification(db):
    scoped = templates.create_template("Lending", STRICT, concept_id=LENDING)
    for cid in (VALUATION, MORTGAGE, "domain.banking.lending.mortgages"):
        t = templates.template_for(cid)
        assert t["id"] == scoped["id"] and t["inherited"] and t["applies_to"] == cid
    assert templates.template_for(LENDING)["inherited"] is False
    assert templates.template_for(CLAIMS)["builtin"] and templates.template_for(None)["id"] is None
    assert templates.scope_path(VALUATION).endswith("Mortgages › Residential mortgage approval › Property valuation")
    assert templates.scope_path(VALUATION).startswith("Banking, financial services & insurance › Lending")


def test_documents_are_checked_against_their_scope(db):
    templates.create_template("Lending", STRICT, concept_id=LENDING)
    lending = _save()
    assert lending["status"] == "invalid" and lending["template_id"] is not None
    assert [i["path"] for i in pstore.get_document(lending["id"])["report"]["errors"]] == ["owner"]
    claims = _save(_doc(name="Claims intake"), CLAIMS)
    assert claims["status"] == "valid" and claims["template_id"] is None  # the built-in, global


def test_revalidation_follows_scope_changes(db):
    doc = _save()
    templates.create_template("Lending", STRICT, concept_id=LENDING)
    pstore.revalidate_all()
    assert pstore.get_document(doc["id"])["status"] == "stale"
    assert templates.clear_scope(LENDING) == 1
    pstore.revalidate_all()
    back = pstore.get_document(doc["id"])
    assert back["status"] == "valid" and back["is_active"]
    with pytest.raises(ValueError, match="global template cannot be cleared"):
        templates.clear_scope(None)


# --------------------------------------------------------------------------- resolution
GOAL = "Build a residential mortgage approval workflow for first-time buyers"


def test_resolution_uploaded_inventory_and_none(db):
    assert resolver.resolve("claims intake for a hospital")["message"].startswith("1 process(es) exist")
    doc = _save()
    sub = _save(_valuation(), VALUATION)
    bad = _save("{", None)
    uploaded = resolver.resolve("anything", None, [doc["id"]])
    assert uploaded["mode"] == "uploaded" and [d["id"] for d in uploaded["documents"]] == [doc["id"]]
    assert uploaded["documents"][0]["path"] == ("Banking, financial services & insurance › Lending › Mortgages › "
                                                "Residential mortgage approval")
    fallback = resolver.resolve(GOAL, None, [bad["id"], 999])
    assert fallback["mode"] == "inventory" and fallback["message"].startswith("Not using the attached documents")
    assert [r["status"] for r in fallback["rejected"]] == ["invalid", "missing"]
    inventory = resolver.resolve(GOAL)
    assert inventory["mode"] == "inventory" and inventory["message"].startswith("Matched Residential mortgage")
    assert [d["id"] for d in inventory["documents"]] == [doc["id"], sub["id"]]  # plus the related subprocess
    assert inventory["candidates"][0]["why"] == "name: approval, mortgage, residential"
    weak = resolver.resolve("claims intake for a hospital")  # only a document word ("intake") has a document
    assert weak["mode"] == "none"
    assert weak["message"].startswith("No process matched the request closely enough (best: Property valuation")
    none = resolver.resolve("paint the garden fence")
    assert none["mode"] == "none" and none["documents"] == [] and "No process is defined" in none["message"]


# --------------------------------------------------------------------------- decision layers
def _context(db_doc):
    return pcontext.build([db_doc], "inventory", "Matched.")


def test_with_the_feature_off_every_decision_layer_sends_the_prompt_it_always_did():
    from app.core.decision import DecisionLayer
    from app.layers import chat_pipeline, revision_pipeline, workflow_pipeline

    layers = [l for p in (chat_pipeline, workflow_pipeline, revision_pipeline) for l in p.layers
              if isinstance(l, DecisionLayer)]
    assert len(layers) > 10
    for metadata in ({}, {ppipeline.CONTEXT_KEY: pcontext.build([], "none", "No process matched.")}):
        ctx = PipelineContext(query="q", client=None)
        ctx.metadata.update(metadata)
        for layer in layers:
            assert layer.process_block(ctx) == "", layer.name
            assert ppipeline.block(ctx, layer.process_view or "design") == ""
        assert ppipeline.record(ctx, "x", ["stage:intake"]) == [] and ppipeline.persist(ctx, "agent", "a1") == 0


def test_with_it_on_the_decision_layer_appends_the_block_and_records_refs(db, monkeypatch):
    from app.core import decision

    seen = {}

    async def decide(client, model, system, user, phase="decision", **kw):
        seen["user"] = user
        return json.dumps({"reasoning": "Used the intake stage.", "process_refs": [
            {"ref": "[stage:intake]", "how": "Captured the application first."}, "control:invented"]})

    class Probe(decision.DecisionLayer):
        name, phase, process_view = "probe", "probe", "design"

        def build_prompt(self, ctx):
            return "system", "USER PROMPT"

        def apply(self, ctx, data):
            ctx.metadata["applied"] = True

    async def done(ctx):
        return ctx

    monkeypatch.setattr(decision, "decide", decide)
    doc = pstore.get_document(_save()["id"])
    ctx = PipelineContext(query="q", client=None)
    ctx.metadata[ppipeline.CONTEXT_KEY] = _context(resolver._decorate(doc))
    run(Probe().process(ctx, done))
    assert seen["user"].startswith("USER PROMPT\n\n── PROCESS KNOWLEDGE: \"Residential mortgage approval\" v1")
    assert seen["user"].rstrip().endswith("do not invent ids.")
    used = ppipeline.usage_for(ctx, "probe")
    assert [(u["ref"], u["how"], u["document_id"]) for u in used] == [
        ("stage:intake", "Captured the application first.", doc["id"])]
    assert ppipeline.persist(ctx, "agent", "a1", "Underwriter") == 2
    rows = pstore.usage(subject_id="a1")
    assert {r["element"] for r in rows} == {"stage:intake", f"document:{doc['id']}"}
    assert cstore.annotations_for("agent", "a1")["implements_process"] == [MORTGAGE]
    assert resolver.documents_for_subject("agent", "a1")[0]["id"] == doc["id"]


# --------------------------------------------------------------------------- views, coverage and graph
def _pc():
    return pcontext.build([{"id": 1, "version": 1, "concept_id": MORTGAGE, "content": DEFAULT_EXAMPLE}], "inventory")


def _titles(text):
    return [line[:-1] for line in text.splitlines() if line.endswith(":") and not line.startswith("-")]


def test_views_render_the_right_parts():
    pc = _pc()
    assert "Stages, in order" in _titles(pcontext.render(pc, "decomposition"))
    assert "Mandatory controls" in _titles(pcontext.render(pc, "topology"))
    assert _titles(pcontext.render(pc, "rules")) == ["Controls"]
    assert _titles(pcontext.render(pc, "execution_mode"))[0] == "Who performs each stage"
    focused = pcontext.render(pc, "design", focus="affordability")
    assert _titles(focused)[:2] == ["Focused stage", "Controls at this stage"]
    assert "[control:affordability_check]" in focused and "Application intake" not in focused
    assert pcontext.render(pcontext.build([], "none"), "design") == ""
    assert set(pc["refs"]) >= {"stage:intake", "control:affordability_check", "actor:underwriter",
                               "kpi:time_to_decision"}


def test_coverage_warns_on_an_uncovered_mandatory_control():
    from app.core.specs import CapabilitySpec, WorkflowSpec
    from app.layers.workflow.finalize_layers import _process_coverage

    ctx = PipelineContext(query="q", client=None)
    ctx.metadata[ppipeline.CONTEXT_KEY] = _pc()
    ctx.workflow_spec = WorkflowSpec(goal="g", capabilities=[
        CapabilitySpec(id="take", name="Take", kind="agent", process_stage="stage:intake")])
    issues = _process_coverage(ctx, "workflow_validation", ["take"])
    assert len(issues) == 1 and issues[0]["code"] == "process_control_uncovered"
    assert issues[0]["message"].startswith("Mandatory process control 'affordability_check'")
    ctx.workflow_spec.capabilities.append(CapabilitySpec(id="afford", name="Afford", kind="agent",
                                                         process_stage="stage:affordability"))
    assert _process_coverage(ctx, "workflow_validation", ["take", "afford"]) == []
    assert ppipeline.usage_for(ctx, "workflow_validation")[0]["target"] == "afford"


def test_the_graph_shows_processes_only_when_filtered(db, monkeypatch):
    from app.ontology import graph

    async def inventory(client):
        return {"agents": [], "tools": [], "connectors": [], "libraries": [], "workflows": []}

    monkeypatch.setattr(graph, "_fetch_inventory", inventory)
    doc = _save()
    plain = {n["id"] for n in run(graph.build_graph())["nodes"]}
    assert "domain.banking" in plain and MORTGAGE not in plain and f"process_document:{doc['id']}" not in plain
    filtered = run(graph.build_graph(scheme="process"))
    nodes = {n["id"] for n in filtered["nodes"]}
    assert {MORTGAGE, VALUATION, f"process_document:{doc['id']}"} <= nodes
    edges = {(e["source"], e["target"], e["kind"]) for e in filtered["edges"]}
    assert (MORTGAGE, f"process_document:{doc['id']}", "documents") in edges


# --------------------------------------------------------------------------- API
@pytest.fixture
def api(db):
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


def test_api_create_upload_validate_and_download(api):
    made = api.post("/api/processes/concepts", json={"level": "subprocess", "label": "Offer letter",
                                                     "parent_id": MORTGAGE})
    assert made.status_code == 201, made.text
    sub_id = made.json()["id"]
    body = api.post(f"/api/processes/concepts/{MORTGAGE}/documents/json",
                    json={"content": DEFAULT_EXAMPLE, "filename": "mortgage.json"})
    assert body.status_code == 201 and body.json()["document"]["status"] == "valid"
    doc_id = body.json()["document"]["id"]
    up = api.post(f"/api/processes/concepts/{sub_id}/documents",
                  files={"file": ("offer.json", b'{"process": {"id": "x",}}', "application/json")})
    assert up.status_code == 201 and up.json()["document"]["status"] == "invalid"
    checked = api.post("/api/processes/validate", data={"concept_id": MORTGAGE},
                       files={"file": ("m.json", json.dumps(DEFAULT_EXAMPLE).encode(), "application/json")})
    assert checked.json()["report"]["valid"] and checked.json()["template"]["builtin"]
    got = api.get(f"/api/processes/documents/{doc_id}/download")
    assert got.headers["content-disposition"] == 'attachment; filename="residential_mortgage_approval_v1.json"'
    assert got.json() == DEFAULT_EXAMPLE
    assert api.post(f"/api/processes/concepts/{MORTGAGE}/documents/json",
                    json={"content": {}, "source": "elsewhere"}).status_code == 422
    assert api.get("/api/processes/documents/9999").status_code == 404


# --------------------------------------------------------------------------- classifier
HIERARCHY = {"hierarchy": {"industry": "Banking, financial services & insurance", "domain": "Lending",
                           "subdomain": "Mortgages", "process": "Home loan approval"}}


def test_the_classifier_uses_the_document_then_the_request(db):
    from app.process_knowledge import classifier

    by_doc = classifier.classify(HIERARCHY, goal="claims intake")
    assert (by_doc["concept_id"], by_doc["method"]) == (MORTGAGE, "document")  # matched through a synonym
    only_domain = classifier.classify({"hierarchy": {"industry": "Healthcare", "domain": "Claims"}})
    assert (only_domain["concept_id"], only_domain["method"]) == ("domain.health.claims", "document")
    by_goal = classifier.classify({}, goal="Automate claims intake for the insurer")
    assert (by_goal["concept_id"], by_goal["method"]) == (CLAIMS, "goal")
    assert classifier.classify(HIERARCHY, chosen=CLAIMS)["method"] == "chosen"
    assert classifier.classify({}, goal="paint the fence")["method"] == "none"


def test_an_orchestration_upload_is_matched_to_its_domains_template(api):
    scoped = templates.create_template("Lending", STRICT, concept_id=LENDING)
    out = api.post("/api/processes/documents/json", json={"content": {**DEFAULT_EXAMPLE, **HIERARCHY}}).json()
    assert out["classification"]["concept_id"] == MORTGAGE
    assert out["report"]["template"]["id"] == scoped["id"] and out["report"]["template"]["inherited"]
    assert out["document"]["concept_id"] == MORTGAGE and out["document"]["source"] == "orchestration"
