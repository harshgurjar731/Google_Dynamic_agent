"""One knowledge store, one usage table, and the guidance half of KnowledgeContextLayer. Everything runs against a
temporary SQLite database; no model, embedding or Google Cloud call is made."""
from __future__ import annotations

import asyncio
import os
import tempfile
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app import database
from app.core.context import PipelineContext
from app.knowledge import pipeline as kp
from app.knowledge import reference, retrieval, store
from app.layers import knowledge_context_layer as kcl


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def db(monkeypatch):
    """Temporary catalog, knowledge and process tables, with two concepts and legacy industry_knowledge rows."""
    for module in ("app.catalog.models", "app.knowledge.models", "app.process.models"):
        __import__(module)
    from app.catalog.models import Concept, ConceptScheme

    path = os.path.join(tempfile.mkdtemp(prefix="kctx_"), "k.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(bind=engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with Session() as s:
        s.add(ConceptScheme(id="domain", label="Domain"))
        s.add(Concept(id="domain.lending", scheme_id="domain", label="Lending", synonyms=[]))
        s.add(Concept(id="domain.lending.mortgage", scheme_id="domain", label="Mortgage", parent_id="domain.lending",
                      synonyms=[]))
        s.commit()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO industry_knowledge (id, concept_id, kind, title, body, tags, as_of, source) "
                          "VALUES "
                          "(1, 'domain.lending', 'glossary', 'LTV', 'Loan to value.', '[\"ratio\"]', '2025', 'seed'), "
                          "(2, 'domain.lending', 'best_practice', 'Stress test', 'Stress-test affordability.', "
                          "'[]', NULL, 'user'), "
                          "(3, 'domain.lending', 'regulation', 'Consumer Duty', 'Good outcomes.', NULL, NULL, 'seed')"))
    monkeypatch.setattr(database, "SessionLocal", Session)
    yield engine
    engine.dispose()


def _guidance(title, body, **extra):
    return store.create_item({"kind": "guidance", "title": title, "body": body, **extra})


# --------------------------------------------------------------------------- store and reference
def test_legacy_industry_knowledge_is_copied_once(db):
    assert store.ensure_schema() == {"copied": 3}
    assert store.ensure_schema() == {"copied": 0}  # keyed on legacy_id
    refs = {i["title"]: i for i in store.list_items(kind="reference")}
    assert set(refs) == {"LTV", "Consumer Duty"}
    assert refs["LTV"]["category"] == "definition" and refs["LTV"]["origin"] == "seed"
    assert refs["Consumer Duty"]["category"] == "regulation"
    assert all(r["audience"] == "builder" and r["jurisdiction"] == "global" for r in refs.values())
    (practice,) = store.list_items(kind="guidance")
    assert practice["title"] == "Stress test" and practice["category"] == "best_practice"
    assert practice["strength"] == "should" and practice["origin"] == "migrated"


def test_the_reference_api_keeps_its_shape(db):
    store.ensure_schema()
    entries = reference.list_entries(concept_id="domain.lending")
    assert {e["title"] for e in entries} == {"LTV", "Consumer Duty"}
    assert set(entries[0]) == {"id", "concept_id", "kind", "title", "body", "tags", "as_of", "source"}
    assert [e["title"] for e in reference.list_entries(kind="glossary")] == ["LTV"]  # legacy kind names still work
    made = reference.upsert_entry("domain.lending", "APR", "Annual rate.", kind="glossary", tags=["rate"])
    assert made["kind"] == "definition" and made["source"] == "user"
    again = reference.upsert_entry("domain.lending", "APR", "Annual percentage rate.")
    assert again["id"] == made["id"] and again["body"] == "Annual percentage rate."
    assert reference.counts() == {"entries": 3, "concepts": 1}
    with pytest.raises(ValueError, match="does not exist"):
        reference.upsert_entry("domain.nowhere", "x", "y")
    assert not hasattr(reference, "search")  # nothing searches it at run time any more
    import app.ontology.knowledge as old_path

    assert old_path is reference


@pytest.mark.parametrize("data, message", [
    ({"kind": "rumour", "title": "t", "body": "b"}, "kind must be one of"),
    ({"kind": "guidance", "title": "", "body": "b"}, "title and body are both required"),
    ({"kind": "guidance", "title": "t", "body": "b", "category": "vibes"}, "category 'vibes' is not valid"),
    ({"kind": "guidance", "title": "t", "body": "b", "strength": "maybe"}, "strength must be one of"),
    ({"kind": "guidance", "title": "t", "body": "b", "audience": "everyone"}, "audience must be one of"),
    ({"kind": "guidance", "title": "t", "body": "b", "conditions": [{"attribute": "x", "op": "like"}]},
     "Each condition needs"),
    ({"kind": "guidance", "title": "t", "body": "b", "concept_id": "domain.nowhere"}, "does not exist"),
])
def test_validation_rejects_bad_items(db, data, message):
    with pytest.raises(store.KnowledgeError, match=message):
        store.create_item(data)


def test_reference_items_are_always_for_the_builder(db):
    item = store.create_item({"kind": "reference", "title": "Basel", "body": "Capital rules", "audience": "runtime",
                              "category": "best_practice", "jurisdiction": "uk"})
    assert item["audience"] == "builder" and item["category"] == "business_rule" and item["jurisdiction"] == "UK"


# --------------------------------------------------------------------------- selection
def test_conditions_evaluate_to_true_false_or_unknown():
    facts = {"requirements": {"complexity": "complex", "tools": ["search", "calc"]}, "governance": {}}
    cond = lambda attr, op, value=None: [{"attribute": attr, "op": op, "value": value}]  # noqa: E731
    assert retrieval.evaluate([], facts) == "true"
    assert retrieval.evaluate(cond("requirements.complexity", "eq", "COMPLEX"), facts) == "true"
    assert retrieval.evaluate(cond("requirements.complexity", "ne", "complex"), facts) == "false"
    assert retrieval.evaluate(cond("requirements.tools", "in", ["calc"]), facts) == "true"
    assert retrieval.evaluate(cond("requirements.tools", "not_in", ["calc"]), facts) == "false"
    assert retrieval.evaluate(cond("requirements.tools", "contains", "sea"), facts) == "true"
    assert retrieval.evaluate(cond("governance.risk.rating", "eq", "high"), facts) == "unknown"
    assert retrieval.evaluate(cond("governance.risk.rating", "exists"), facts) == "false"
    both = cond("requirements.complexity", "eq", "complex") + cond("governance.risk.rating", "eq", "high")
    assert retrieval.evaluate(both, facts) == "unknown"


def test_select_filters_by_scope_and_conditions_and_ranks_by_strength(db):
    _guidance("Generic may", "x", strength="may")
    _guidance("Generic must", "x", strength="must")
    _guidance("Mortgage only", "x", concept_id="domain.lending.mortgage")
    _guidance("Simple only", "x", conditions=[{"attribute": "requirements.complexity", "op": "eq", "value": "simple"}])
    _guidance("Unknown condition", "x", conditions=[{"attribute": "governance.risk.rating", "op": "eq", "value": "h"}])
    _guidance("Agents only", "x", subject="agent")
    facts = {"requirements": {"complexity": "complex"}}
    titles = [r["title"] for r in retrieval.select("x", facts=facts, subject="workflow")]
    assert titles[0] == "Generic must" and titles[-1] == "Generic may"
    assert "Mortgage only" not in titles and "Simple only" not in titles and "Agents only" not in titles
    assert "Unknown condition" in titles
    scoped = [r["title"] for r in retrieval.select("x", concept_ids=["domain.lending"], facts=facts)]
    assert "Mortgage only" in scoped  # the scope takes in the concept's descendants


def test_pack_views_follow_the_category():
    items = [{"id": 1, "title": "Gov", "category": "governance", "strength": "must"},
             {"id": 2, "title": "Mine", "category": "governance", "layers": ["code"]},
             {"id": 3, "title": "Any", "category": "best_practice"}]
    pack = retrieval.build_pack(items)
    assert pack["views"]["guardrail"] == [1, 3] and pack["views"]["code"] == [2, 3]
    assert set(pack["views"]) == set(retrieval.ALL_VIEWS)
    assert pack["refs"]["guidance:1"]["strength"] == "must"
    assert retrieval.summary_line(pack) == "3 guidance item(s) in scope (1 must/avoid)."


# --------------------------------------------------------------------------- the decision prompt
def _ctx(**request):
    ctx = PipelineContext(query="Plan mortgage approvals", client=None)
    ctx.guidance_request = request or {"mode": "auto"}
    return ctx


def test_no_guidance_means_nothing_is_set_and_the_prompt_is_unchanged(db):
    ctx = _ctx()
    assert run(kcl.resolve_guidance(ctx, "Plan mortgage approvals", [], {}, "both")) is None
    assert kp.CONTEXT_KEY not in ctx.metadata and kp.USAGE_KEY not in ctx.metadata
    assert kp.block(ctx, "design") == "" and kp.items(ctx) == []
    kp.record_applied(ctx, "design", [1], "applied")
    assert kp.all_usage(ctx) == {}


def test_guidance_reaches_the_prompt_as_a_block(db):
    item = _guidance("Name steps", "Name each step after its outcome", category="naming", strength="must")
    ctx = _ctx()
    pack = run(kcl.resolve_guidance(ctx, "Plan mortgage approvals", [], {}, "both"))
    assert [i["id"] for i in pack["items"]] == [item["id"]]
    block = kp.block(ctx, "design")
    assert block.startswith("\n\n## Build guidance") and f"[guidance:{item['id']}] MUST — Name steps" in block
    assert kp.block(ctx, "code") == ""  # naming guidance is not for code


# --------------------------------------------------------------------------- modes and usage
def test_off_and_selected_modes(db):
    a = _guidance("First", "one")
    b = _guidance("Second", "two")
    assert run(kcl.resolve_guidance(_ctx(mode="off"), "x", [], {}, "both")) is None
    assert run(kcl.resolve_guidance(_ctx(mode="selected"), "x", [], {}, "both")) is None
    pack = run(kcl.resolve_guidance(_ctx(mode="selected", item_ids=[b["id"]]), "x", [], {}, "both"))
    assert [i["id"] for i in pack["items"]] == [b["id"]] and pack["mode"] == "selected"
    store.set_status(a["id"], "retired")
    store.set_status(b["id"], "retired")
    assert run(kcl.resolve_guidance(_ctx(), "x", [], {}, "both")) is None  # auto with nothing active


def test_usage_shares_one_table_without_mixing_kinds(db):
    from app.process import store as pstore

    item = _guidance("Name steps", "Name each step", category="naming")
    ctx = _ctx()
    run(kcl.resolve_guidance(ctx, "x", [], {}, "both"))
    used = kp.record_refs(ctx, "design", {"guidance_refs": [f"[guidance:{item['id']}]", "guidance:999", None]})
    assert [u["item_id"] for u in used] == [item["id"]]
    assert kp.record_refs(ctx, "design", {"guidance_refs": [f"guidance:{item['id']}"]}) == []  # once per target
    assert kp.persist(ctx, "workflow", "loans", "Loans") == 1
    pstore.record_usage([{"document_id": 5, "subject_type": "workflow", "subject_id": "loans", "layer": "design",
                          "element": "stage:pay"}])
    guidance_rows = pstore.usage(source_type="guidance")
    process_rows = pstore.usage()
    assert [r["element"] for r in guidance_rows] == [f"guidance:{item['id']}"]
    assert [r["element"] for r in process_rows] == ["stage:pay"]
    assert len(pstore.usage(source_type=None)) == 2
    assert store.get_item(item["id"])["stats"]["used"] == 1


def test_the_guidance_request_rides_inside_the_knowledge_request():
    from app.routes.runs import ProcessKnowledgeRequest

    req = ProcessKnowledgeRequest.model_validate({"enabled": True, "guidance": {"mode": "selected", "item_ids": [3]}})
    ctx = SimpleNamespace(process_request=req.model_dump())
    assert kcl.guidance_request(ctx) == {"mode": "selected", "item_ids": [3]}
    assert kcl.guidance_request(SimpleNamespace(process_request=None)) == {}
    with pytest.raises(Exception):
        ProcessKnowledgeRequest.model_validate({"guidance": {"mode": "sometimes"}})
