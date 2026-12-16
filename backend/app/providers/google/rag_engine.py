"""Libraries and documents on Vertex AI RAG Engine and Cloud Storage.

The document libraries agents search with the ``document_library`` tool. Returns
the shapes ``library_service`` expects.

REST (through ``AuthorizedSession``) rather than ``vertexai.rag``: ``vertexai.init()``
is process-global, so concurrent workspaces with different projects would race.

Upload pipeline: original to GCS -> row ``Running`` -> background task: extract
markdown (``ocr.extract_markdown``; text formats decoded directly) -> ``<doc>.md``
to GCS -> ``ragFiles:import`` -> poll the LRO -> find the new RagFile by GCS uri
(the list can lag, so 3 tries) -> ``Completed``; any failure -> ``Failed`` with a
readable error. Background tasks are held in a module set so they are never
garbage-collected.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app.config import settings
from app.providers.errors import (
    InvalidRequest,
    NotFound,
    ProviderError,
    Unavailable,
    for_status,
    from_google_exception,
)

logger = logging.getLogger(__name__)

_tasks: set = set()
TEXT_MIMES = ("text/plain", "text/markdown", "text/csv", "application/json", "text/html", "application/xml", "text/xml")
TEXT_EXTS = (".txt", ".md", ".markdown", ".csv", ".json", ".html", ".htm", ".xml", ".tsv")
STALE_AFTER = timedelta(minutes=15)


# --------------------------------------------------------------------------- REST helpers
def _base(ctx: Any) -> str:
    loc = ctx.rag_location
    return f"https://{loc}-aiplatform.googleapis.com/v1/projects/{ctx.project}/locations/{loc}"


def _root(ctx: Any) -> str:
    return f"https://{ctx.rag_location}-aiplatform.googleapis.com/v1"


def _request(ctx: Any, method: str, url: str, json_body: Optional[dict] = None, timeout: float = 60.0) -> Dict[str, Any]:
    from app.providers.google import clients

    sess = clients.session(ctx)
    try:
        resp = sess.request(method, url, json=json_body, timeout=timeout)
    except Exception as exc:
        raise from_google_exception(exc) from exc
    if resp.status_code >= 400:
        try:
            err = resp.json().get("error", {})
            message = err.get("message") or resp.text
            details = {"status": err.get("status"), "details": err.get("details")}
        except ValueError:
            message, details = resp.text, {}
        raise for_status(resp.status_code, message[:400], details)
    if not resp.content:
        return {}
    try:
        return resp.json()
    except ValueError:
        return {}


async def _call(ctx: Any, method: str, url: str, body: Optional[dict] = None, timeout: float = 60.0) -> Dict[str, Any]:
    return await asyncio.to_thread(_request, ctx, method, url, body, timeout)


async def _wait_operation(ctx: Any, op: Dict[str, Any], timeout: float = 120.0, interval: float = 2.0) -> Dict[str, Any]:
    if op.get("done"):
        if op.get("error"):
            e = op["error"]
            raise ProviderError(502, "operation_failed", e.get("message") or "The Google Cloud operation failed.")
        return op
    name = op.get("name")
    if not name:
        return op
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await asyncio.sleep(interval)
        cur = await _call(ctx, "GET", f"{_root(ctx)}/{name}")
        if cur.get("done"):
            if cur.get("error"):
                e = cur["error"]
                raise ProviderError(502, "operation_failed", e.get("message") or "The Google Cloud operation failed.")
            return cur
    raise TimeoutError(name)


# --------------------------------------------------------------------------- db helpers
def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _ws(ctx: Any) -> Optional[str]:
    from app.auth.context import current_workspace_id

    return getattr(ctx, "workspace_id", None) or current_workspace_id()


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _lib_dict(row: Any) -> Dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description or "",
        "nb_documents": int(row.document_count or 0),
        "total_size": int(row.total_size or 0),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "rag_corpus": row.rag_corpus,
    }


def _doc_dict(row: Any) -> Dict[str, Any]:
    return {
        "id": row.id,
        "library_id": row.library_id,
        "name": row.filename,
        "filename": row.filename,
        "size": int(row.size or 0),
        "mime_type": row.mime_type,
        "created_at": _iso(row.created_at),
        "processing_status": row.processing_status,
        "error": row.error,
        "pages": row.pages,
        "char_count": row.char_count,
        "source_url": row.source_url,
    }


def _load_lib(db: Any, ctx: Any, library_id: str) -> Any:
    from app.providers.models import ProviderLibrary

    q = db.query(ProviderLibrary).filter(ProviderLibrary.id == library_id)
    ws = _ws(ctx)
    if ws:
        q = q.filter(ProviderLibrary.workspace_id == ws)
    row = q.first()
    if row is None:
        raise NotFound(message="Library not found")
    return row


def _load_doc(db: Any, ctx: Any, library_id: str, document_id: str) -> Any:
    from app.providers.models import ProviderLibraryDocument

    q = db.query(ProviderLibraryDocument).filter(
        ProviderLibraryDocument.id == document_id, ProviderLibraryDocument.library_id == library_id
    )
    ws = _ws(ctx)
    if ws:
        q = q.filter(ProviderLibraryDocument.workspace_id == ws)
    row = q.first()
    if row is None:
        raise NotFound(message="Document not found")
    return row


# --------------------------------------------------------------------------- libraries
def _embedding_endpoint(ctx: Any) -> str:
    model = settings.RAG_EMBEDDING_MODEL or "publishers/google/models/gemini-embedding-001"
    if not model.startswith("projects/"):
        if not model.startswith("publishers/"):
            model = f"publishers/google/models/{model}"
        model = f"projects/{ctx.project}/locations/{ctx.rag_location}/{model}"
    return model


# Google refuses Spanner-mode RagManagedDb for new projects outside an allowlist and asks
# for Serverless mode instead; these phrases mark that refusal.
_SERVERLESS_HINTS = ("serverless mode", "spanner mode")
SERVERLESS_GUIDANCE = (
    "Google Cloud refused to create the library: this project's Vertex AI RAG Engine is in "
    "Spanner mode, which new projects can only use in allowlisted regions. Switch the project "
    "to Serverless mode in us-central1 (Google Cloud console > Vertex AI > RAG Engine > "
    "Switch to Serverless, or deploy/gcp/rag_serverless.sh), set RAG_LOCATION=us-central1 "
    "and RAG_VECTOR_DB=vertex_vector_search, restart the backend and try again."
)


def _needs_serverless(exc: ProviderError) -> bool:
    text = f"{exc.message} {exc.details}".lower()
    return any(h in text for h in _SERVERLESS_HINTS)


def _corpus_body(ctx: Any, name: str, description: str, vector_db: str) -> Dict[str, Any]:
    embed = {"vertexPredictionEndpoint": {"endpoint": _embedding_endpoint(ctx)}}
    if vector_db == "vertex_vector_search":
        # Serverless mode: RagManagedDb is not offered; the managed Vector Search store is.
        vector: Dict[str, Any] = {"ragManagedVertexVectorSearch": {}}
    else:
        vector = {"ragManagedDb": {}}
    return {
        "displayName": name[:128] or "library",
        "description": description or "",
        "vectorDbConfig": {**vector, "ragEmbeddingModelConfig": embed},
    }


async def _create_corpus(ctx: Any, name: str, description: str, vector_db: str) -> str:
    # The managed Vector Search store is a v1beta1 field; the v1 API rejects it.
    version = "v1beta1" if vector_db == "vertex_vector_search" else "v1"
    base = _base(ctx).replace("/v1/", f"/{version}/", 1)
    op = await _call(ctx, "POST", f"{base}/ragCorpora", _corpus_body(ctx, name, description, vector_db))
    try:
        done = await _wait_operation(ctx, op, timeout=120.0, interval=2.0)
    except TimeoutError:
        raise Unavailable(message="The library is still being created in Google Cloud. Try again in a minute.")
    corpus = (done.get("response") or {}).get("name")
    if not corpus:
        raise ProviderError(502, "operation_failed", "Google Cloud did not return the new library's corpus name.")
    return corpus


async def create_library(ctx: Any, name: str, description: str = "") -> Dict[str, Any]:
    from app.providers.models import ProviderLibrary, new_id

    mode = (getattr(settings, "RAG_VECTOR_DB", "auto") or "auto").strip().lower()
    first = "vertex_vector_search" if mode == "vertex_vector_search" else "rag_managed_db"
    try:
        corpus = await _create_corpus(ctx, name, description, first)
    except ProviderError as exc:
        if not _needs_serverless(exc):
            raise
        if mode != "auto":
            raise InvalidRequest(message=SERVERLESS_GUIDANCE, details={"google": exc.message}) from exc
        logger.info("RAG Engine refused RagManagedDb (%s); retrying with Vector Search", exc.message)
        try:
            corpus = await _create_corpus(ctx, name, description, "vertex_vector_search")
        except ProviderError as retry_exc:
            raise InvalidRequest(
                message=SERVERLESS_GUIDANCE, details={"google": exc.message, "retry": retry_exc.message}
            ) from retry_exc

    def _save() -> Dict[str, Any]:
        db = _session()
        try:
            row = ProviderLibrary(
                id=new_id("lib"),
                workspace_id=_ws(ctx),
                name=name,
                description=description or "",
                rag_corpus=corpus,
                project=ctx.project,
                location=ctx.rag_location,
                embedding_model=settings.RAG_EMBEDDING_MODEL,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return _lib_dict(row)
        finally:
            db.close()

    return await asyncio.to_thread(_save)


async def get_library(ctx: Any, library_id: str) -> Dict[str, Any]:
    def _get() -> Dict[str, Any]:
        db = _session()
        try:
            return _lib_dict(_load_lib(db, ctx, library_id))
        finally:
            db.close()

    return await asyncio.to_thread(_get)


async def list_libraries(ctx: Any) -> List[Dict[str, Any]]:
    from app.providers.models import ProviderLibrary

    def _list() -> List[Dict[str, Any]]:
        db = _session()
        try:
            q = db.query(ProviderLibrary)
            ws = _ws(ctx)
            if ws:
                q = q.filter(ProviderLibrary.workspace_id == ws)
            return [_lib_dict(r) for r in q.order_by(ProviderLibrary.created_at.desc()).all()]
        finally:
            db.close()

    return await asyncio.to_thread(_list)


async def update_library(ctx: Any, library_id: str, name: Optional[str] = None, description: Optional[str] = None) -> Dict[str, Any]:
    def _update() -> Dict[str, Any]:
        db = _session()
        try:
            row = _load_lib(db, ctx, library_id)
            if name:
                row.name = name
            if description is not None:
                row.description = description
            db.commit()
            db.refresh(row)
            return _lib_dict(row)
        finally:
            db.close()

    result = await asyncio.to_thread(_update)
    if name and result.get("rag_corpus"):
        try:
            await _call(ctx, "PATCH", f"{_root(ctx)}/{result['rag_corpus']}", {"displayName": name[:128], "description": description or ""})
        except Exception as exc:
            logger.info("corpus rename skipped: %s", exc)
    return result


async def delete_library(ctx: Any, library_id: str) -> None:
    from app.providers.google import storage
    from app.providers.models import ProviderLibrary, ProviderLibraryDocument

    def _remove() -> Optional[str]:
        db = _session()
        try:
            row = _load_lib(db, ctx, library_id)
            corpus = row.rag_corpus
            db.query(ProviderLibraryDocument).filter(ProviderLibraryDocument.library_id == library_id).delete(synchronize_session=False)
            db.query(ProviderLibrary).filter(ProviderLibrary.id == library_id).delete(synchronize_session=False)
            db.commit()
            return corpus
        finally:
            db.close()

    corpus = await asyncio.to_thread(_remove)
    if corpus:
        try:  # an LRO; not awaited in the request
            await _call(ctx, "DELETE", f"{_root(ctx)}/{corpus}?force=true")
        except Exception as exc:
            logger.warning("corpus %s delete failed: %s", corpus, exc)
    try:
        await storage.delete_prefix(ctx, storage.library_prefix(storage.ws_prefix(ctx), library_id))
    except Exception as exc:
        logger.warning("library %s files delete failed: %s", library_id, exc)


# --------------------------------------------------------------------------- documents
def _spawn(coro: Any) -> None:
    task = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def _is_text(filename: str, mime: str) -> bool:
    return (mime or "").split(";")[0] in TEXT_MIMES or (filename or "").lower().endswith(TEXT_EXTS)


async def upload_document(ctx: Any, library_id: str, filename: str, content: bytes, mime: str, source_url: Optional[str] = None) -> Dict[str, Any]:
    from app.providers.google import storage
    from app.providers.models import ProviderLibraryDocument, new_id

    def _lib() -> Dict[str, Any]:
        db = _session()
        try:
            return _lib_dict(_load_lib(db, ctx, library_id))
        finally:
            db.close()

    lib = await asyncio.to_thread(_lib)
    doc_id = new_id("doc")
    ws = storage.ws_prefix(ctx)
    uri = await storage.put(ctx, storage.library_original(ws, library_id, doc_id, filename), content, mime or "application/octet-stream", only_if_new=True)

    def _save() -> Dict[str, Any]:
        from app.providers.models import ProviderLibrary

        db = _session()
        try:
            row = ProviderLibraryDocument(
                id=doc_id,
                library_id=library_id,
                workspace_id=_ws(ctx),
                filename=filename,
                mime_type=mime,
                size=len(content),
                source_url=source_url,
                gcs_uri=uri,
                processing_status="Running",
            )
            db.add(row)
            lib_row = db.query(ProviderLibrary).filter(ProviderLibrary.id == library_id).first()
            if lib_row is not None:
                lib_row.document_count = int(lib_row.document_count or 0) + 1
                lib_row.total_size = int(lib_row.total_size or 0) + len(content)
            db.commit()
            db.refresh(row)
            return _doc_dict(row)
        finally:
            db.close()

    doc = await asyncio.to_thread(_save)
    _spawn(_index_document(ctx, lib["rag_corpus"], library_id, doc_id, filename, content, mime))
    return doc


def _set_doc(doc_id: str, **fields: Any) -> None:
    from app.auth.context import unscoped
    from app.providers.models import ProviderLibraryDocument

    with unscoped():
        db = _session()
        try:
            row = db.query(ProviderLibraryDocument).filter(ProviderLibraryDocument.id == doc_id).first()
            if row is None:
                return
            for k, v in fields.items():
                setattr(row, k, v)
            db.commit()
        finally:
            db.close()


async def _extract(ctx: Any, filename: str, content: bytes, mime: str) -> Dict[str, Any]:
    if _is_text(filename, mime):
        text = content.decode("utf-8", "replace")
        return {"markdown": text, "pages": None}
    from app.providers.google import ocr

    markdown = await ocr.extract_markdown(ctx, content, mime, filename=filename)
    return {"markdown": markdown, "pages": len(ocr.PAGE_MARK.findall(markdown)) or None}


async def _index_document(ctx: Any, corpus: str, library_id: str, doc_id: str, filename: str, content: bytes, mime: str) -> None:
    from app.providers.google import storage

    try:
        extracted = await _extract(ctx, filename, content, mime)
        markdown = extracted.get("markdown") or ""
        if not markdown.strip():
            raise ProviderError(422, "no_text", "No text could be extracted from this document.")
        text_uri = await storage.put(ctx, storage.library_text(storage.ws_prefix(ctx), library_id, doc_id), markdown.encode("utf-8"), "text/markdown")
        await asyncio.to_thread(_set_doc, doc_id, text_gcs_uri=text_uri, char_count=len(markdown), pages=extracted.get("pages"))
        body = {
            "importRagFilesConfig": {
                "gcsSource": {"uris": [text_uri]},
                "ragFileChunkingConfig": {
                    "fixedLengthChunking": {
                        "chunkSize": int(settings.RAG_CHUNK_SIZE),
                        "chunkOverlap": int(settings.RAG_IMPORT_CHUNK_OVERLAP),
                    }
                },
            }
        }
        op = await _call(ctx, "POST", f"{_root(ctx)}/{corpus}/ragFiles:import", body)
        done = await _wait_operation(ctx, op, timeout=900.0, interval=3.0)
        resp = done.get("response") or {}
        if int(resp.get("failedRagFilesCount", 0) or 0) and not int(resp.get("importedRagFilesCount", 0) or 0):
            raise ProviderError(502, "import_failed", "Google Cloud could not import the document into the library.")
        rag_file = None
        for _ in range(3):
            rag_file = await _find_rag_file(ctx, corpus, text_uri)
            if rag_file:
                break
            await asyncio.sleep(1.0)
        await asyncio.to_thread(_set_doc, doc_id, rag_file=rag_file, processing_status="Completed", error=None)
    except Exception as exc:
        err = from_google_exception(exc) if not isinstance(exc, TimeoutError) else Unavailable(message="Indexing took too long; try again.")
        logger.warning("document %s indexing failed: %s", doc_id, err.message)
        try:
            await asyncio.to_thread(_set_doc, doc_id, processing_status="Failed", error=err.message[:1000])
        except Exception:
            logger.exception("could not record the failure of document %s", doc_id)


async def _find_rag_file(ctx: Any, corpus: str, uri: str) -> Optional[str]:
    token = ""
    for _ in range(20):
        url = f"{_root(ctx)}/{corpus}/ragFiles?pageSize=100" + (f"&pageToken={token}" if token else "")
        data = await _call(ctx, "GET", url)
        for f in data.get("ragFiles") or []:
            uris = ((f.get("gcsSource") or {}).get("uris")) or []
            if uri in uris:
                return f.get("name")
        token = data.get("nextPageToken") or ""
        if not token:
            break
    return None


async def list_documents(ctx: Any, library_id: str, page: int = 0, page_size: int = 100, search: Optional[str] = None) -> List[Dict[str, Any]]:
    from app.providers.models import ProviderLibraryDocument

    def _list() -> List[Dict[str, Any]]:
        db = _session()
        try:
            _load_lib(db, ctx, library_id)
            q = db.query(ProviderLibraryDocument).filter(ProviderLibraryDocument.library_id == library_id)
            if search:
                q = q.filter(ProviderLibraryDocument.filename.ilike(f"%{search}%"))
            size = max(1, min(int(page_size or 100), 1000))
            rows = q.order_by(ProviderLibraryDocument.created_at.desc()).offset(max(0, int(page or 0)) * size).limit(size).all()
            return [_doc_dict(r) for r in rows]
        finally:
            db.close()

    return await asyncio.to_thread(_list)


async def get_document(ctx: Any, library_id: str, document_id: str) -> Dict[str, Any]:
    def _get() -> Dict[str, Any]:
        db = _session()
        try:
            return _doc_dict(_load_doc(db, ctx, library_id, document_id))
        finally:
            db.close()

    return await asyncio.to_thread(_get)


async def document_status(ctx: Any, library_id: str, document_id: str) -> Dict[str, Any]:
    doc = await get_document(ctx, library_id, document_id)
    return {"id": doc["id"], "document_id": doc["id"], "processing_status": doc["processing_status"], "error": doc.get("error")}


async def document_text(ctx: Any, library_id: str, document_id: str) -> Dict[str, Any]:
    from app.providers.google import storage

    def _uri() -> Optional[str]:
        db = _session()
        try:
            return _load_doc(db, ctx, library_id, document_id).text_gcs_uri
        finally:
            db.close()

    uri = await asyncio.to_thread(_uri)
    if not uri:
        return {"text": ""}
    return {"text": await storage.get_text(ctx, uri)}


async def delete_document(ctx: Any, library_id: str, document_id: str) -> None:
    from app.providers.google import storage
    from app.providers.models import ProviderLibrary, ProviderLibraryDocument

    def _remove() -> Dict[str, Any]:
        db = _session()
        try:
            row = _load_doc(db, ctx, library_id, document_id)
            info = {"rag_file": row.rag_file, "size": int(row.size or 0)}
            db.query(ProviderLibraryDocument).filter(ProviderLibraryDocument.id == document_id).delete(synchronize_session=False)
            lib = db.query(ProviderLibrary).filter(ProviderLibrary.id == library_id).first()
            if lib is not None:
                lib.document_count = max(0, int(lib.document_count or 0) - 1)
                lib.total_size = max(0, int(lib.total_size or 0) - info["size"])
            db.commit()
            return info
        finally:
            db.close()

    info = await asyncio.to_thread(_remove)
    if info.get("rag_file"):
        try:
            await _call(ctx, "DELETE", f"{_root(ctx)}/{info['rag_file']}")
        except Exception as exc:
            logger.warning("rag file delete failed: %s", exc)
    ws = storage.ws_prefix(ctx)
    try:
        await storage.delete_prefix(ctx, f"{ws}/libraries/{library_id}/{document_id}/")
        await storage.delete(ctx, storage.library_text(ws, library_id, document_id))
    except Exception as exc:
        logger.info("document files delete skipped: %s", exc)


# --------------------------------------------------------------------------- retrieval
async def retrieve(ctx: Any, library_ids: List[str], query: str, top_k: Optional[int] = None, threshold: Optional[float] = None) -> List[Dict[str, Any]]:
    from app.providers.models import ProviderLibrary, ProviderLibraryDocument

    def _corpora() -> Dict[str, str]:
        db = _session()
        try:
            q = db.query(ProviderLibrary).filter(ProviderLibrary.id.in_(list(library_ids)))
            ws = _ws(ctx)
            if ws:
                q = q.filter(ProviderLibrary.workspace_id == ws)
            return {r.rag_corpus: r.id for r in q.all() if r.rag_corpus}
        finally:
            db.close()

    corpora = await asyncio.to_thread(_corpora)
    if not corpora or not (query or "").strip():
        return []
    body = {
        "vertexRagStore": {
            "ragResources": [{"ragCorpus": c} for c in corpora],
            "vectorDistanceThreshold": float(threshold if threshold is not None else settings.RAG_DISTANCE_THRESHOLD),
        },
        "query": {"text": query, "ragRetrievalConfig": {"topK": int(top_k or settings.RAG_TOP_K)}},
    }
    data = await _call(ctx, "POST", f"{_base(ctx)}:retrieveContexts", body)
    contexts = ((data.get("contexts") or {}).get("contexts")) or []

    def _docs_by_uri() -> Dict[str, Dict[str, Any]]:
        db = _session()
        try:
            rows = db.query(ProviderLibraryDocument).filter(ProviderLibraryDocument.library_id.in_(list(corpora.values()))).all()
            return {r.text_gcs_uri: {"document_id": r.id, "filename": r.filename, "library_id": r.library_id} for r in rows if r.text_gcs_uri}
        finally:
            db.close()

    by_uri = await asyncio.to_thread(_docs_by_uri)
    out: List[Dict[str, Any]] = []
    for c in contexts:
        uri = c.get("sourceUri") or ""
        meta = by_uri.get(uri, {})
        out.append(
            {
                "text": c.get("text") or (c.get("chunk") or {}).get("text") or "",
                "source_uri": uri,
                "document_id": meta.get("document_id"),
                "filename": meta.get("filename") or c.get("sourceDisplayName"),
                "library_id": meta.get("library_id"),
                "score": c.get("score", c.get("distance")),
            }
        )
    return out


# --------------------------------------------------------------------------- recovery
async def requeue_stale() -> int:
    """Start-up pass (``runs/recovery.py``): re-index documents left ``Running`` > 15 min.

    The original bytes are read back from GCS and the normal background pipeline is
    started again in each document's own workspace context. A document whose
    workspace credentials or original are gone is marked ``Failed``.
    """
    from app.auth.context import unscoped
    from app.providers import context as pctx
    from app.providers.google import storage
    from app.providers.models import ProviderLibrary, ProviderLibraryDocument

    cutoff = (datetime.now(timezone.utc) - STALE_AFTER).replace(tzinfo=None)

    def _stale() -> List[Dict[str, Any]]:
        with unscoped():
            db = _session()
            try:
                rows = (
                    db.query(ProviderLibraryDocument, ProviderLibrary.rag_corpus)
                    .join(ProviderLibrary, ProviderLibrary.id == ProviderLibraryDocument.library_id)
                    .filter(ProviderLibraryDocument.processing_status == "Running", ProviderLibraryDocument.updated_at < cutoff)
                    .all()
                )
                return [
                    {"id": d.id, "ws": d.workspace_id, "lib": d.library_id, "corpus": corpus, "uri": d.gcs_uri, "filename": d.filename, "mime": d.mime_type}
                    for d, corpus in rows
                ]
            finally:
                db.close()

    stale = await asyncio.to_thread(_stale)
    for d in stale:
        try:
            ctx = pctx.context_for_workspace(d["ws"]) if d["ws"] else pctx.platform_context()
            content = await storage.get(ctx, d["uri"])
            await asyncio.to_thread(_set_doc, d["id"], updated_at=datetime.now(timezone.utc))
            _spawn(_index_document(ctx, d["corpus"], d["lib"], d["id"], d["filename"], content, d["mime"] or ""))
        except Exception as exc:
            logger.warning("document %s could not be re-queued: %s", d["id"], exc)
            await asyncio.to_thread(_set_doc, d["id"], processing_status="Failed", error="Indexing was interrupted by a restart; upload the document again.")
    return len(stale)


async def purge_workspace(ctx: Any) -> int:
    """Cleanup: delete every library of the context's workspace."""
    libs = await list_libraries(ctx)
    for lib in libs:
        try:
            await delete_library(ctx, lib["id"])
        except Exception as exc:
            logger.warning("library %s purge failed: %s", lib["id"], exc)
    return len(libs)
