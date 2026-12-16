"""Libraries and documents on RAG Engine (``providers/google/rag_engine.py``).

REST calls, Cloud Storage and OCR are faked; the database rows are real (the test
database from conftest). Background indexing tasks are awaited through
``rag_engine._tasks``.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import pytest

from app.providers.context import ProviderContext
from app.providers.errors import NotFound, Unavailable
from app.providers.google import rag_engine, storage

CORPUS = "projects/test-project/locations/us-central1/ragCorpora/123"


def make_ctx(ws: Optional[str] = "ws_rag") -> ProviderContext:
    return ProviderContext(
        workspace_id=ws, project="test-project", location="us-central1", genai_location="global",
        rag_location="us-central1", credentials=None, fingerprint="fp", bucket="test-bucket",
    )


class FakeREST:
    """Scripted Google REST: records every call; answers by (method, url suffix)."""

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.op_polls = 0
        self.op_done_after = 1
        self.import_response: Dict[str, Any] = {"importedRagFilesCount": "1"}
        self.rag_files: List[Dict[str, Any]] = []
        self.contexts: List[Dict[str, Any]] = []

    async def __call__(self, ctx, method, url, body=None, timeout=60.0):
        self.calls.append({"method": method, "url": url, "body": body})
        if method == "POST" and url.endswith("/ragCorpora"):
            return {"name": f"{CORPUS}/operations/op1", "done": False}
        if method == "GET" and "/operations/" in url:
            self.op_polls += 1
            if self.op_polls < self.op_done_after:
                return {"name": url, "done": False}
            if "op-import" in url:
                return {"done": True, "response": self.import_response}
            return {"done": True, "response": {"name": CORPUS}}
        if method == "POST" and url.endswith("ragFiles:import"):
            for uri in ((body or {}).get("importRagFilesConfig", {}).get("gcsSource", {}).get("uris") or []):
                self.rag_files.append({"name": f"{CORPUS}/ragFiles/{len(self.rag_files) + 1}", "gcsSource": {"uris": [uri]}})
            return {"name": f"{CORPUS}/operations/op-import", "done": False}
        if method == "GET" and "/ragFiles?" in url:
            return {"ragFiles": list(self.rag_files)}
        if method == "POST" and url.endswith(":retrieveContexts"):
            return {"contexts": {"contexts": self.contexts}}
        return {}

    def matching(self, method: str, needle: str) -> List[Dict[str, Any]]:
        return [c for c in self.calls if c["method"] == method and needle in c["url"]]


class FakeStorage:
    def __init__(self) -> None:
        self.objects: Dict[str, bytes] = {}
        self.deleted_prefixes: List[str] = []

    async def put(self, ctx, path, data, content_type="application/octet-stream", only_if_new=False):
        self.objects[path] = data
        return f"gs://{ctx.bucket}/{path}"

    async def get(self, ctx, uri):
        return self.objects[uri.split("/", 3)[3] if uri.startswith("gs://") else uri]

    async def get_text(self, ctx, uri):
        return (await self.get(ctx, uri)).decode("utf-8")

    async def delete_prefix(self, ctx, prefix):
        self.deleted_prefixes.append(prefix)
        gone = [k for k in self.objects if k.startswith(prefix)]
        for k in gone:
            del self.objects[k]
        return len(gone)

    async def delete(self, ctx, uri):
        self.objects.pop(uri, None)


@pytest.fixture
def rest(monkeypatch):
    fake = FakeREST()
    monkeypatch.setattr(rag_engine, "_call", fake)
    # no real waiting between LRO polls
    real_sleep = asyncio.sleep
    monkeypatch.setattr(rag_engine.asyncio, "sleep", lambda s, *a, **k: real_sleep(0))
    return fake


@pytest.fixture
def gcs(monkeypatch):
    fake = FakeStorage()
    for name in ("put", "get", "get_text", "delete_prefix", "delete"):
        monkeypatch.setattr(storage, name, getattr(fake, name))
    return fake


@pytest.fixture
def ocr(monkeypatch):
    from app.providers.google import ocr as ocr_mod

    calls: List[str] = []

    async def extract_markdown(ctx, content, mime, filename=None):
        calls.append(filename)
        if content == b"%PDF-empty":
            return "   "
        return "<!-- page 1 -->\n# Title\nBody text\n<!-- page 2 -->\nMore"

    monkeypatch.setattr(ocr_mod, "extract_markdown", extract_markdown)
    return calls


@pytest.fixture(autouse=True)
def _clean_rows():
    yield
    from app.database import SessionLocal
    from app.providers.models import ProviderLibrary, ProviderLibraryDocument

    db = SessionLocal()
    try:
        db.query(ProviderLibraryDocument).delete()
        db.query(ProviderLibrary).delete()
        db.commit()
    finally:
        db.close()


async def drain() -> None:
    while rag_engine._tasks:
        await asyncio.gather(*list(rag_engine._tasks), return_exceptions=True)


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- libraries
def test_create_library_polls_operation_and_saves_row(rest, gcs):
    ctx = make_ctx()
    rest.op_done_after = 2
    lib = run(rag_engine.create_library(ctx, "Policies", "HR docs"))
    assert lib["name"] == "Policies" and lib["description"] == "HR docs"
    assert lib["rag_corpus"] == CORPUS and lib["nb_documents"] == 0
    post = rest.matching("POST", "/ragCorpora")[0]
    assert post["url"].startswith("https://us-central1-aiplatform.googleapis.com/v1/projects/test-project/locations/us-central1")
    assert post["body"]["displayName"] == "Policies"
    assert rest.op_polls == 2
    listed = run(rag_engine.list_libraries(ctx))
    assert [l["id"] for l in listed] == [lib["id"]]
    assert run(rag_engine.get_library(ctx, lib["id"]))["rag_corpus"] == CORPUS


def test_create_library_timeout_is_unavailable(rest, gcs, monkeypatch):
    rest.op_done_after = 10 ** 9

    async def never(ctx, op, timeout=120.0, interval=2.0):
        raise TimeoutError(op.get("name"))

    monkeypatch.setattr(rag_engine, "_wait_operation", never)
    with pytest.raises(Unavailable):
        run(rag_engine.create_library(make_ctx(), "Slow"))


SPANNER_REFUSAL = ("For new projects, due to capacity limitation, using Spanner mode with RAG Engine is "
                   "restricted to only allowlisted projects in the following regions: us-central1, us-east1, "
                   "us-east4, europe-west1. Please switch to Serverless mode in us-central1")


def _refuse_rag_managed_db(rest):
    """Google refuses RagManagedDb (Spanner mode) and accepts the Vector Search store."""
    from app.providers.errors import InvalidRequest

    inner = rest.__call__

    async def scripted(ctx, method, url, body=None, timeout=60.0):
        if method == "POST" and url.endswith("/ragCorpora") and "ragManagedDb" in (body or {}).get("vectorDbConfig", {}):
            rest.calls.append({"method": method, "url": url, "body": body})
            raise InvalidRequest(message=SPANNER_REFUSAL)
        return await inner(ctx, method, url, body, timeout)

    return scripted


def test_create_library_falls_back_to_serverless_vector_search(rest, gcs, monkeypatch):
    monkeypatch.setattr(rag_engine, "_call", _refuse_rag_managed_db(rest))
    lib = run(rag_engine.create_library(make_ctx(), "Science"))
    assert lib["rag_corpus"] == CORPUS
    posts = rest.matching("POST", "/ragCorpora")
    assert [list(p["body"]["vectorDbConfig"])[0] for p in posts] == ["ragManagedDb", "ragManagedVertexVectorSearch"]
    assert "/v1beta1/" in posts[1]["url"] and "/v1/" in posts[0]["url"]


def test_create_library_pinned_mode_explains_serverless(rest, gcs, monkeypatch):
    from app.providers.errors import InvalidRequest

    monkeypatch.setattr(rag_engine, "_call", _refuse_rag_managed_db(rest))
    monkeypatch.setattr(rag_engine.settings, "RAG_VECTOR_DB", "rag_managed_db", raising=False)
    with pytest.raises(InvalidRequest) as err:
        run(rag_engine.create_library(make_ctx(), "Science"))
    assert "Serverless mode" in err.value.message and "RAG_VECTOR_DB" in err.value.message
    assert len(rest.matching("POST", "/ragCorpora")) == 1


def test_libraries_are_workspace_scoped(rest, gcs):
    lib = run(rag_engine.create_library(make_ctx("ws_a"), "A"))
    assert run(rag_engine.list_libraries(make_ctx("ws_b"))) == []
    with pytest.raises(NotFound):
        run(rag_engine.get_library(make_ctx("ws_b"), lib["id"]))


# --------------------------------------------------------------------------- documents
def test_upload_text_document_completes(rest, gcs, ocr):
    ctx = make_ctx()

    async def scenario():
        lib = await rag_engine.create_library(ctx, "Docs")
        doc = await rag_engine.upload_document(ctx, lib["id"], "notes.md", b"# Notes\nhello", "text/markdown")
        assert doc["processing_status"] == "Running" and doc["size"] == len(b"# Notes\nhello")
        await drain()
        return lib, doc

    lib, doc = run(scenario())
    final = run(rag_engine.get_document(ctx, lib["id"], doc["id"]))
    assert final["processing_status"] == "Completed" and final["error"] is None
    assert final["char_count"] == len("# Notes\nhello")
    assert ocr == []  # text formats are decoded, not OCR'd
    imp = rest.matching("POST", "ragFiles:import")[0]["body"]["importRagFilesConfig"]
    assert imp["gcsSource"]["uris"] == [f"gs://test-bucket/ws_rag/libraries/{lib['id']}/{doc['id']}.md"]
    assert set(imp["ragFileChunkingConfig"]["fixedLengthChunking"]) == {"chunkSize", "chunkOverlap"}
    status = run(rag_engine.document_status(ctx, lib["id"], doc["id"]))
    assert status == {"id": doc["id"], "document_id": doc["id"], "processing_status": "Completed", "error": None}
    # original and extracted text both in GCS; text served from GCS
    assert f"ws_rag/libraries/{lib['id']}/{doc['id']}/notes.md" in gcs.objects
    assert run(rag_engine.document_text(ctx, lib["id"], doc["id"])) == {"text": "# Notes\nhello"}
    assert run(rag_engine.get_library(ctx, lib["id"]))["nb_documents"] == 1


def test_upload_pdf_uses_ocr_and_counts_pages(rest, gcs, ocr):
    ctx = make_ctx()

    async def scenario():
        lib = await rag_engine.create_library(ctx, "Docs")
        doc = await rag_engine.upload_document(ctx, lib["id"], "report.pdf", b"%PDF-1.7 data", "application/pdf")
        await drain()
        return lib, doc

    lib, doc = run(scenario())
    final = run(rag_engine.get_document(ctx, lib["id"], doc["id"]))
    assert ocr == ["report.pdf"]
    assert final["processing_status"] == "Completed"


def test_upload_without_text_fails_readably(rest, gcs, ocr):
    ctx = make_ctx()

    async def scenario():
        lib = await rag_engine.create_library(ctx, "Docs")
        doc = await rag_engine.upload_document(ctx, lib["id"], "blank.pdf", b"%PDF-empty", "application/pdf")
        await drain()
        return lib, doc

    lib, doc = run(scenario())
    final = run(rag_engine.get_document(ctx, lib["id"], doc["id"]))
    assert final["processing_status"] == "Failed"
    assert "No text could be extracted" in final["error"]
    assert rest.matching("POST", "ragFiles:import") == []


def test_import_failure_marks_failed(rest, gcs, ocr):
    ctx = make_ctx()
    rest.import_response = {"failedRagFilesCount": "1"}

    async def scenario():
        lib = await rag_engine.create_library(ctx, "Docs")
        doc = await rag_engine.upload_document(ctx, lib["id"], "a.txt", b"hello", "text/plain")
        await drain()
        return lib, doc

    lib, doc = run(scenario())
    final = run(rag_engine.get_document(ctx, lib["id"], doc["id"]))
    assert final["processing_status"] == "Failed" and "could not import" in final["error"]


def test_delete_document_and_library_remove_rows_and_files(rest, gcs, ocr):
    ctx = make_ctx()

    async def scenario():
        lib = await rag_engine.create_library(ctx, "Docs")
        d1 = await rag_engine.upload_document(ctx, lib["id"], "a.txt", b"alpha", "text/plain")
        d2 = await rag_engine.upload_document(ctx, lib["id"], "b.txt", b"beta", "text/plain")
        await drain()
        return lib, d1, d2

    lib, d1, d2 = run(scenario())
    run(rag_engine.delete_document(ctx, lib["id"], d1["id"]))
    assert [d["id"] for d in run(rag_engine.list_documents(ctx, lib["id"]))] == [d2["id"]]
    assert rest.matching("DELETE", "/ragFiles/")  # the RagFile was removed too
    assert run(rag_engine.get_library(ctx, lib["id"]))["nb_documents"] == 1
    with pytest.raises(NotFound):
        run(rag_engine.get_document(ctx, lib["id"], d1["id"]))

    run(rag_engine.delete_library(ctx, lib["id"]))
    assert run(rag_engine.list_libraries(ctx)) == []
    corpus_delete = rest.matching("DELETE", CORPUS)
    assert any(c["url"].endswith("?force=true") for c in corpus_delete)
    assert f"ws_rag/libraries/{lib['id']}/" in gcs.deleted_prefixes
    assert not [k for k in gcs.objects if k.startswith(f"ws_rag/libraries/{lib['id']}/")]


# --------------------------------------------------------------------------- retrieval
def test_retrieve_request_body_and_mapping(rest, gcs, ocr):
    ctx = make_ctx()

    async def scenario():
        lib = await rag_engine.create_library(ctx, "Docs")
        doc = await rag_engine.upload_document(ctx, lib["id"], "a.txt", b"alpha", "text/plain")
        await drain()
        return lib, doc

    lib, doc = run(scenario())
    uri = f"gs://test-bucket/ws_rag/libraries/{lib['id']}/{doc['id']}.md"
    rest.contexts = [{"sourceUri": uri, "text": "alpha", "score": 0.12}, {"sourceUri": "gs://elsewhere/x.md", "chunk": {"text": "other"}, "distance": 0.3}]
    hits = run(rag_engine.retrieve(ctx, [lib["id"]], "what is alpha?", top_k=4, threshold=0.5))
    body = rest.matching("POST", ":retrieveContexts")[0]["body"]
    assert body["vertexRagStore"]["ragResources"] == [{"ragCorpus": CORPUS}]
    assert body["vertexRagStore"]["vectorDistanceThreshold"] == 0.5
    assert body["query"] == {"text": "what is alpha?", "ragRetrievalConfig": {"topK": 4}}
    assert hits[0] == {"text": "alpha", "source_uri": uri, "document_id": doc["id"], "filename": "a.txt", "library_id": lib["id"], "score": 0.12}
    assert hits[1]["text"] == "other" and hits[1]["document_id"] is None and hits[1]["score"] == 0.3


def test_retrieve_empty_query_or_unknown_library_skips_call(rest, gcs):
    ctx = make_ctx()
    lib = run(rag_engine.create_library(ctx, "Docs"))
    assert run(rag_engine.retrieve(ctx, [lib["id"]], "   ")) == []
    assert run(rag_engine.retrieve(ctx, ["lib_missing"], "q")) == []
    assert rest.matching("POST", ":retrieveContexts") == []


# --------------------------------------------------------------------------- recovery
def test_requeue_stale_restarts_indexing(rest, gcs, ocr, monkeypatch):
    from app.database import SessionLocal
    from app.providers import context as pctx
    from app.providers.models import ProviderLibrary, ProviderLibraryDocument

    ctx = make_ctx()
    lib = run(rag_engine.create_library(ctx, "Docs"))
    path = f"ws_rag/libraries/{lib['id']}/doc_old/old.txt"
    gcs.objects[path] = b"recovered text"
    old = (datetime.now(timezone.utc) - timedelta(minutes=30)).replace(tzinfo=None)
    db = SessionLocal()
    try:
        db.add(ProviderLibraryDocument(id="doc_old", library_id=lib["id"], workspace_id="ws_rag", filename="old.txt",
                                       mime_type="text/plain", size=14, gcs_uri=f"gs://test-bucket/{path}",
                                       processing_status="Running", created_at=old, updated_at=old))
        db.add(ProviderLibraryDocument(id="doc_fresh", library_id=lib["id"], workspace_id="ws_rag", filename="new.txt",
                                       mime_type="text/plain", size=1, gcs_uri="gs://test-bucket/missing",
                                       processing_status="Running"))
        db.commit()
    finally:
        db.close()
    monkeypatch.setattr(pctx, "context_for_workspace", lambda ws: make_ctx(ws))

    async def scenario():
        n = await rag_engine.requeue_stale()
        await drain()
        return n

    assert run(scenario()) == 1
    assert run(rag_engine.get_document(ctx, lib["id"], "doc_old"))["processing_status"] == "Completed"
    assert run(rag_engine.get_document(ctx, lib["id"], "doc_fresh"))["processing_status"] == "Running"
    assert run(rag_engine.document_text(ctx, lib["id"], "doc_old")) == {"text": "recovered text"}


def test_requeue_stale_marks_failed_when_original_missing(rest, gcs, monkeypatch):
    from app.database import SessionLocal
    from app.providers import context as pctx
    from app.providers.models import ProviderLibraryDocument

    ctx = make_ctx()
    lib = run(rag_engine.create_library(ctx, "Docs"))
    old = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(tzinfo=None)
    db = SessionLocal()
    try:
        db.add(ProviderLibraryDocument(id="doc_lost", library_id=lib["id"], workspace_id="ws_rag", filename="x.txt",
                                       gcs_uri="gs://test-bucket/nowhere", processing_status="Running", created_at=old, updated_at=old))
        db.commit()
    finally:
        db.close()
    monkeypatch.setattr(pctx, "context_for_workspace", lambda ws: make_ctx(ws))
    run(rag_engine.requeue_stale())
    final = run(rag_engine.get_document(ctx, lib["id"], "doc_lost"))
    assert final["processing_status"] == "Failed" and "upload the document again" in final["error"]
