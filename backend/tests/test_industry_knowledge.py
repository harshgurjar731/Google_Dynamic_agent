"""Industry knowledge as a planning and code-generation input: filed on the domain tree, scoped and ranked per run,
rendered per decision, recorded when used, never read at run time. A private SQLite database holds a small domain
tree; the model is stubbed wherever one would be called, and no client means words-only ranking (no embeddings)."""
from __future__ import annotations

import asyncio
import importlib
import json
import os
import tempfile

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.catalog import store as cstore
from app.config import settings
from app.core import decision
from app.core.context import PipelineContext
from app.core.specs import CodeNeed, CodeRequirement, WorkflowSpec
from app.knowledge import industry, industry_ingest, industry_pipeline, store
from app.layers.codegen.layers import requirement_from_answer
from app.layers.codegen.profiles import PROFILES
from app.layers.industry_knowledge_layer import IndustryKnowledgeLayer
from app.process import store as pstore

BFSI = "domain.bfsi"
LENDING = "domain.bfsi.lending"
MORTGAGE = "domain.bfsi.lending.mortgage"
HEALTH = "domain.healthcare"
ORIGINATION = "process.mortgage_origination"
GOAL = "Assess mortgage affordability for a new loan application"

_SETTINGS = {"INDUSTRY_KNOWLEDGE_MODE": "auto", "INDUSTRY_JURISDICTIONS": "", "INDUSTRY_INCLUDE_NARROWER": True,
             "INDUSTRY_IN_CODEGEN": True, "INDUSTRY_PACK_SIZE": 20, "INDUSTRY_VIEW_SIZE": 6,
             "INDUSTRY_BODY_CHARS": 700, "INDUSTRY_CODE_ITEMS": 6, "INDUSTRY_AUTO_APPROVE": False,
             "INDUSTRY_MAX_EXCERPTS": 40}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def db(monkeypatch):
    """BFSI › Lending › Mortgage and Healthcare, System, and a mortgage-origination process linked to Mortgage."""
    for module in ("app.catalog.models", "app.process.models", "app.knowledge.models"):
        importlib.import_module(module)
    path = os.path.join(tempfile.mkdtemp(prefix="industry_"), "i.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(autocommit=False, autoflush=False, bind=engine))
    for name, value in _SETTINGS.items():
        monkeypatch.setattr(settings, name, value, raising=False)
    cstore.create_scheme("domain", "Domains")
    cstore.create_scheme("process", "Processes")
    cstore.create_concept(BFSI, "domain", "BFSI")
    cstore.create_concept(LENDING, "domain", "Lending", parent=BFSI)
    cstore.create_concept(MORTGAGE, "domain", "Mortgage", parent=LENDING)
    cstore.create_concept(HEALTH, "domain", "Healthcare")
    cstore.create_concept("domain.system", "domain", "System")
    cstore.create_concept(ORIGINATION, "process", "Mortgage origination")
    cstore.link_concepts(ORIGINATION, MORTGAGE)
    yield engine
    engine.dispose()


def _item(concept_id, title, body, category="regulation", strength="must", jurisdiction="global", **extra):
    return store.create_item({"kind": "reference", "concept_id": concept_id, "title": title, "body": body,
                              "category": category, "strength": strength, "jurisdiction": jurisdiction, **extra})


@pytest.fixture
def items(db):
    return {
        "reg": _item(LENDING, "Responsible lending checks",
                     "A lender must check creditworthiness before any loan offer.", jurisdiction="GB"),
        "rule": _item(LENDING, "Loan to value limit", "Loans above 90% loan to value need senior approval.",
                      category="business_rule", strength="should"),
        "apr": _item(BFSI, "APR", "Annual percentage rate: the yearly cost of credit including fees.",
                     category="definition", strength=None),
        "aff": _item(MORTGAGE, "Mortgage affordability assessment",
                     "Assess whether the borrower can afford the mortgage repayments under stressed interest rates."),
        "panel": _item(MORTGAGE, "Valuation panel review", "Surveyors on the valuation panel are reviewed every year.",
                       category="standard", strength="may"),
        "ca": _item(MORTGAGE, "California affordability disclosure",
                    "Give mortgage borrowers in California an affordability disclosure.", jurisdiction="US-CA"),
        "health": _item(HEALTH, "Clinical coding", "Claims must use the current clinical coding standard."),
    }


def _ids(rows):
    return [r["id"] for r in rows]


def _all():
    return store.list_items(kind="reference", status="active", embedding=True)


# --------------------------------------------------------------------------- items and the tree
def test_reference_items_are_builder_audience_and_normalised(db):
    it = store.create_item({"kind": "reference", "concept_id": LENDING, "title": "Glossary term", "body": "Text",
                            "category": "glossary", "audience": "runtime", "jurisdiction": "uk"})
    assert it["audience"] == "builder" and it["category"] == "definition" and it["jurisdiction"] == "UK"
    assert store.normalise_jurisdiction("worldwide") == "global" and store.normalise_jurisdiction("") == "global"
    with pytest.raises(store.KnowledgeError):
        store.create_item({"kind": "reference", "concept_id": "domain.nope", "title": "x", "body": "y"})


def test_the_boot_migration_moves_old_reference_rows_idempotently(db):
    from app.catalog.models import KnowledgeEntry
    from app.knowledge.models import KnowledgeItem

    s = database.SessionLocal()
    s.add(KnowledgeItem(kind="reference", category="glossary", title="Old", body="Old row", audience="runtime",
                        jurisdiction=None, status="active"))
    s.add(KnowledgeEntry(concept_id=LENDING, kind="glossary", title="LTV", body="Loan to value.", tags=["ltv"]))
    s.add(KnowledgeEntry(concept_id=LENDING, kind="best_practice", title="Explain", body="Explain refusals."))
    s.commit()
    s.close()
    assert store.ensure_schema()["copied"] == 2
    assert store.ensure_schema()["copied"] == 0  # idempotent
    rows = {i["title"]: i for i in store.list_items()}
    assert (rows["Old"]["audience"], rows["Old"]["jurisdiction"], rows["Old"]["category"]) == (
        "builder", "global", "definition")
    assert rows["LTV"]["kind"] == "reference" and rows["LTV"]["category"] == "definition"
    assert rows["LTV"]["origin"] == "seed" and rows["LTV"]["tags"] == ["ltv"]
    assert rows["Explain"]["kind"] == "guidance" and rows["Explain"]["category"] == "best_practice"


def test_check_node_accepts_only_the_domain_tree(db):
    for node in (BFSI, LENDING, MORTGAGE):
        assert industry.check_node(node) is None
    assert "Choose the industry" in industry.check_node(None)
    assert "does not exist" in industry.check_node("domain.nope")
    assert "not on a process" in industry.check_node(ORIGINATION)
    assert "System is not an industry" in industry.check_node("domain.system")
    assert [cstore.level_name("domain", cstore.get_concept(c)["level"]) for c in (BFSI, LENDING, MORTGAGE)] == [
        "industry", "domain", "subdomain"]
    assert industry.path_label(MORTGAGE) == "BFSI › Lending › Mortgage"


# --------------------------------------------------------------------------- scoping and ranking
def test_select_scopes_and_ranks(items):
    chosen = industry.select(GOAL, [LENDING], _all())
    ids = _ids(chosen)
    assert chosen[0]["id"] == items["reg"]["id"] and chosen[0]["relation"] == "exact"  # exact mandatory first
    assert items["rule"]["id"] in ids
    assert next(r for r in chosen if r["id"] == items["apr"]["id"])["relation"] == "inherited"
    assert next(r for r in chosen if r["id"] == items["aff"]["id"])["relation"] == "narrower"  # matches the request
    assert items["panel"]["id"] not in ids  # an unrelated narrower item
    assert items["health"]["id"] not in ids  # another industry
    assert all("embedding" not in r for r in chosen)
    assert industry.select(GOAL, [], _all()) == []
    assert industry.select(GOAL, ["domain.system"], _all()) == []


def test_a_process_node_scopes_to_its_domain_and_jurisdictions_filter(items, monkeypatch):
    assert industry.run_domains([ORIGINATION, "domain.system", "nope"]) == [MORTGAGE]
    ids = _ids(industry.select(GOAL, [ORIGINATION], _all()))
    assert items["panel"]["id"] in ids and items["reg"]["id"] in ids  # exact Mortgage items and inherited ones
    monkeypatch.setattr(settings, "INDUSTRY_JURISDICTIONS", "GB")
    gb = _ids(industry.select(GOAL, [ORIGINATION], _all()))
    assert items["reg"]["id"] in gb and items["ca"]["id"] not in gb and items["apr"]["id"] in gb  # global passes
    monkeypatch.setattr(settings, "INDUSTRY_JURISDICTIONS", "US")
    us = _ids(industry.select(GOAL, [ORIGINATION], _all()))
    assert items["ca"]["id"] in us and items["reg"]["id"] not in us


def test_views_route_categories_and_render(items):
    assert "decomposition" in industry.views_for(items["reg"]) and "code" in industry.views_for(items["reg"])
    assert "agent_rules" not in industry.views_for(items["apr"])
    pack = run(industry.resolve(None, GOAL, [LENDING]))
    assert pack["enabled"] and pack["domains"] == [{"id": LENDING, "path": "BFSI › Lending"}]
    text = industry.render(pack, "decomposition")
    lines = text.splitlines()
    assert lines[0] == "── INDUSTRY KNOWLEDGE: BFSI › Lending ──"
    assert lines[2] == (f"- [industry:{items['reg']['id']}] MANDATORY · Regulation · GB · BFSI › Lending — "
                        f"Responsible lending checks: A lender must check creditworthiness before any loan offer.")
    assert lines[-1] == industry.REFS_INSTRUCTION
    assert "APR" not in industry.render(pack, "agent_rules")
    assert industry.render(None, "design") == "" and industry.render(pack, "nonexistent_view") == ""
    assert industry.summary_line(pack).endswith("for BFSI › Lending.")


# --------------------------------------------------------------------------- the decision layers
class _Probe(decision.DecisionLayer):
    name, phase, industry_view = "probe", "probe", "decomposition"

    def build_prompt(self, ctx):
        return "system", "USER PROMPT"

    def apply(self, ctx, data):
        ctx.metadata["applied"] = True


async def _done(ctx):
    return ctx


def test_a_decision_layer_reads_the_pack_and_records_known_refs(items, monkeypatch):
    seen = []
    reg = f"industry:{items['reg']['id']}"

    async def decide(client, model, system, user, phase="decision", **kw):
        seen.append(user)
        return json.dumps({"industry_refs": [reg, f"[{reg}]", "industry:99999", {"ref": reg}], "reasoning": "r"})

    monkeypatch.setattr(decision, "decide", decide)
    ctx = PipelineContext(query="q", client=None)
    run(_Probe().process(ctx, _done))
    assert seen[0] == "USER PROMPT"  # unchanged without a pack
    industry_pipeline.attach(ctx, run(industry.resolve(None, GOAL, [LENDING])))
    run(_Probe().process(ctx, _done))
    assert seen[1].startswith("USER PROMPT\n\n── INDUSTRY KNOWLEDGE: BFSI › Lending ──")
    used = industry_pipeline.all_usage(ctx)["probe"]
    assert [(u["ref"], u["how"], u["item_id"]) for u in used] == [(reg, "cited", items["reg"]["id"])]


class _Sink:
    def __init__(self):
        self.events = []

    def put_nowait(self, e):
        self.events.append(e)

    def named(self, name):
        return [e.data for e in self.events if getattr(e, "event", None) == name]


def _workflow_ctx(goal="Tidy the shared drive folders"):
    ctx = PipelineContext(query=goal, client=None)
    ctx.workflow_spec = WorkflowSpec(goal=goal, workflow_name="origination_wf", inventory={"scope": {"scoped": False}})
    ctx.event_queue = _Sink()
    ctx.metadata["process_context"] = {
        "enabled": True, "documents": [{"id": 7, "concept_id": ORIGINATION}],
        "process": {"name": "Mortgage origination"}, "objective": "Originate mortgages after an affordability check",
        "triggers": [], "stages": [], "controls": [], "risks": [], "regulations": [],
        "data_entities": []}
    return ctx


def test_the_layer_scopes_from_the_process_document_and_persists_usage(items):
    ctx = _workflow_ctx()
    aff = f"industry:{items['aff']['id']}"

    async def later(c):
        industry_pipeline.record_refs(c, "design", {"industry_refs": [aff]})
        return c

    run(IndustryKnowledgeLayer("workflow").process(ctx, later))
    event = ctx.event_queue.named("industry_knowledge")[0]
    assert event["enabled"] and event["domains"][0]["id"] == MORTGAGE  # the goal matched nothing
    assert aff in [i["ref"] for i in event["items"]]
    rows = pstore.usage(subject_id="origination_wf", source_type="industry")
    assert [(r["element"], r["layer"], r["subject_type"]) for r in rows] == [(aff, "design", "workflow")]
    assert pstore.usage(subject_id="origination_wf") == []  # process-document usage untouched
    stats = store.get_item(items["aff"]["id"])["stats"]
    assert stats["used"] == 1 and stats["accepted_builds"] == 1
    assert ctx.event_queue.named("industry_knowledge_applied")


def test_off_mode_and_the_per_run_request(items, monkeypatch):
    from app.routes.runs import ProcessKnowledgeRequest

    ctx = _workflow_ctx()
    ctx.process_request = {"industry": {"mode": "off"}}
    assert industry_pipeline.industry_request(ctx) == {"mode": "off"}
    run(IndustryKnowledgeLayer("workflow").process(ctx, _done))
    assert industry_pipeline.active(ctx) is None
    assert ctx.event_queue.named("industry_knowledge")[0]["enabled"] is False
    assert "Off — building without industry knowledge." in json.dumps(ctx.metadata, default=str, ensure_ascii=False)
    monkeypatch.setattr(settings, "INDUSTRY_KNOWLEDGE_MODE", "off")
    assert run(industry.resolve(None, GOAL, [LENDING])) is None
    assert run(industry.resolve(None, GOAL, [LENDING], mode="auto"))["enabled"]
    assert ProcessKnowledgeRequest(industry={"mode": "off"}).industry.mode == "off"
    assert ProcessKnowledgeRequest().industry is None
    with pytest.raises(ValidationError):
        ProcessKnowledgeRequest(industry={"mode": "sometimes"})


# --------------------------------------------------------------------------- code generation
def test_code_generation_gets_the_matching_items(items, monkeypatch):
    ctx = PipelineContext(query="q", client=None)
    industry_pipeline.attach(ctx, run(industry.resolve(None, GOAL, [LENDING])))
    got = industry_pipeline.code_items(ctx, "Check the loan to value limit before senior approval")
    titles = [g["title"] for g in got]
    assert "Loan to value limit" in titles and "APR" not in titles  # an unrelated definition stays out
    rule = next(g for g in got if g["title"] == "Loan to value limit")
    assert rule["force"] == "RECOMMENDED" and rule["ref"] == f"industry:{items['rule']['id']}"
    need = CodeNeed(purpose="tool", intent="Check the loan to value limit", industry_knowledge=got)
    prompt = PROFILES["tool"].author_user(need, None)
    assert "## Industry knowledge the code must follow" in prompt and f"[{rule['ref']}]" in prompt
    req = requirement_from_answer({"name": "ltv check", "industry_refs": [rule["ref"], "industry:99999", "x"]}, need)
    assert req.industry_refs == [rule["ref"]]  # only the refs it was given
    assert req.as_request()["industry_knowledge"] == got
    assert CodeRequirement.from_dict(req.as_request()).industry_knowledge == got
    bare = requirement_from_answer({"name": "plain"}, CodeNeed(intent="plain"))
    assert "industry_knowledge" not in bare.as_request()
    assert "Industry knowledge" not in PROFILES["tool"].author_user(CodeNeed(intent="plain"), None)
    monkeypatch.setattr(settings, "INDUSTRY_IN_CODEGEN", False)
    assert industry_pipeline.code_items(ctx, "Check the loan to value limit") == []


# --------------------------------------------------------------------------- packs and documents
def test_a_structured_pack_imports_as_approved_and_dedupes(db):
    pack = {"format": industry_ingest.PACK_FORMAT, "jurisdiction": "GB", "entries": [
        {"category": "regulation", "force": "mandatory", "title": "Stress test rates", "body": "Stress at +3%.",
         "node": MORTGAGE, "tags": ["stress"], "source_page": 4},
        {"category": "glossary", "force": "informational", "title": "Term", "body": "A term.", "node": HEALTH},
        {"title": "", "body": "no title"}]}
    out = industry_ingest.import_pack(pack, LENDING)
    assert out["created"] == 2 and len(out["notes"]) == 2
    rows = {i["title"]: i for i in store.list_items(kind="reference")}
    assert rows["Stress test rates"]["status"] == "active" and rows["Stress test rates"]["concept_id"] == MORTGAGE
    assert rows["Stress test rates"]["strength"] == "must" and rows["Stress test rates"]["jurisdiction"] == "GB"
    assert rows["Stress test rates"]["source_ref"]["page"] == 4
    assert rows["Term"]["concept_id"] == LENDING and rows["Term"]["category"] == "definition"  # outside the subtree
    again = industry_ingest.import_pack(pack, LENDING)
    assert again["created"] == 0 and again["skipped_duplicates"] == 2
    parsed = industry_ingest.parse_pack(industry_ingest.pack_template_csv().encode("utf-8"), "pack.csv")
    assert parsed["entries"][0]["tags"] == ["affordability", "responsible lending"]
    assert industry_ingest.parse_pack(json.dumps(industry_ingest.pack_template()).encode(), "p.json")["entries"]
    assert industry_ingest.parse_pack(b"%PDF-1.4 not a pack", "rules.pdf") is None


def test_distillation_files_within_the_subtree_and_refuses_process_documents(db, monkeypatch):
    answers = []

    async def decide(client, model, system, user, phase="decision", **kw):
        assert phase == "industry_distill"
        assert f"- {MORTGAGE} — Mortgage" in system and HEALTH not in system
        return json.dumps(answers.pop(0))

    monkeypatch.setattr(decision, "decide", decide)
    answers.append({"document_type": "industry_reference", "items": [
        {"category": "regulation", "force": "mandatory", "title": "Affordability", "body": "Assess affordability.",
         "node": MORTGAGE, "confidence": "high"},
        {"category": "risk", "force": "recommended", "title": "Fraud", "body": "Watch for income fraud.",
         "node": HEALTH}]})
    out = run(industry_ingest.add_source(None, LENDING, text="Lenders must assess affordability.", title="Handbook"))
    assert out["created"] == 2
    rows = {i["title"]: i for i in store.list_items(kind="reference")}
    assert rows["Affordability"]["concept_id"] == MORTGAGE and rows["Fraud"]["concept_id"] == LENDING
    assert {r["status"] for r in rows.values()} == {"proposed"}
    answers.append({"document_type": "process_document", "items": [
        {"title": "Step one", "body": "Our team calls the customer.", "category": "process"}]})
    refused = run(industry_ingest.add_source(None, LENDING, text="Our team calls the customer.", title="SOP"))
    assert refused["created"] == 0 and any("Processes page" in n for n in refused["notes"])
    with pytest.raises(store.KnowledgeError):
        run(industry_ingest.add_source(None, ORIGINATION, text="x"))


# --------------------------------------------------------------------------- run time
def test_the_run_time_graph_tool_reads_no_industry_knowledge(items):
    from app.rag import domain_search
    from app.services import tool_registry

    result = run(domain_search.search(None, "mortgage affordability", [], domains=[LENDING]))
    assert result["knowledge"]["entries"] == [] and result["domains"] == []
    assert "affordability assessment" not in domain_search.render(result).lower()
    assert domain_search.has_coverage([], [LENDING]) is False
    params = tool_registry.ALL_TOOLS[tool_registry.DOMAIN_SEARCH_TOOL]["function"]["parameters"]["properties"]
    assert "domain" not in params and "domains" not in params


# --------------------------------------------------------------------------- API
@pytest.fixture
def api(items):
    from fastapi.testclient import TestClient

    from app.dependencies import get_ai_client
    from app.main import app

    app.dependency_overrides[get_ai_client] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.pop(get_ai_client, None)


def test_the_api(api, items):
    base = "/api/industry-knowledge"
    r = api.post(f"{base}/items", json={"concept_id": LENDING, "title": "Credit file", "body": "Keep it 6 years.",
                                        "category": "regulation", "strength": "must", "jurisdiction": "uk"})
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["path"] == "BFSI › Lending" and created["jurisdiction"] == "UK" and created["level"] == 2
    assert api.post(f"{base}/items", json={"concept_id": ORIGINATION, "title": "x", "body": "y"}).status_code == 400
    nodes = {n["id"]: n for n in api.get(f"{base}/tree").json()["nodes"]}
    assert "domain.system" not in nodes
    assert nodes[LENDING]["counts"]["active"] == 3 and nodes[BFSI]["counts"]["approved_below"] == 6
    listed = api.get(f"{base}/items", params={"node": MORTGAGE}).json()["items"]
    relations = {i["title"]: i["relation"] for i in listed}
    assert relations["Mortgage affordability assessment"] == "exact" and relations["Credit file"] == "inherited"
    assert "Clinical coding" not in relations
    preview = api.post(f"{base}/preview", json={"goal": GOAL, "concept_ids": [LENDING],
                                                "code_text": "loan to value limit"}).json()
    assert preview["pack"]["enabled"] and "decomposition" in preview["planning"]
    assert "Loan to value limit" in [c["title"] for c in preview["code_items"]]
    assert preview["code_text"].startswith("## Industry knowledge the code must follow")
    config = api.get(f"{base}/config").json()
    assert config["settings"]["mode"] == "auto" and {c["id"] for c in config["categories"]} == set(
        store.INDUSTRY_CATEGORIES)
    csv_text = api.get(f"{base}/template", params={"format": "csv"})
    assert csv_text.status_code == 200 and csv_text.text.startswith("category,force,title,body")
    assert api.get("/api/ontology/knowledge").status_code in (404, 405)
