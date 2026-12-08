"""Which catalog domain each document library serves (``SERVES_DOMAIN`` on ``SubjectType.LIBRARY``).

Joins libraries to the same taxonomy as agents and workflows. ``SubjectType.LIBRARY``
existed before this module but nothing wrote it. A library has no tier. A name like
"Policies 2026" says nothing, so the ontology summary is the classification context.
Classification is best effort and never blocks.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Iterable, List, Optional, Set

logger = logging.getLogger(__name__)

_tasks: Set[asyncio.Task] = set()


def _subject() -> str:
    from app.catalog.vocab import SubjectType

    return SubjectType.LIBRARY.value


def _predicate() -> str:
    from app.catalog.vocab import Predicate

    return Predicate.SERVES_DOMAIN.value


def domains_for(library_id: str) -> List[str]:
    from app.catalog import store

    return list(store.annotations_for(_subject(), str(library_id)).get(_predicate()) or [])


def domains_for_many(ids: Iterable[str]) -> Dict[str, List[str]]:
    from app.catalog import store

    many = store.annotations_for_many(_subject(), [str(i) for i in ids or []])
    return {k: list(v.get(_predicate()) or []) for k, v in many.items()}


def set_domains(library_id: str, domains: Iterable[str], source: str = "user") -> List[str]:
    from app.catalog import store

    ids = [d for d in domains or [] if d]
    store.set_annotations(_subject(), str(library_id), _predicate(), ids, source=source)
    return ids


def clear_domains(library_id: str) -> int:
    from app.catalog import store

    return store.set_annotations(_subject(), str(library_id), _predicate(), [], source="user")


def _context(library_id: str, description: str = "") -> str:
    from app.rag import library_ontology

    parts = [description or ""]
    o = library_ontology.get_approved(library_id) or library_ontology.get_draft(library_id)
    if o:
        if o.get("summary"):
            parts.append(o["summary"])
        types = [t["name"] for t in o.get("entity_types") or []]
        if types:
            parts.append("Content types: " + ", ".join(types))
    return "\n".join(p for p in parts if p)


async def classify(client: Any, library_id: str, name: str = "", description: str = "") -> List[str]:
    from app.catalog import tagging

    result = await tagging.classify(client, name or library_id, _context(library_id, description),
                                    subject_kind="document library")
    written = tagging.apply_classification(_subject(), str(library_id), result, include_tier=False)
    return list(written.get(_predicate()) or [])


def schedule_classification(client: Any, library_id: str, name: str = "", description: str = "") -> bool:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False

    async def run() -> None:
        try:
            await classify(client, library_id, name, description)
        except Exception as exc:  # noqa: BLE001
            logger.info("Library %s not classified: %s", library_id, exc)

    task = loop.create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return True


async def backfill(client: Any, limit: int = 100) -> Dict[str, int]:
    from app.services import library_service

    counts = {"checked": 0, "classified": 0, "skipped": 0, "failed": 0}
    try:
        libraries = await library_service.list_libraries()
    except Exception as exc:  # noqa: BLE001
        logger.info("Library domain backfill skipped: %s", exc)
        return counts
    have = domains_for_many([lib["id"] for lib in libraries if lib.get("id")])
    for lib in libraries[:limit]:
        counts["checked"] += 1
        if have.get(str(lib.get("id"))):
            counts["skipped"] += 1
            continue
        try:
            if await classify(client, lib["id"], lib.get("name") or "", lib.get("description") or ""):
                counts["classified"] += 1
            else:
                counts["skipped"] += 1
        except Exception as exc:  # noqa: BLE001
            counts["failed"] += 1
            logger.info("Library %s not classified: %s", lib.get("id"), exc)
    return counts


def in_scope(library_ids: Iterable[str], scope: Optional[Dict[str, Any]]) -> List[str]:
    """Unannotated libraries are kept."""
    from app.catalog.match import filter_subjects

    ids = [str(i) for i in library_ids or [] if i]
    if not scope or not scope.get("scoped"):
        return ids
    return filter_subjects(_subject(), ids, scope, predicate=_predicate())
