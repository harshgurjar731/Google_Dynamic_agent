"""Adds a knowledge source once, with review.

Extract → distill → scope to a catalog node → de-duplicate by content hash → embed →
check for conflicts → leave the items proposed (unless auto-approve lets high-confidence
items through). Optionally the original is stored in a RAG library. A guidance source
keeps only guidance; industry documents go through ``knowledge.industry_ingest``.
Re-distilling replaces only unreviewed items.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Dict, List, Optional

from app.config import settings
from app.knowledge import distill as distill_mod
from app.knowledge import embed, extract, store
from app.knowledge.store import KnowledgeError

DUPLICATE_SIMILARITY = 0.95
CONFLICT_SIMILARITY = 0.82


def scope_for(hint: Optional[str], default: Optional[str] = None) -> Optional[str]:
    if not hint:
        return default
    from app.catalog import match

    best = None
    for scheme in ("process", "domain"):
        for c in match.score_concepts(hint, scheme)[:1]:
            if best is None or c["score"] > best["score"]:
                best = c
    return best["id"] if best and best["score"] >= 1.0 else default


def _polarity(item: Dict[str, Any]) -> bool:
    return item.get("strength") == "avoid"


def check_conflicts(new_ids: List[int]) -> Dict[str, List[Dict[str, Any]]]:
    from app.knowledge.retrieval import _cosine

    out: Dict[str, List[Dict[str, Any]]] = {"duplicates": [], "conflicts": []}
    new = store.list_items(ids=new_ids, kind="guidance", embedding=True)
    existing = [i for i in store.list_items(kind="guidance", status="active", embedding=True)
                if i.get("embedding") and i["id"] not in set(new_ids)]
    for item in new:
        vec = item.get("embedding")
        if not vec:
            continue
        best, best_sim = None, 0.0
        for other in existing:
            sim = _cosine(vec, other["embedding"])
            if sim > best_sim:
                best, best_sim = other, sim
        if best is None:
            continue
        if best_sim >= DUPLICATE_SIMILARITY and _polarity(item) == _polarity(best):
            store.set_status(item["id"], "retired", f"Duplicate of guidance:{best['id']}.")
            out["duplicates"].append({"id": item["id"], "of": best["id"], "similarity": round(best_sim, 3)})
        elif best_sim >= CONFLICT_SIMILARITY and _polarity(item) != _polarity(best):
            store.set_status(item["id"], "conflicting",
                             f"May contradict guidance:{best['id']} (\"{best['title']}\"). Review both.")
            out["conflicts"].append({"id": item["id"], "with": best["id"], "similarity": round(best_sim, 3)})
    return out


async def distill_source(client: Any, source_id: int, auto_approve: Optional[bool] = None) -> Dict[str, Any]:
    source = store.get_source(source_id, text=True)
    if source is None:
        raise KnowledgeError(f"Source {source_id} not found.")
    if not (source.get("text") or "").strip():
        raise KnowledgeError("The source has no extracted text.")
    auto = settings.GUIDANCE_AUTO_APPROVE if auto_approve is None else bool(auto_approve)
    for old in store.list_items(source_id=source_id, statuses=("proposed", "conflicting")):
        store.delete_item(old["id"])
    items, notes = await distill_mod.distill(client, source["text"], source.get("title") or "")
    facts = [i for i in items if i["kind"] == "reference"]
    if facts:
        notes.append(f"{len(facts)} industry fact(s) were left out: add this document on the Industry knowledge page, "
                     f"filed under its industry, to keep them.")
    items = [i for i in items if i["kind"] == "guidance"]
    known_hashes = {i.get("content_hash") for i in store.list_items()}
    created: List[int] = []
    skipped = 0
    for it in items:
        h = store.content_hash(it["title"], it["body"])
        if h in known_hashes:
            skipped += 1
            continue
        known_hashes.add(h)
        data = {k: v for k, v in it.items() if k not in ("scope_hint", "page", "quote", "confidence")}
        data.update({"concept_id": scope_for(it.get("scope_hint"), source.get("concept_id")),
                     "status": "active" if auto and it.get("confidence") == "high" else "proposed",
                     "origin": "distilled", "source_id": source_id,
                     "confidence": {"high": 0.9, "medium": 0.6, "low": 0.3}[it.get("confidence", "medium")],
                     "source_ref": {"page": it.get("page"), "quote": it.get("quote"),
                                    "document_id": source.get("document_id"), "library_id": source.get("library_id")}})
        try:
            created.append(store.create_item(data)["id"])
        except KnowledgeError:
            skipped += 1
    embedded = await embed.embed_missing(client, created) if created else 0
    report: Dict[str, List[Dict[str, Any]]] = {"duplicates": [], "conflicts": []}
    if created and embedded:
        report = check_conflicts(created)
    elif created:
        notes.append("Embeddings unavailable — ranked by keywords only, and not checked for conflicts.")
    store.update_source(source_id, {"status": "distilled", "item_count": len(created),
                                    "message": " ".join(notes)[:4000]})
    return {"source_id": source_id, "created": len(created), "skipped_duplicates": skipped, "embedded": embedded,
            "duplicates": report["duplicates"], "conflicts": report["conflicts"], "notes": notes, "item_ids": created}


async def add_source(client: Any, data: Optional[bytes] = None, url: Optional[str] = None, text: Optional[str] = None,
                     filename: Optional[str] = None, content_type: Optional[str] = None, title: Optional[str] = None,
                     concept_id: Optional[str] = None, library_id: Optional[str] = None,
                     auto_approve: Optional[bool] = None) -> Dict[str, Any]:
    if concept_id and not store._concept_exists(concept_id):
        raise KnowledgeError(f"Concept '{concept_id}' does not exist.")
    if not data and not (url or "").strip() and not (text or "").strip():
        raise KnowledgeError("Provide a file, a URL or some text.")
    source_type = "file" if data else ("url" if url else "text")
    src = store.create_source({"title": title or filename or url or "Pasted text", "source_type": source_type,
                               "filename": filename, "url": url, "library_id": library_id, "concept_id": concept_id,
                               "purpose": "guidance", "status": "pending"})
    t0 = time.monotonic()
    try:
        if data:
            markdown, method = await extract.from_bytes(client, data, filename or "document", content_type)
            page_title = None
        elif url:
            markdown, method, page_title = await extract.from_url(client, url)
        else:
            markdown, method, page_title = text or "", "text", None
    except Exception as exc:  # noqa: BLE001
        store.update_source(src["id"], {"status": "failed", "message": f"Could not read the source: {exc}"})
        raise KnowledgeError(f"Could not read the source: {exc}") from exc
    document_id = None
    if library_id and data:
        try:
            from app.services import library_service

            doc = await library_service.upload_document(library_id, filename or "document", data, content_type)
            document_id = (doc or {}).get("id")
        except Exception:  # noqa: BLE001 - best effort
            document_id = None
    store.update_source(src["id"], {"status": "extracted", "text": markdown, "document_id": document_id,
                                    "title": title or page_title or src["title"],
                                    "message": f"Read with {method}.",
                                    "extraction_seconds": round(time.monotonic() - t0, 2)})
    return await distill_source(client, src["id"], auto_approve)
