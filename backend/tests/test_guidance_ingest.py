"""Knowledge sources (knowledge.ingest): extract, distil, scope, de-duplicate, embed and flag conflicts, with a fake
Google Cloud client. The embedding similarity is synthetic: each text maps to a fixed direction by keyword."""
from __future__ import annotations

import asyncio
import json
import math
import os
import tempfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.core import decision
from app.knowledge import distill, ingest, store

FIXTURE = Path(__file__).parent / "fixtures" / "p2p_recommendations.json"

PAGES = ["# Reviews\nA person reviews every payment above the limit.",
         "# Batching\nBatch invoice runs nightly.\n\n# Standards\nThe 2% match tolerance is a standard."]


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- fakes
def _direction(text: str):
    low = text.lower()
    if "skip" in low or "never" in low:  # the opposite advice, on almost the same topic
        return [0.9, 0.42, 0.0]
    if "review" in low:
        return [1.0, 0.0, 0.0]
    if "batch" in low:
        return [0.0, 1.0, 0.0]
    return [0.0, 0.0, 1.0]


class FakeClient:
    """OCR returns two pages; embeddings map each text to a fixed direction by keyword."""

    def __init__(self, embeddings=True):
        self.ocr_calls = []
        self.embedded = []
        client = self

        class _Ocr:
            def process(self, document, model, table_format):
                client.ocr_calls.append((document["type"], model, table_format))
                return {"model": "gemini-ocr", "pages": [{"markdown": p} for p in PAGES]}

        class _Embeddings:
            def create(self, model, inputs, task):
                if not embeddings:
                    raise RuntimeError("embeddings are unavailable")
                client.embedded.extend(inputs)
                return {"data": [{"embedding": _direction(t)} for t in inputs]}

        self.ocr = _Ocr()
        self.embeddings = _Embeddings()


def _item(title, body, **extra):
    return {"kind": "guidance", "category": "governance", "title": title, "body": body, "strength": "must",
            "confidence": "high", "page": 1, "quote": body[:40], **extra}


DISTILLED = [
    _item("Review large payments", "A person reviews every payment above the limit.",
          scope_hint="invoice processing", conditions=[{"attribute": "governance.risk.rating", "op": "in",
                                                         "value": ["high", "critical"]}],
          effect={"archetype.oversight.model": "human_in_the_loop"}),
    _item("Batch invoice runs", "Run invoice batches nightly.", strength="should", confidence="medium"),
    {"kind": "reference", "category": "standard", "title": "Match tolerance", "body": "The tolerance is 2%."},
]


@pytest.fixture
def decisions(monkeypatch):
    """Scripted distillation answers, one per chunk."""
    answers = []
    seen = []

    async def decide(client, model, system, user, **kw):
        seen.append(user)
        return json.dumps({"items": answers.pop(0) if answers else []})

    monkeypatch.setattr(decision, "decide", decide)
    return answers, seen


@pytest.fixture
def db(monkeypatch):
    """Temporary catalog, knowledge and process tables, with one process concept."""
    for module in ("app.catalog.models", "app.knowledge.models", "app.process.models"):
        __import__(module)
    from app.catalog.models import Concept, ConceptScheme

    path = os.path.join(tempfile.mkdtemp(prefix="ingest_"), "k.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(bind=engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with Session() as s:
        s.add(ConceptScheme(id="process", label="Process"))
        s.add(ConceptScheme(id="domain", label="Domain"))
        s.add(Concept(id="process.invoice_processing", scheme_id="process", label="Invoice Processing", synonyms=[]))
        s.add(Concept(id="domain.procure_to_pay", scheme_id="domain", label="Procure to Pay", synonyms=[]))
        s.commit()
    monkeypatch.setattr(database, "SessionLocal", Session)
    monkeypatch.setattr(ingest.settings, "GUIDANCE_AUTO_APPROVE", False, raising=False)
    yield engine
    engine.dispose()


# --------------------------------------------------------------------------- distillation
def test_clean_item_keeps_only_known_conditions_and_effects():
    item = distill.clean_item({
        "title": "Review", "body": "Review it", "category": "nonsense", "strength": "very",
        "conditions": [{"attribute": "governance.risk.rating", "op": "eq", "value": "high"},
                       {"attribute": "governance.risk.rating", "op": "eq", "value": "extreme"},
                       {"attribute": "made.up", "op": "eq", "value": "x"},
                       {"attribute": "governance.reversibility", "op": "exists", "value": "ignored"},
                       {"attribute": "governance.risk.rating", "op": "like", "value": "high"}],
        "effect": {"archetype.max_tool_rounds": "30", "archetype.model_preference": "fast",
                   "archetype.patterns.add": ["reflective", "unknown"], "archetype.colour": "blue"},
        "confidence": "certain", "page": "x"})
    assert item["category"] == "best_practice" and item["strength"] == "should"
    assert item["conditions"] == [{"attribute": "governance.risk.rating", "op": "eq", "value": "high"},
                                  {"attribute": "governance.reversibility", "op": "exists"}]
    assert item["effect"] == {"archetype.model_preference": "fast", "archetype.patterns.add": ["reflective"]}
    assert item["confidence"] == "medium" and item["page"] is None
    assert distill.clean_item({"title": "No body"}) is None
    assert distill.clean_item("text") is None
    # A reference item keeps a known (or legacy) reference category, or is dropped.
    assert distill.clean_item({"kind": "reference", "title": "t", "body": "b", "category": "glossary"})["category"] \
        == "definition"
    assert distill.clean_item({"kind": "reference", "title": "t", "body": "b", "category": "opinion"}) is None


def test_chunks_split_on_headings_and_pages():
    text = "# A\n" + "a" * 50 + "\n<!-- page 2 -->\nmore\n## B\nb"
    parts = distill.chunks(text, size=60)
    assert parts[0].startswith("# A")
    assert any(p.startswith("<!-- page 2 -->") for p in parts)
    assert "".join(parts) == text
    assert all(len(p) <= 60 for p in distill.chunks("x" * 150, size=60))
    assert distill.chunks("") == []


# --------------------------------------------------------------------------- adding a source
def test_add_source_extracts_distils_scopes_and_embeds(db, decisions):
    answers, seen = decisions
    answers.append(DISTILLED)
    client = FakeClient()
    out = run(ingest.add_source(client, data=b"%PDF-1.4 fake", filename="payments.pdf",
                                concept_id="domain.procure_to_pay"))
    assert client.ocr_calls and client.ocr_calls[0][0] == "document_url"
    assert "<!-- page 1 -->" in seen[0] and "<!-- page 2 -->" in seen[0]
    # A guidance source keeps only guidance: the reference item is left out.
    assert out["created"] == 2 and out["embedded"] == 2
    assert any("Industry knowledge page" in n for n in out["notes"])
    items = {i["title"]: i for i in store.list_items(source_id=out["source_id"])}
    assert set(items) == {"Review large payments", "Batch invoice runs"}
    review = items["Review large payments"]
    assert review["concept_id"] == "process.invoice_processing"  # scoped by its hint
    assert items["Batch invoice runs"]["concept_id"] == "domain.procure_to_pay"  # the source's default
    assert review["status"] == "proposed" and review["origin"] == "distilled"
    assert review["confidence"] == 0.9 and review["source_ref"]["page"] == 1
    source = store.get_source(out["source_id"])
    assert source["status"] == "distilled" and source["item_count"] == 2


def test_auto_approve_lets_only_high_confidence_items_through(db, decisions):
    decisions[0].append(DISTILLED)
    out = run(ingest.add_source(FakeClient(), text="# Policy\nReview payments.", auto_approve=True))
    statuses = {i["title"]: i["status"] for i in store.list_items(ids=out["item_ids"])}
    assert statuses == {"Review large payments": "active", "Batch invoice runs": "proposed"}


def test_without_embeddings_items_are_kept_but_not_checked(db, decisions):
    decisions[0].append(DISTILLED[:2])
    out = run(ingest.add_source(FakeClient(embeddings=False), text="# Policy\nReview payments."))
    assert out["created"] == 2 and out["embedded"] == 0 and out["conflicts"] == []
    assert any("Embeddings unavailable" in n for n in out["notes"])


def test_a_missing_concept_or_empty_source_is_refused(db):
    with pytest.raises(store.KnowledgeError, match="does not exist"):
        run(ingest.add_source(FakeClient(), text="x", concept_id="process.nope"))
    with pytest.raises(store.KnowledgeError, match="Provide a file"):
        run(ingest.add_source(FakeClient(), text="  "))
    with pytest.raises(store.KnowledgeError, match="Could not read"):
        run(ingest.add_source(FakeClient(), data=b"x", filename="archive.zip"))


# --------------------------------------------------------------------------- re-distilling
def test_redistilling_is_idempotent_and_keeps_reviewed_items(db, decisions):
    answers, _ = decisions
    answers.append(DISTILLED[:2])
    client = FakeClient()
    first = run(ingest.add_source(client, text="# Policy\nReview payments."))
    review_id = next(i for i in first["item_ids"]
                     if store.get_item(i)["title"] == "Review large payments")
    store.set_status(review_id, "active")  # reviewed

    answers.append(DISTILLED[:2])
    again = run(ingest.distill_source(client, first["source_id"]))
    # The reviewed item stays; its duplicate is skipped; the unreviewed one is replaced.
    assert again["created"] == 1 and again["skipped_duplicates"] == 1
    titles = sorted(i["title"] for i in store.list_items(source_id=first["source_id"]))
    assert titles == ["Batch invoice runs", "Review large payments"]
    assert store.get_item(review_id)["status"] == "active"


# --------------------------------------------------------------------------- conflicts
def test_contradicting_guidance_is_flagged(db, decisions):
    answers, _ = decisions
    answers.append(DISTILLED[:1])
    client = FakeClient()
    first = run(ingest.add_source(client, text="# Policy\nReview payments.", auto_approve=True))
    kept = first["item_ids"][0]
    assert store.get_item(kept)["status"] == "active"

    answers.append([_item("Skip payment reviews", "Never hold payments for a person's review.", strength="avoid"),
                    _item("Payments get a review", "Every large payment gets a person's review first.")])
    second = run(ingest.add_source(client, text="# Other policy\nNo reviews."))
    by_title = {store.get_item(i)["title"]: i for i in second["item_ids"]}
    conflict = by_title["Skip payment reviews"]
    duplicate = by_title["Payments get a review"]
    assert second["conflicts"] == [{"id": conflict, "with": kept, "similarity": second["conflicts"][0]["similarity"]}]
    assert second["conflicts"][0]["similarity"] >= ingest.CONFLICT_SIMILARITY
    assert store.get_item(conflict)["status"] == "conflicting"
    assert second["duplicates"][0]["id"] == duplicate and second["duplicates"][0]["of"] == kept
    assert store.get_item(duplicate)["status"] == "retired"


def test_the_synthetic_directions_are_what_the_thresholds_expect():
    def cos(a, b):
        return sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b))

    assert ingest.CONFLICT_SIMILARITY <= cos(_direction("skip review"), _direction("review")) \
        < ingest.DUPLICATE_SIMILARITY


# --------------------------------------------------------------------------- routes
@pytest.fixture
def api(db):
    from fastapi.testclient import TestClient

    from app.dependencies import get_ai_client
    from app.main import app

    app.dependency_overrides[get_ai_client] = lambda: FakeClient()
    try:
        yield TestClient(app)  # no lifespan: the routes read only the temporary database
    finally:
        app.dependency_overrides.pop(get_ai_client, None)


def test_the_routes_list_items_and_add_a_source(api, decisions):
    decisions[0].append(DISTILLED)
    resp = api.post("/api/knowledge/sources", data={"text": "# Policy\nReview payments.", "title": "Payments policy"})
    assert resp.status_code == 201, resp.text
    assert resp.json()["created"] == 2
    listed = api.get("/api/knowledge/items", params={"kind": "guidance"}).json()
    assert listed["count"] == 2
    assert api.get("/api/knowledge/sources").json()["sources"][0]["title"] == "Payments policy"
    assert api.post("/api/knowledge/sources", data={"text": " "}).status_code == 400


def test_the_routes_preview_recommendations(api):
    resp = api.post("/api/processes/recommendations/import",
                    data={"content": FIXTURE.read_text(encoding="utf-8"), "domain_id": "domain.procure_to_pay",
                          "save": "false"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["imported"]) == 8 and body["errors"] == []
    assert all("document" in e for e in body["imported"])  # a preview keeps the documents to show
    assert api.post("/api/processes/recommendations/import", data={"content": " "}).status_code == 400
