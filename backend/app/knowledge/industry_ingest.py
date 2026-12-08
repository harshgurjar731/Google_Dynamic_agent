"""Turns an uploaded industry document, URL, pasted text or structured pack into industry
knowledge items filed on the chosen node of the domain tree.

Packs import as approved because they are authored on purpose; extracted facts wait for
review by default. The model can only place an item on a node from the list it is
shown, which keeps filing accurate.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import time
from typing import Any, Dict, List, Optional, Tuple

from app.knowledge import embed, extract, industry, store
from app.knowledge.distill import chunks
from app.knowledge.store import KnowledgeError

FORCES = {"mandatory": "must", "prohibited": "avoid", "recommended": "should", "informational": "may"}
DOCUMENT_TYPES = ("industry_reference", "process_document", "build_guidance", "data", "other")
_WRONG_PLACE = {
    "process_document": "This looks like a process document — add it on the Processes page instead.",
    "build_guidance": "This looks like build guidance — add it on the Guidance page instead.",
    "data": "This looks like data rather than industry knowledge — attach it to a workflow or a document library.",
    "other": "No industry knowledge was found in this document.",
}
PACK_FORMAT = "industry-knowledge-pack/v1"
DUPLICATE_SIMILARITY = 0.95

SYSTEM_PROMPT = """You extract industry knowledge — regulations, standards, business rules, metrics, risks, processes and definitions — from a document, for a platform that designs AI agents and workflows in that industry.

First classify the excerpt as one document_type: industry_reference (facts about the industry), process_document (how one organisation runs a process), build_guidance (how to build software or agents), data (records, tables of values) or other. Extract items ONLY from an industry_reference.

The knowledge is filed under: {node_path}
File each item on the most specific node it is true at, using ONLY one of these node ids:
{nodes}

For each item return:
- category: regulation | standard | business_rule | metric | risk | process | definition
- force: mandatory (the text says it must be done) | prohibited (must not be done) | recommended | informational
- title: at most 12 words
- body: the fact itself, at most 3 sentences, standing alone (name the regulation, threshold or formula exactly)
- node: a node id from the list
- jurisdiction: "global" or an ISO country / region code such as GB, US, US-CA, EU
- as_of: the date the fact is current as of, if stated (YYYY or YYYY-MM-DD), else null
- tags: up to 6 words people would search for
- page: the page number from the nearest page marker, or null; quote: the supporting sentence, at most 40 words
- confidence: high | medium | low

Return only JSON: {{"document_type": "...", "items": [ ... ]}}"""

USER_PROMPT = """Document: {title}
Default jurisdiction: {jurisdiction}
Excerpt {index} of {total}:

{text}"""


def _subtree(concept_id: str) -> List[Dict[str, Any]]:
    from app.catalog import store as cstore

    out = []
    for cid in cstore.descendants(concept_id):
        c = cstore.get_concept(cid)
        if c and c["scheme_id"] == "domain":
            out.append(c)
    return out


def _clean(raw: Any, allowed_nodes: List[str], default_node: str, jurisdiction: str) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()[:200]
    body = str(raw.get("body") or raw.get("statement") or "").strip()[:2000]
    if not title or not body:
        return None
    cat = str(raw.get("category") or "").strip().lower()
    cat = store.LEGACY_REFERENCE_CATEGORIES.get(cat, cat)
    if cat not in store.REFERENCE_CATEGORIES:
        cat = "definition"
    force = str(raw.get("force") or "").strip().lower()
    strength = FORCES.get(force, raw.get("strength") if raw.get("strength") in store.STRENGTHS else "may")
    node = raw.get("node") if raw.get("node") in allowed_nodes else default_node
    tags = raw.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",")]
    try:
        page = int(raw.get("page")) if raw.get("page") not in (None, "") else None
    except (TypeError, ValueError):
        page = None
    return {"kind": "reference", "category": cat, "title": title, "body": body, "strength": strength,
            "concept_id": node, "jurisdiction": store.normalise_jurisdiction(raw.get("jurisdiction") or jurisdiction),
            "as_of": str(raw.get("as_of"))[:10] if raw.get("as_of") else None,
            "tags": [str(t).strip() for t in tags if str(t).strip()][:6], "page": page,
            "quote": str(raw.get("quote") or "")[:300],
            "confidence": raw.get("confidence") if raw.get("confidence") in ("high", "medium", "low") else "medium"}


async def distil(client: Any, text: str, title: str, concept_id: str,
                 jurisdiction: str = "global") -> Tuple[List[Dict[str, Any]], List[str], Dict[str, int]]:
    from app.core.decision import LONG_TIMEOUT_MS, decide, parse_json

    model = industry.setting("INDUSTRY_DISTILL_MODEL") or industry.setting("KNOWLEDGE_DISTILL_MODEL")
    nodes = _subtree(concept_id)
    node_ids = [n["id"] for n in nodes]
    system = SYSTEM_PROMPT.format(node_path=industry.path_label(concept_id),
                                  nodes="\n".join(f"- {n['id']} — {n['label']}" for n in nodes))
    parts = chunks(text)
    notes: List[str] = []
    cap = int(industry.setting("INDUSTRY_MAX_EXCERPTS", 40))
    if len(parts) > cap:
        notes.append(f"Only the first {cap} of {len(parts)} excerpts were read.")
        parts = parts[:cap]

    async def one(i: int, part: str) -> Dict[str, Any]:
        raw = await decide(client, model, system,
                           USER_PROMPT.format(title=title or "Untitled", jurisdiction=jurisdiction, index=i + 1,
                                              total=len(parts), text=part),
                           phase="industry_distill", timeout_ms=LONG_TIMEOUT_MS, temperature=0.1)
        return parse_json(raw, {}) or {}

    results = await asyncio.gather(*[one(i, p) for i, p in enumerate(parts)], return_exceptions=True)
    items: List[Dict[str, Any]] = []
    types: Dict[str, int] = {}
    for i, res in enumerate(results):
        if isinstance(res, BaseException):
            notes.append(f"Excerpt {i + 1} could not be read: {res}")
            continue
        dtype = res.get("document_type") if res.get("document_type") in DOCUMENT_TYPES else "other"
        types[dtype] = types.get(dtype, 0) + 1
        if dtype != "industry_reference":
            continue
        for raw in res.get("items") or []:
            item = _clean(raw, node_ids, concept_id, jurisdiction)
            if item:
                items.append(item)
    return items, notes, types


def _save(items: List[Dict[str, Any]], source_id: Optional[int], status_for: Any, origin: str) -> Tuple[List[int], int]:
    hashes = {i.get("content_hash") for i in store.list_items(kind="reference")}
    created, skipped = [], 0
    for it in items:
        h = store.content_hash(it["title"], it["body"])
        if h in hashes:
            skipped += 1
            continue
        hashes.add(h)
        data = {k: v for k, v in it.items() if k not in ("page", "quote", "confidence")}
        data.update({"status": status_for(it), "origin": origin, "source_id": source_id,
                     "confidence": {"high": 0.9, "medium": 0.6, "low": 0.3}.get(it.get("confidence"), 1.0),
                     "source_ref": {"page": it.get("page"), "quote": it.get("quote")} if it.get("page")
                     or it.get("quote") else None})
        try:
            created.append(store.create_item(data)["id"])
        except KnowledgeError:
            skipped += 1
    return created, skipped


def _dedupe_by_meaning(new_ids: List[int]) -> int:
    from app.knowledge.retrieval import _cosine

    new = store.list_items(ids=new_ids, embedding=True)
    approved = [i for i in store.list_items(kind="reference", status="active", embedding=True)
                if i.get("embedding") and i["id"] not in set(new_ids)]
    retired = 0
    for it in new:
        if not it.get("embedding"):
            continue
        for other in approved:
            if _cosine(it["embedding"], other["embedding"]) >= DUPLICATE_SIMILARITY:
                store.set_status(it["id"], "retired", f"Duplicate of industry:{other['id']}.")
                retired += 1
                break
    return retired


async def distil_source(client: Any, source_id: int, auto_approve: Optional[bool] = None,
                        jurisdiction: str = "global") -> Dict[str, Any]:
    source = store.get_source(source_id, text=True)
    if source is None:
        raise KnowledgeError(f"Source {source_id} not found.")
    if not (source.get("text") or "").strip():
        raise KnowledgeError("The source has no extracted text.")
    auto = industry.setting("INDUSTRY_AUTO_APPROVE", False) if auto_approve is None else bool(auto_approve)
    for old in store.list_items(source_id=source_id, statuses=("proposed", "conflicting")):
        store.delete_item(old["id"])
    items, notes, types = await distil(client, source["text"], source.get("title") or "", source["concept_id"],
                                       jurisdiction)
    created, skipped = _save(items, source_id,
                             lambda it: "active" if auto and it.get("confidence") == "high" else "proposed",
                             "distilled")
    embedded = await embed.embed_missing(client, created) if created else 0
    retired = _dedupe_by_meaning(created) if embedded else 0
    if not created and types:
        main = max(types, key=types.get)
        if main in _WRONG_PLACE:
            notes.append(_WRONG_PLACE[main])
    store.update_source(source_id, {"status": "distilled", "item_count": len(created),
                                    "message": " ".join(notes)[:4000]})
    return {"source_id": source_id, "created": len(created), "skipped_duplicates": skipped, "embedded": embedded,
            "retired_duplicates": retired, "document_types": types, "notes": notes, "item_ids": created}


# --------------------------------------------------------------------------- packs
def pack_template(concept_id: Optional[str] = None) -> Dict[str, Any]:
    return {"format": PACK_FORMAT, "node": concept_id or "domain.lending.mortgage", "jurisdiction": "GB",
            "source": "Where these facts come from (a regulation, handbook or internal policy)",
            "entries": [{"category": "regulation", "force": "mandatory", "title": "Affordability must be assessed",
                         "body": "A lender must assess whether the borrower can afford the repayments before "
                                 "making a mortgage offer.", "as_of": "2024-01-01",
                         "tags": ["affordability", "responsible lending"], "source_page": 12}]}


def pack_template_csv() -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["category", "force", "title", "body", "node", "jurisdiction", "as_of", "tags", "source_page"])
    w.writerow(["regulation", "mandatory", "Affordability must be assessed",
                "A lender must assess whether the borrower can afford the repayments before making a mortgage offer.",
                "", "GB", "2024-01-01", "affordability;responsible lending", "12"])
    return buf.getvalue()


def parse_pack(data: bytes, filename: str = "") -> Optional[Dict[str, Any]]:
    """A structured pack from JSON, YAML or CSV, or None when the file is not a pack."""
    name = (filename or "").lower()
    text = extract._decode(data)
    if name.endswith(".csv"):
        rows = list(csv.DictReader(io.StringIO(text)))
        if not rows or "title" not in rows[0] or "body" not in rows[0]:
            return None
        entries = []
        for r in rows:
            e = {k: v for k, v in r.items() if v not in (None, "")}
            if "tags" in e:
                e["tags"] = [t.strip() for t in str(e["tags"]).replace(",", ";").split(";") if t.strip()]
            entries.append(e)
        return {"format": PACK_FORMAT, "entries": entries}
    try:
        if name.endswith((".yaml", ".yml")):
            import yaml

            doc = yaml.safe_load(text)
        elif name.endswith(".json"):
            doc = json.loads(text)
        else:
            return None
    except Exception:  # noqa: BLE001
        return None
    if isinstance(doc, dict) and (doc.get("format") == PACK_FORMAT or isinstance(doc.get("entries"), list)):
        return doc
    return None


def import_pack(pack: Dict[str, Any], concept_id: str, source_id: Optional[int] = None,
                jurisdiction: Optional[str] = None) -> Dict[str, Any]:
    node = pack.get("node") or concept_id
    nodes = [n["id"] for n in _subtree(concept_id)]
    if node not in nodes:
        node = concept_id
    default_j = jurisdiction or pack.get("jurisdiction") or "global"
    notes: List[str] = []
    items = []
    for i, e in enumerate(pack.get("entries") or []):
        if not isinstance(e, dict) or not e.get("title") or not e.get("body"):
            notes.append(f"Entry {i + 1} skipped: it needs a title and a body.")
            continue
        if e.get("node") and e["node"] not in nodes:
            notes.append(f"Entry {i + 1} ('{e['title']}') named node {e['node']}, which is outside "
                         f"{industry.path_label(concept_id)}; filed on {node} instead.")
        raw = {**e, "page": e.get("source_page"), "confidence": "high"}
        item = _clean(raw, nodes, node if not e.get("node") or e["node"] not in nodes else e["node"], default_j)
        if item:
            items.append(item)
    created, skipped = _save(items, source_id, lambda it: "active", "user")
    return {"created": len(created), "skipped_duplicates": skipped, "notes": notes, "item_ids": created}


async def add_source(client: Any, concept_id: str, data: Optional[bytes] = None, filename: Optional[str] = None,
                     url: Optional[str] = None, text: Optional[str] = None, title: Optional[str] = None,
                     jurisdiction: Optional[str] = None, auto_approve: Optional[bool] = None,
                     content_type: Optional[str] = None) -> Dict[str, Any]:
    problem = industry.check_node(concept_id)
    if problem:
        raise KnowledgeError(problem)
    if not data and not (url or "").strip() and not (text or "").strip():
        raise KnowledgeError("Provide a file, a URL or some text.")
    j = store.normalise_jurisdiction(jurisdiction)
    src = store.create_source({"title": title or filename or url or "Pasted text",
                               "source_type": "file" if data else ("url" if url else "text"), "filename": filename,
                               "url": url, "concept_id": concept_id, "purpose": "industry", "status": "pending"})
    if data:
        pack = parse_pack(data, filename or "")
        if pack is not None:
            result = import_pack(pack, concept_id, src["id"], j)
            if result["item_ids"]:
                await embed.embed_missing(client, result["item_ids"])
            store.update_source(src["id"], {"status": "distilled", "item_count": result["created"],
                                            "message": " ".join(result["notes"])[:4000]})
            return {"source_id": src["id"], **result, "pack": True}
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
    store.update_source(src["id"], {"status": "extracted", "text": markdown, "message": f"Read with {method}.",
                                    "title": title or page_title or src["title"],
                                    "extraction_seconds": round(time.monotonic() - t0, 2)})
    return await distil_source(client, src["id"], auto_approve, j)
