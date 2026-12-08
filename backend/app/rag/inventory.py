"""The document-library inventory the planners see, scoped to the goal's domain.

Each library says what it can answer: document, graph and entity counts and content
types. Unannotated libraries are kept, not hidden. The empty text is phrased as an
instruction, because an empty list invites the model to invent an id. Never fatal.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_EMPTY = "(no document libraries exist yet — do not attach one, and do not invent a library id)"


async def describe_for_prompt(scope: Optional[Dict[str, Any]] = None, limit: int = 25) -> Tuple[str, List[str]]:
    from app.rag import graph_store, library_domain, library_ontology, store
    from app.services import library_service

    try:
        libraries = await library_service.list_libraries()
    except Exception as exc:  # noqa: BLE001
        logger.info("Library inventory unavailable: %s", exc)
        return _EMPTY, []
    try:
        allowed = set(library_domain.in_scope([lib["id"] for lib in libraries if lib.get("id")], scope))
        libraries = [lib for lib in libraries if str(lib.get("id")) in allowed][:limit]
        if not libraries:
            return _EMPTY, []
        ids = [str(lib["id"]) for lib in libraries]
        counts = store.counts_by_library()
        graph = await asyncio.to_thread(graph_store.stats, ids)
        domains = library_domain.domains_for_many(ids)
        entries: List[Dict[str, Any]] = []
        for lib in libraries:
            lid = str(lib["id"])
            c = counts.get(lid, {})
            g = (graph.get("libraries") or {}).get(lid, {})
            onto = library_ontology.get_approved(lid)
            entries.append({"id": lid, "name": lib.get("name") or lid,
                            "description": (lib.get("description") or "")[:200],
                            "serves_domain": domains.get(lid, []),
                            "documents": max(int(lib.get("document_count") or 0), int(c.get("documents") or 0)),
                            "graphed_documents": int(c.get("graphed") or 0), "entities": int(g.get("entities") or 0),
                            "relations": int(g.get("relations") or 0),
                            "content_types": [t["name"] for t in (onto or {}).get("entity_types") or []]})
        return json.dumps(entries, ensure_ascii=False, indent=1), ids
    except Exception as exc:  # noqa: BLE001
        logger.info("Library inventory failed: %s", exc)
        return _EMPTY, []
