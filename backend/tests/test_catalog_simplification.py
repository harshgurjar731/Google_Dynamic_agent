"""The catalog simplification: moved modules whose old import paths are aliases, one tagger, one tokenizer, closed
vocabularies and one tree. A temporary SQLite database is loaded from the real seed; nothing else is called."""
from __future__ import annotations

import asyncio
import importlib
import os
import tempfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(scope="module")
def seeded_engine():
    for module in ("app.catalog.models", "app.knowledge.models", "app.process.models"):
        importlib.import_module(module)
    path = os.path.join(tempfile.mkdtemp(prefix="catalog_"), "c.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(bind=engine)
    yield engine
    engine.dispose()


@pytest.fixture
def db(seeded_engine, monkeypatch):
    """The catalog, knowledge and process models in a temporary database, loaded from the seed once per module."""
    from app.catalog import seed_loader, store

    Session = sessionmaker(autocommit=False, autoflush=False, bind=seeded_engine)
    monkeypatch.setattr(database, "SessionLocal", Session)
    if not store.list_concepts("capability"):
        seed_loader.load_seed()
    return Session


# --------------------------------------------------------------------------- imports
@pytest.mark.parametrize("old, new", [
    ("app.ontology.autotag", "app.catalog.tagging"),
    ("app.ontology.backfill", "app.catalog.tagging"),
    ("app.ontology.classifier", "app.catalog.tagging"),
    ("app.ontology.matcher", "app.catalog.match"),
    ("app.ontology.store", "app.catalog.store"),
    ("app.ontology.vocab", "app.catalog.vocab"),
    ("app.ontology.models", "app.catalog.models"),
    ("app.ontology.seed_loader", "app.catalog.seed_loader"),
    ("app.ontology.knowledge", "app.knowledge.reference"),
])
def test_old_import_paths_are_the_same_module_objects(old, new):
    assert importlib.import_module(old) is importlib.import_module(new)


def test_the_graph_modules_stay_where_they_were():
    graph = importlib.import_module("app.ontology.graph")
    assert graph.__name__ == "app.ontology.graph" and callable(graph.build_graph)
    assert "knowledge" in graph.NODE_KINDS and "agent_type" in graph.NODE_KINDS


# --------------------------------------------------------------------------- one tokenizer
def test_the_stopword_sets_match_what_each_matcher_had():
    from app.catalog import match

    for word in ("workflow", "agent", "process", "data", "automate", "the"):
        assert word in match.GOAL_STOPWORDS
    assert match.PROCESS_STOPWORDS == match.GOAL_STOPWORDS | {"processes", "please", "want", "need"}
    assert match.QUESTION_STOPWORDS == match.GOAL_STOPWORDS - {"process", "data"}


def test_each_matcher_tokenizes_as_before():
    from app.catalog.match import PROCESS_STOPWORDS, QUESTION_STOPWORDS, tokens

    text = "Please build a workflow to process mortgage data for UK applicants, v2!"
    assert tokens(text) == ["please", "mortgage", "applicants"]  # goal matching: 3+ letters, goal stopwords
    assert tokens(text, PROCESS_STOPWORDS) == ["mortgage", "applicants"]
    assert tokens(text, QUESTION_STOPWORDS) == ["please", "process", "mortgage", "data", "applicants"]
    assert tokens(text, ()) == ["please", "build", "workflow", "process", "mortgage", "data", "for", "applicants"]
    assert tokens(None) == []


# --------------------------------------------------------------------------- one tagger
def test_tag_dispatches_to_fast_mode_and_falls_back_from_accurate(monkeypatch):
    from app.catalog import tagging

    calls = []
    monkeypatch.setattr(tagging, "annotate_agent", lambda *a, **k: calls.append(("fast", a[0])) or {"has_tier": ["x"]})

    async def nothing(*a, **k):
        calls.append(("accurate", a[2]))
        return {}

    async def wrote(*a, **k):
        calls.append(("accurate", a[2]))
        return {"serves_domain": ["domain.lending"]}

    assert run(tagging.tag("agent", "a1", name="Underwriter")) == {"has_tier": ["x"]}
    monkeypatch.setattr(tagging, "classify_and_apply", nothing)
    assert run(tagging.tag("agent", "a2", mode="accurate", client=object())) == {"has_tier": ["x"]}
    monkeypatch.setattr(tagging, "classify_and_apply", wrote)
    assert run(tagging.tag("agent", "a3", mode="accurate", client=object())) == {"serves_domain": ["domain.lending"]}
    assert run(tagging.tag("agent", "a4", mode="accurate", client=None)) == {"has_tier": ["x"]}  # no client: fast
    assert calls == [("fast", "a1"), ("accurate", "a2"), ("fast", "a2"), ("accurate", "a3"), ("fast", "a4")]


def test_the_process_classifier_keeps_its_meaning():
    from app.catalog import tagging
    from app.process import classifier

    assert classifier.classify is tagging.place_document
    assert classifier.from_document is tagging.place_from_document
    assert classifier.from_goal is tagging.place_from_goal


# --------------------------------------------------------------------------- closed vocabularies
def test_the_capability_enum_is_the_seeded_vocabulary(db):
    from app.catalog import store, vocab

    seeded = {c["id"] for c in store.list_concepts("capability")}
    assert seeded == set(vocab.CAPABILITIES)
    assert vocab.capability_covers("capability.integration.read", "capability.integration")
    assert vocab.capability_covers("capability.reasoning", "capability.reasoning")
    assert not vocab.capability_covers("capability.integration", "capability.integration.read")
    assert not vocab.capability_covers("capability.reasoning_x", "capability.reasoning")
    for cid in seeded:
        parent = store.get_concept(cid)["parent_id"]
        assert parent is None or vocab.capability_covers(cid, parent)  # the tree is a prefix tree


def test_closed_schemes_refuse_edits(db):
    from app.catalog import store, vocab

    for scheme in vocab.CLOSED_SCHEMES:
        with pytest.raises(store.VocabularyError, match="closed vocabulary"):
            store.create_concept(f"{scheme}.extra", scheme, "Extra")
    with pytest.raises(store.VocabularyError, match="already exists"):
        store.create_concept("capability.reasoning", "domain", "Reasoning")  # an open scheme still checks ids


def test_the_agent_type_seed_matches_the_enums(db):
    from app.catalog import store, vocab

    types = {c["id"] for c in store.list_concepts("agent_type")}
    patterns = {c["id"] for c in store.list_concepts("agent_pattern")}
    # "none" is never a tag (archetype.tag skips it), so the seed has no concept for it.
    assert types == {vocab.agent_type_concept(t) for t in vocab.AgentType if t != vocab.AgentType.NONE}
    assert patterns == {vocab.agent_pattern_concept(p) for p in vocab.AgentPattern}


# --------------------------------------------------------------------------- one tree
def test_the_tree_shows_processes_under_their_domain(db):
    from app.catalog import store

    domain = next(c["id"] for c in store.list_concepts("domain") if c["parent_id"])
    leaf = store.ensure_tree_path(domain, ["Claims intake", "Fraud triage"], source="test")
    parent = store.tree_parent(leaf)
    assert store.tree_path(leaf)[-3:] == [domain, parent, leaf]
    assert parent in store.tree_children(domain)  # linked part_of_domain, not a parent_id
    assert leaf in store.tree_descendants(domain)
    assert domain in store.tree_ancestors(leaf)


def test_ensure_tree_path_creates_once_then_reuses(db):
    from app.catalog import store

    domain = next(c["id"] for c in store.list_concepts("domain") if c["parent_id"])
    first = store.ensure_tree_path(domain, ["Collections", "Early arrears"])
    again = store.ensure_tree_path(domain, ["  collections ", "EARLY ARREARS"])
    assert again == first and first.startswith("process.")
    other = store.ensure_tree_path(domain, ["Collections", "Late arrears"])
    assert store.tree_parent(other) == store.tree_parent(first)
    assert store.ensure_tree_path(domain, []) == domain
    with pytest.raises(store.VocabularyError):
        store.ensure_tree_path("domain.nowhere", ["X"])


def test_the_graph_draws_archetypes_and_knowledge_items(db, monkeypatch):
    from app.catalog import store
    from app.knowledge import store as kstore
    from app.ontology import graph

    async def inventory(client):
        return {"agents": [{"id": "a1", "name": "Underwriter"}], "tools": [], "connectors": [], "libraries": [],
                "workflows": []}

    monkeypatch.setattr(graph, "_fetch_inventory", inventory)
    store.annotate("agent", "a1", "has_agent_type", "agent_type.task", source="test")
    store.annotate("agent", "a1", "has_pattern", "agent_pattern.reflective", source="test")
    domain = next(c["id"] for c in store.list_concepts("domain"))
    item = kstore.create_item({"kind": "guidance", "title": "Check twice", "body": "Reflect on risky answers.",
                               "concept_id": domain})
    out = run(graph.build_graph(kinds=None, include_processes=True))
    nodes = {n["id"]: n for n in out["nodes"]}
    assert nodes["agent_type.task"]["kind"] == "agent_type"
    assert nodes["agent_pattern.reflective"]["kind"] == "agent_pattern"
    edges = {(e["source"], e["target"], e["kind"]) for e in out["edges"]}
    assert ("agent:a1", "agent_type.task", "has_agent_type") in edges
    assert ("agent:a1", "agent_pattern.reflective", "has_pattern") in edges
    knode = f"knowledge:{item['id']}"
    assert nodes[knode]["kind"] == "knowledge" and nodes[knode]["knowledge_kind"] == "guidance"
    assert (knode, domain, "about") in edges
