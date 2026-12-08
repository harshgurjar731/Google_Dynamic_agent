"""Document libraries (the ``document_library`` built-in tool's corpora).

Every call goes through ``client.libraries`` / ``client.libraries.documents``
(``providers.google.rag_engine``). Deleting a library also removes everything graph
RAG derived from it locally.

The described source used an undefined ``_HEADERS`` in create/update (a NameError);
this build is the corrected rebuild and has no such constant.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)


def _client() -> Any:
    from app.dependencies import get_ai_client

    return get_ai_client()


def _plain(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(getattr(obj, "__dict__", {}))


def _items(listing: Any) -> List[Dict[str, Any]]:
    d = _plain(listing)
    items = d.get("data") or d.get("items") or []
    return [_plain(i) for i in items]


async def list_libraries() -> List[Dict[str, Any]]:
    listing = await _client().libraries.list_async()
    return [{"id": lib.get("id"), "name": lib.get("name"), "description": lib.get("description") or "",
             "document_count": lib.get("document_count", lib.get("nb_documents", 0)) or 0,
             "created_at": lib.get("created_at")} for lib in _items(listing)]


async def create_library(name: str, description: Optional[str] = None) -> Dict[str, Any]:
    try:
        return _plain(await _client().libraries.create_async(name, description or ""))
    except httpx.HTTPStatusError as exc:
        logger.error("create_library failed: %s", exc.response.text)
        raise


async def update_library(library_id: str, name: Optional[str] = None,
                         description: Optional[str] = None) -> Dict[str, Any]:
    try:
        return _plain(await _client().libraries.update_async(library_id, name, description))
    except httpx.HTTPStatusError as exc:
        logger.error("update_library failed: %s", exc.response.text)
        raise


def _purge_local_graph(library_id: str) -> Dict[str, Any]:
    """Best effort: the Neo4j library graph, its domains, ontology versions and rag rows."""
    summary: Dict[str, Any] = {}
    errors: List[str] = []
    try:
        from app.rag import graph_store

        summary["graph"] = graph_store.delete_library_graph(library_id)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"graph: {exc}")
    try:
        from app.rag import library_domain

        library_domain.clear_domains(library_id)
        summary["domains_cleared"] = True
    except Exception as exc:  # noqa: BLE001
        errors.append(f"domains: {exc}")
    try:
        from app.rag import library_ontology

        summary["ontology_versions"] = library_ontology.delete_for_library(library_id)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"ontology: {exc}")
    try:
        from app.database import SessionLocal
        from app.rag.models import RagDocument

        db = SessionLocal()
        try:
            summary["documents"] = db.query(RagDocument).filter(RagDocument.library_id == library_id).delete(
                synchronize_session=False)
            db.commit()
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"documents: {exc}")
    if errors:
        summary["error"] = "; ".join(errors)
        logger.warning("Local graph purge for library %s incomplete: %s", library_id, summary["error"])
    return summary


async def delete_library(library_id: str) -> Dict[str, Any]:
    try:
        await _client().libraries.delete_async(library_id)
    except httpx.HTTPStatusError as exc:
        logger.error("delete_library failed: %s", exc.response.text)
        raise
    try:
        from app.workflow_inputs import documents as wf_documents

        await asyncio.to_thread(wf_documents.forget_library, library_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not forget workflow inputs for library %s: %s", library_id, exc)
    rag = await asyncio.to_thread(_purge_local_graph, library_id)
    return {"deleted": True, "library_id": library_id, "rag": rag}


async def list_documents(library_id: str) -> List[Dict[str, Any]]:
    listing = await _client().libraries.documents.list_async(library_id)
    return [{"id": d.get("id"), "filename": d.get("filename") or d.get("name") or "Unknown",
             "size": d.get("size", d.get("bytes")), "created_at": d.get("created_at"),
             "mime_type": d.get("mime_type")} for d in _items(listing)]


async def upload_document(library_id: str, filename: str, content: bytes,
                          content_type: Optional[str] = None, source_url: Optional[str] = None) -> Dict[str, Any]:
    try:
        doc = _plain(await _client().libraries.documents.upload_async(
            library_id, (filename, content, content_type), source_url=source_url))
    except httpx.HTTPStatusError as exc:
        logger.error("upload_document failed: %s", exc.response.text)
        raise
    return {"id": doc.get("id"), "filename": doc.get("filename") or doc.get("name") or filename,
            "library_id": library_id}


async def delete_document(library_id: str, document_id: str) -> Dict[str, Any]:
    await _client().libraries.documents.delete_async(library_id, document_id)
    return {"deleted": True, "library_id": library_id, "document_id": document_id}


def _webpage_filename(url: str) -> str:
    parsed = urlparse(url)
    stem = f"{parsed.netloc}{parsed.path}".rstrip("/")
    stem = re.sub(r"[/.]", "_", stem)[:80] or "page"
    return f"{stem}.html"


async def upload_webpage(library_id: str, url: str) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as http:
        resp = await http.get(url)
        resp.raise_for_status()
    filename = _webpage_filename(url)
    content_type = (resp.headers.get("content-type") or "text/html").split(";", 1)[0].strip()
    out = await upload_document(library_id, filename, resp.content, content_type, source_url=url)
    out["source_url"] = url
    return out
