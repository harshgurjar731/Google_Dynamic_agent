"""Upserts the shipped YAML vocabulary into the catalog at every boot.

Idempotent and never deletes: concepts removed from the YAML stay in the database,
because annotations may point at them. A missing ``parent`` key means "no opinion", so
one file cannot undo a re-parenting declared by another. Files merge in name order
(later wins). A failure rolls back and is logged; it never crashes the boot.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.catalog.models import Concept, ConceptScheme

logger = logging.getLogger(__name__)

SEED_DIR = Path(__file__).resolve().parent / "seed"


def _read_seed_files(path: Optional[Path] = None) -> Dict[str, List[Dict[str, Any]]]:
    import yaml

    root = Path(path) if path else SEED_DIR
    merged: Dict[str, Dict[str, Dict[str, Any]]] = {"schemes": {}, "concepts": {}}
    entries: List[Dict[str, Any]] = []
    files = sorted(root.glob("*.yaml")) if root.is_dir() else ([root] if root.exists() else [])
    for f in files:
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # noqa: BLE001
            logger.warning("Seed file %s skipped: %s", f.name, exc)
            continue
        if not isinstance(data, dict):
            continue
        for key in ("schemes", "concepts"):
            for item in data.get(key) or []:
                if isinstance(item, dict) and item.get("id"):
                    prev = merged[key].get(item["id"], {})
                    merged[key][item["id"]] = {**prev, **item}
        entries.extend(e for e in data.get("entries") or [] if isinstance(e, dict))
    return {"schemes": list(merged["schemes"].values()), "concepts": list(merged["concepts"].values()),
            "entries": entries}


def _load_knowledge(entries: List[Dict[str, Any]]) -> int:
    if not entries:
        return 0
    try:
        from app.catalog import store
        from app.knowledge import reference
    except Exception as exc:  # noqa: BLE001
        logger.debug("knowledge seed skipped: %s", exc)
        return 0
    known = store.known_ids(e.get("concept") for e in entries)
    n = 0
    for e in entries:
        if e.get("concept") not in known or not e.get("title"):
            continue
        try:
            reference.upsert_entry(e["concept"], e["title"], e.get("body") or "", kind=e.get("kind") or "definition",
                                   tags=e.get("tags") or [], source="seed", as_of=e.get("as_of"))
            n += 1
        except Exception as exc:  # noqa: BLE001
            logger.debug("knowledge entry %s skipped: %s", e.get("title"), exc)
    return n


def load_seed(path: Optional[Path] = None) -> Dict[str, int]:
    out = {"schemes_added": 0, "concepts_added": 0, "concepts_updated": 0, "knowledge_upserted": 0, "skipped": 0}
    try:
        from app.database import SessionLocal
    except Exception:  # noqa: BLE001
        return out
    if SessionLocal is None:
        return out
    data = _read_seed_files(path)
    db = SessionLocal()
    try:
        for s in data["schemes"]:
            row = db.get(ConceptScheme, s["id"])
            if row is None:
                db.add(ConceptScheme(id=s["id"], label=s.get("label") or s["id"], description=s.get("description") or ""))
                out["schemes_added"] += 1
            else:
                row.label = s.get("label") or row.label
                if s.get("description") is not None:
                    row.description = s["description"]
        db.flush()
        schemes = {r[0] for r in db.query(ConceptScheme.id).all()}
        for c in data["concepts"]:
            scheme = c.get("scheme")
            if scheme not in schemes:
                out["skipped"] += 1
                continue
            row = db.get(Concept, c["id"])
            if row is None:
                db.add(Concept(id=c["id"], scheme_id=scheme, parent_id=c.get("parent"), label=c.get("label") or c["id"],
                               definition=c.get("definition") or "", synonyms=list(c.get("synonyms") or [])))
                out["concepts_added"] += 1
                continue
            row.label = c.get("label") or row.label
            if c.get("definition") is not None:
                row.definition = c["definition"]
            if c.get("synonyms") is not None:
                row.synonyms = list(c["synonyms"])
            if "parent" in c:
                row.parent_id = c["parent"]
            out["concepts_updated"] += 1
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.error("Catalog seed failed: %s", exc)
        return out
    finally:
        db.close()
    out["knowledge_upserted"] = _load_knowledge(data["entries"])
    return out
