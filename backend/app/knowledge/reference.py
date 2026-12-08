"""The seed-and-CRUD surface kept from the old run-time industry-knowledge feature.

Industry knowledge is now read while planning (``IndustryKnowledgeLayer``) and by
tool/activity code generation (``knowledge.industry``); nothing searches it at run
time. What stays is what the seed loader, the boot migration and the old import path
(``app.ontology.knowledge``) use.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.database import SessionLocal  # noqa: F401 - imported so tests can patch it
from app.knowledge import store

KINDS = tuple(store.INDUSTRY_CATEGORIES) + ("glossary", "best_practice")


def _to_dict(item: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": item["id"], "concept_id": item.get("concept_id"), "kind": item.get("category"),
            "title": item.get("title"), "body": item.get("body"), "tags": item.get("tags") or [],
            "as_of": item.get("as_of"), "source": item.get("origin")}


def ensure_schema() -> Dict[str, int]:
    return store.ensure_schema()


def list_entries(concept_id: Optional[str] = None, kind: Optional[str] = None, limit: int = 500) -> List[Dict[str, Any]]:
    items = store.list_items(kind="reference", status="active", concept_id=concept_id, limit=limit)
    if kind:
        cat = store.LEGACY_REFERENCE_CATEGORIES.get(kind, kind)
        items = [i for i in items if i.get("category") == cat]
    return [_to_dict(i) for i in items]


def upsert_entry(concept_id: str, title: str, body: str, kind: str = "definition", tags: Optional[List[str]] = None,
                 source: str = "user", as_of: Optional[str] = None) -> Dict[str, Any]:
    if not concept_id or not title or not body:
        raise ValueError("concept_id, title and body are required.")
    from app.catalog import store as cstore

    if cstore.get_concept(concept_id) is None:
        raise ValueError(f"Concept '{concept_id}' does not exist.")
    if kind == "best_practice":
        data = {"kind": "guidance", "category": "best_practice", "audience": "both", "strength": "should"}
    else:
        data = {"kind": "reference", "category": store.LEGACY_REFERENCE_CATEGORIES.get(kind, kind)
                if store.LEGACY_REFERENCE_CATEGORIES.get(kind, kind) in store.REFERENCE_CATEGORIES else "definition"}
    data.update({"concept_id": concept_id, "title": title, "body": body, "tags": tags or [], "as_of": as_of,
                 "origin": source, "status": "active"})
    try:
        return _to_dict(store.upsert_item(data, key=("concept_id", "title")))
    except store.KnowledgeError as exc:
        raise ValueError(str(exc)) from exc


def delete_entry(entry_id: int) -> bool:
    return store.delete_item(entry_id)


def counts() -> Dict[str, int]:
    items = store.list_items(kind="reference", status="active")
    return {"entries": len(items), "concepts": len({i.get("concept_id") for i in items if i.get("concept_id")})}
