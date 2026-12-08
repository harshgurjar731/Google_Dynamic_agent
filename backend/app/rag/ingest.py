"""The ingestion pipeline from upload to reviewable draft, and the commit into Neo4j.

1. wait for RAG Engine to index the document, then fetch its library text;
2. chunk it; 3. extract each chunk in parallel; 4. merge, then save the draft.

Text comes only from the library (no OCR fallback), so both retrieval paths read the
same text. The chunk ceiling is a cost control: a 400-page PDF cannot spend a hundred
calls. The status is returned explicitly, never inferred from a message. Commit
re-sanitises (the draft may have been edited by another request in between), and
nothing reaches the graph without an explicit commit.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from app.config import settings
from app.rag import entities, graph_store, library_ontology, prompts, store, timeline

logger = logging.getLogger(__name__)

_tasks: Set[asyncio.Task] = set()

# Library processing states, lower-cased. RAG Engine reports Running / Completed / Failed;
# the other names are kept so any provider's states are understood.
_TERMINAL_FAILURES = {"error", "missing_content", "failed"}
_READY = {"done", "noop", "self_managed", "completed"}
_EXTRACT_TIMEOUT_MS = 120000


def _parse_json(raw: Any) -> Dict[str, Any]:
    s = str(raw or "").strip()
    m = re.match(r"^```[a-zA-Z]*\s*(.*?)\s*```$", s, re.S)
    if m:
        s = m.group(1)
    try:
        data = json.loads(s)
    except ValueError:
        m = re.search(r"\{.*\}", s, re.S)
        try:
            data = json.loads(m.group(0)) if m else {}
        except ValueError:
            data = {}
    return data if isinstance(data, dict) else {}


def chunk_text(text: str) -> List[str]:
    """Pack paragraphs up to the size, carrying an overlap tail; hard-split oversized paragraphs."""
    size = max(1000, int(settings.RAG_CHUNK_CHARS))
    overlap = min(int(settings.RAG_CHUNK_OVERLAP), size // 2)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]
    chunks: List[str] = []
    cur = ""

    def flush() -> str:
        if cur.strip():
            chunks.append(cur)
            return cur[-overlap:] if overlap else ""
        return ""

    for para in paragraphs:
        if len(para) > size:
            flush()
            cur = ""
            step = size - overlap
            for i in range(0, len(para), step):
                chunks.append(para[i:i + size])
                if i + size >= len(para):
                    break
            continue
        candidate = f"{cur}\n\n{para}" if cur else para
        if len(candidate) > size:
            tail = flush()
            cur = f"{tail}\n\n{para}" if tail else para
        else:
            cur = candidate
    flush()
    limit = int(settings.RAG_MAX_CHUNKS_PER_DOC)
    if len(chunks) > limit:
        logger.warning("Document has %d chunks; only the first %d are extracted.", len(chunks), limit)
        chunks = chunks[:limit]
    return chunks


def _get(obj: Any, key: str) -> Any:
    if obj is None:
        return None
    return obj.get(key) if hasattr(obj, "get") else getattr(obj, key, None)


async def fetch_text(client: Any, library_id: str, doc_id: str) -> Tuple[str, Optional[str], str]:
    """Returns (text, reason, status) where status is ok | failed | unsupported."""
    with timeline.stage("library_indexing") as st:
        state = ""
        for attempt in range(int(settings.RAG_TEXT_POLL_ATTEMPTS)):
            try:
                info = await client.libraries.documents.status_async(library_id, doc_id)
                state = str(_get(info, "processing_status") or "").strip().lower()
            except Exception as exc:  # noqa: BLE001
                st.set(error=str(exc))
                return "", f"Google could not process this document ({exc}).", "failed"
            if state in _TERMINAL_FAILURES:
                st.set(state=state)
                return "", f"Google could not process this document ({state}).", "failed"
            if state in _READY:
                break
            await asyncio.sleep(int(settings.RAG_TEXT_POLL_SECONDS))
        else:
            st.set(state=state)
            return "", "The document is still being indexed. Try extracting again in a few minutes.", "failed"
        st.set(state=state, attempts=attempt + 1)
    with timeline.stage("fetch_text") as st:
        try:
            content = await client.libraries.documents.text_content_async(library_id, doc_id)
        except Exception as exc:  # noqa: BLE001
            return "", f"The library text could not be read ({exc}).", "failed"
        text = str(_get(content, "text") or "")
        st.set(chars=len(text))
        if not text.strip():
            return "", ("The library holds no extracted text for this document, so it cannot be graphed. It remains "
                        "searchable through the document library tool."), "unsupported"
        return text, None, "ok"


def _text_of(result: Any) -> str:
    try:
        choice = _get(result, "choices")[0]
        content = _get(_get(choice, "message"), "content")
        if isinstance(content, list):
            return "".join(str(_get(c, "text") or "") for c in content)
        return str(content or "")
    except Exception:  # noqa: BLE001
        return ""


async def extract_chunks(client: Any, filename: str, chunks: List[str], rules: Optional[str], model: str,
                         ontology: Optional[Dict[str, Any]] = None) -> List[Tuple[int, Dict[str, Any]]]:
    system = prompts.build_system_prompt(rules, ontology)
    sem = asyncio.Semaphore(max(1, int(settings.RAG_EXTRACTION_CONCURRENCY)))

    async def one(i: int, text: str) -> Tuple[int, Dict[str, Any]]:
        async with sem:
            with timeline.stage("extract_chunk", meta={"chunk": i + 1, "of": len(chunks), "chars": len(text)}) as st:
                try:
                    result = await client.chat.complete_async(
                        model=model, temperature=0, response_format={"type": "json_object"},
                        timeout_ms=_EXTRACT_TIMEOUT_MS,
                        messages=[{"role": "system", "content": system},
                                  {"role": "user", "content": prompts.build_user_prompt(filename, i, len(chunks),
                                                                                       text)}])
                    data = _parse_json(_text_of(result))
                    st.set(entities=len(data.get("entities") or []), relations=len(data.get("relations") or []))
                    return i, data
                except Exception as exc:  # noqa: BLE001 - a failed chunk costs only that chunk
                    st.note(f"chunk failed: {exc}")
                    st.set(failed=True)
                    return i, {}

    results = await asyncio.gather(*[one(i, c) for i, c in enumerate(chunks)])
    return sorted(results, key=lambda r: r[0])


async def ingest(client: Any, document_id: int, rules: Optional[str] = None) -> Dict[str, Any]:
    doc = store.get_document(document_id)
    if doc is None:
        raise LookupError(f"RAG document {document_id} not found.")
    rules = rules if rules is not None else (doc.get("rules") or store.get_rules(doc["library_id"]) or None)
    model = settings.RAG_EXTRACTION_MODEL
    ontology = library_ontology.get_approved(doc["library_id"])
    schema = entities.Schema.for_library(doc["library_id"])
    trace_id = timeline.start("ingest", f"document:{document_id}")
    store.update_document(document_id, status="indexing", error=None, trace_id=trace_id)
    meta = {"filename": doc["filename"], "model": model, "rules": bool(rules),
            "ontology": f"v{ontology['version']}: {len(ontology['entity_types'])} types" if ontology else "generic"}
    with timeline.stage("ingest", meta=meta) as root:
        text, reason, status = await fetch_text(client, doc["library_id"], doc["provider_doc_id"])
        if status != "ok":
            store.update_document(document_id, status=status, error=reason)
            root.note(reason or status)
            return {"status": status, "trace_id": trace_id, "error": reason}
        store.update_document(document_id, status="extracted", char_count=len(text))
        with timeline.stage("chunk") as st:
            chunks = chunk_text(text)
            st.set(chunks=len(chunks))
        if not chunks:
            reason = "The document text produced nothing to extract."
            store.update_document(document_id, status="unsupported", error=reason)
            return {"status": "unsupported", "trace_id": trace_id, "error": reason}
        store.update_document(document_id, status="extracting", chunk_count=len(chunks))
        results = await extract_chunks(client, doc["filename"], chunks, rules, model, ontology)
        with timeline.stage("merge") as st:
            payload = entities.merge(results, "llm", schema)
            st.set(entities=len(payload["entities"]), relations=len(payload["relations"]),
                   dropped_relations=payload["dropped_relations"], unmapped_entities=payload["unmapped_entities"],
                   unmapped_predicates=payload["unmapped_predicates"])
        store.save_draft(document_id, payload, model=model, rules=rules, status="pending")
        version = ontology["version"] if ontology else None
        store.update_document(document_id, status="proposed", ontology_version=version, error=None)
        root.set(entities=len(payload["entities"]), relations=len(payload["relations"]))
    return {"status": "proposed", "trace_id": trace_id, "entities": len(payload["entities"]),
            "relations": len(payload["relations"]), "ontology_version": version,
            "unmapped_entities": payload["unmapped_entities"], "unmapped_predicates": payload["unmapped_predicates"]}


def schedule(client: Any, document_id: int, rules: Optional[str] = None) -> Optional[str]:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None

    async def run() -> None:
        try:
            await ingest(client, document_id, rules)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Ingest of RAG document %s failed: %s", document_id, exc)
            try:
                store.update_document(document_id, status="failed", error=str(exc)[:2000])
            except Exception:  # noqa: BLE001
                pass

    task = loop.create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return "scheduled"


async def commit(document_id: int, library_name: Optional[str] = None) -> Dict[str, Any]:
    doc = store.get_document(document_id)
    if doc is None:
        raise LookupError(f"RAG document {document_id} not found.")
    draft = store.get_draft(document_id)
    if draft is None:
        raise ValueError("This document has no draft to commit. Extract it first.")
    if not await asyncio.to_thread(graph_store.available):
        raise RuntimeError("The knowledge graph is unavailable — start it with 'docker compose up -d neo4j'.")
    trace_id = timeline.adopt(doc.get("trace_id"), "ingest", f"document:{document_id}") or \
        timeline.start("ingest", f"document:{document_id}")
    schema = entities.Schema.for_library(doc["library_id"])
    with timeline.stage("commit") as st:
        clean = entities.sanitize_draft({"entities": draft["entities"], "relations": draft["relations"]}, schema)
        rows, rels = entities.to_graph_rows(clean)
        skipped = (len(clean["entities"]) - len(rows)) + (len(clean["relations"]) - len(rels))
        written = await asyncio.to_thread(graph_store.commit_document, doc["library_id"],
                                          library_name or doc["library_id"], document_id, doc["filename"], rows, rels)
        st.set(skipped_unmapped=skipped, **written)
    store.set_draft_status(document_id, "committed")
    approved = library_ontology.get_approved(doc["library_id"])
    store.update_document(document_id, status="graphed", error=None,
                          ontology_version=approved["version"] if approved else None)
    return {"status": "graphed", "document_id": document_id, "trace_id": trace_id, "skipped_unmapped": skipped,
            **written}
