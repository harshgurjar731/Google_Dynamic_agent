"""One graph from concept to library to document to entity.

Mirrors the SQLite catalog taxonomy, the library domain links and the active
knowledge items into Neo4j, and builds the snapshot the UI renders at document,
library or global scope. SQLite stays the source of truth (planning must work with
Neo4j stopped); the mirror is rebuilt, never diffed, so it cannot drift. There is no
entity cap by default: the WebGL renderer scales, and a finite ``NO_LIMIT`` keeps the
driver safe. Without the mentioned_in edges the graph renders as two disconnected
islands. Failures are logged, never raised.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional

from app.rag import graph_store

logger = logging.getLogger(__name__)

NO_LIMIT = 2_000_000


def _unavailable() -> Dict[str, Any]:
    return {"synced": False, "reason": graph_store.status().get("reason") or "the knowledge graph is unavailable"}


def sync_taxonomy(limit_concepts: int = 2000) -> Dict[str, Any]:
    if not graph_store.available():
        return _unavailable()
    try:
        from app.catalog import store as cstore
        from app.rag import library_domain, store

        concepts = cstore.list_concepts()[:limit_concepts]
        rows = [{"id": c["id"], "label": c["label"], "scheme_id": c["scheme_id"], "level": c.get("level") or 0,
                 "definition": (c.get("definition") or "")[:300], "parent_id": c.get("parent_id")} for c in concepts]
        graph_store._run("MATCH (c:Concept) DETACH DELETE c")
        graph_store._run("UNWIND $rows AS r MERGE (c:Concept {id: r.id}) "
                         "SET c.label = r.label, c.scheme_id = r.scheme_id, c.level = r.level, "
                         "c.definition = r.definition", rows=rows)
        graph_store._run("UNWIND $rows AS r WITH r WHERE r.parent_id IS NOT NULL "
                         "MATCH (c:Concept {id: r.id}), (p:Concept {id: r.parent_id}) MERGE (p)-[:BROADER]->(c)",
                         rows=rows)
        ids = [c["id"] for c in concepts]
        lib_rows = []
        libraries = {d["library_id"] for d in store.list_documents(limit=NO_LIMIT)}
        libraries |= {r["id"] for r in graph_store._run("MATCH (l:Library) RETURN l.id AS id") if r.get("id")}
        for lib, doms in library_domain.domains_for_many(libraries).items():
            lib_rows += [{"lib": lib, "concept": d} for d in doms if d in ids]
        graph_store._run("MATCH (:Library)-[r:SERVES_DOMAIN]->() DELETE r")
        if lib_rows:
            graph_store._run("UNWIND $rows AS r MATCH (l:Library {id: r.lib}), (c:Concept {id: r.concept}) "
                             "MERGE (l)-[:SERVES_DOMAIN]->(c)", rows=lib_rows)
        knowledge = sync_knowledge()
        return {"synced": True, "concepts": len(rows), "library_links": len(lib_rows),
                "process_links": knowledge.get("process_links", 0), "knowledge_items": knowledge.get("items", 0)}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Taxonomy sync failed: %s", exc)
        return {"synced": False, "reason": str(exc)}


def sync_knowledge() -> Dict[str, Any]:
    if not graph_store.available():
        return _unavailable()
    try:
        from app.catalog import store as cstore
        from app.catalog.vocab import ConceptLinkPredicate
        from app.knowledge import store as kstore
        from app.rag import store as rstore

        links = [{"source": l["source"], "target": l["target"]} for l in cstore.all_links()
                 if l["predicate"] == ConceptLinkPredicate.PART_OF_DOMAIN.value]
        graph_store._run("MATCH (:Concept)-[r:PART_OF_DOMAIN]->(:Concept) DELETE r")
        if links:
            graph_store._run("UNWIND $rows AS r MATCH (a:Concept {id: r.source}), (b:Concept {id: r.target}) "
                             "MERGE (a)-[:PART_OF_DOMAIN]->(b)", rows=links)
        graph_store._run("MATCH (k:KnowledgeItem) DETACH DELETE k")
        items = kstore.list_items(status="active", limit=NO_LIMIT)
        by_provider = {(d["library_id"], d["provider_doc_id"]): d["id"] for d in rstore.list_documents(limit=NO_LIMIT)}
        sources: Dict[int, Optional[Dict[str, Any]]] = {}
        rows = []
        for it in items:
            ref = it.get("source_ref") if isinstance(it.get("source_ref"), dict) else {}
            lib, doc = ref.get("library_id"), ref.get("document_id")
            sid = it.get("source_id")
            if (not lib or not doc) and sid:
                if sid not in sources:
                    sources[sid] = kstore.get_source(sid)
                src = sources[sid] or {}
                lib, doc = lib or src.get("library_id"), doc or src.get("document_id")
            rag_doc = by_provider.get((lib, doc)) if lib and doc else None
            rows.append({"id": f"k{it['id']}", "title": it.get("title") or "", "kind": it.get("kind"),
                         "category": it.get("category"), "concept_id": it.get("concept_id"),
                         "doc": str(rag_doc) if rag_doc is not None else None})
        if rows:
            graph_store._run("UNWIND $rows AS r MERGE (k:KnowledgeItem {id: r.id}) "
                             "SET k.title = r.title, k.kind = r.kind, k.category = r.category "
                             "WITH k, r OPTIONAL MATCH (c:Concept {id: r.concept_id}) "
                             "FOREACH (_ IN CASE WHEN c IS NULL THEN [] ELSE [1] END | MERGE (k)-[:ABOUT]->(c)) "
                             "WITH k, r OPTIONAL MATCH (d:Document {id: r.doc}) "
                             "FOREACH (_ IN CASE WHEN d IS NULL THEN [] ELSE [1] END | MERGE (k)-[:DERIVED_FROM]->(d))",
                             rows=rows)
        return {"synced": True, "process_links": len(links), "items": len(rows)}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Knowledge sync failed: %s", exc)
        return {"synced": False, "reason": str(exc)}


def link_library(library_id: str, concept_ids: Iterable[str]) -> bool:
    if not graph_store.available():
        return False
    try:
        graph_store._run("MATCH (l:Library {id: $lib})-[r:SERVES_DOMAIN]->() DELETE r", lib=library_id)
        ids = [c for c in concept_ids or [] if c]
        if ids:
            graph_store._run("MERGE (l:Library {id: $lib}) WITH l UNWIND $ids AS cid "
                             "MATCH (c:Concept {id: cid}) MERGE (l)-[:SERVES_DOMAIN]->(c)", lib=library_id, ids=ids)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Library domain link failed: %s", exc)
        return False


def snapshot(library_id: Optional[str] = None, document_id: Any = None, entity_limit: int = NO_LIMIT,
             include_documents: bool = True) -> Dict[str, Any]:
    scope = "document" if document_id is not None else "library" if library_id else "global"
    base = {"available": False, "nodes": [], "edges": [], "truncated": False, "counts": {},
            "library_id": library_id, "document_id": document_id, "scope": scope}
    if not graph_store.available():
        return base
    try:
        doc = str(document_id) if document_id is not None else None
        if doc and not library_id:
            rows = graph_store._run("MATCH (d:Document {id: $doc}) RETURN d.library_id AS lib", doc=doc)
            library_id = rows[0]["lib"] if rows else None
        concept_ids: Optional[List[str]] = None
        if library_id:
            from app.catalog import store as cstore
            from app.rag import library_domain

            concept_ids = []
            for d in library_domain.domains_for(library_id):
                for a in cstore.ancestors(d):
                    if a not in concept_ids:
                        concept_ids.append(a)
        nodes: Dict[str, Dict[str, Any]] = {}
        edges: List[Dict[str, Any]] = []

        def add(nid: str, kind: str, label: Any, typ: Any = None, **extra: Any) -> None:
            nodes.setdefault(nid, {"id": nid, "kind": kind, "label": label, "type": typ, "degree": 0, **extra})

        for r in graph_store._run("MATCH (c:Concept) WHERE $ids IS NULL OR c.id IN $ids "
                                  "RETURN c.id AS id, c.label AS label, c.scheme_id AS scheme", ids=concept_ids):
            add(f"concept::{r['id']}", "concept", r["label"], r["scheme"])
        for r in graph_store._run("MATCH (p:Concept)-[:BROADER]->(c:Concept) "
                                  "WHERE $ids IS NULL OR (p.id IN $ids AND c.id IN $ids) "
                                  "RETURN p.id AS p, c.id AS c", ids=concept_ids):
            edges.append({"source": f"concept::{r['p']}", "target": f"concept::{r['c']}", "kind": "broader"})
        for r in graph_store._run("MATCH (l:Library) WHERE $lib IS NULL OR l.id = $lib "
                                  "OPTIONAL MATCH (l)-[:SERVES_DOMAIN]->(c:Concept) "
                                  "RETURN l.id AS id, l.name AS name, collect(c.id) AS concepts", lib=library_id):
            add(f"library::{r['id']}", "library", r["name"] or r["id"], "Library")
            for c in r["concepts"] or []:
                edges.append({"source": f"library::{r['id']}", "target": f"concept::{c}", "kind": "serves_domain"})
        if include_documents:
            for r in graph_store._run("MATCH (d:Document)-[:IN_LIBRARY]->(l:Library) "
                                      "WHERE ($lib IS NULL OR l.id = $lib) AND ($doc IS NULL OR d.id = $doc) "
                                      "RETURN d.id AS id, d.filename AS filename, l.id AS lib",
                                      lib=library_id, doc=doc):
                add(f"document::{r['id']}", "document", r["filename"] or r["id"], "Document")
                edges.append({"source": f"document::{r['id']}", "target": f"library::{r['lib']}",
                              "kind": "in_library"})
        limit = max(1, int(entity_limit))
        ents = graph_store._run(
            "MATCH (e:Entity) WHERE ($lib IS NULL OR e.library_id = $lib) "
            "AND ($doc IS NULL OR (e)-[:MENTIONED_IN]->(:Document {id: $doc})) "
            "WITH e, COUNT { (e)-[:REL]-() } AS degree ORDER BY degree DESC LIMIT $limit "
            "RETURN e.library_id AS lib, e.normalized AS norm, e.type AS type, e.name AS name, "
            "e.description AS description, degree", lib=library_id, doc=doc, limit=limit + 1)
        truncated = len(ents) > limit
        for r in ents[:limit]:
            add(f"entity::{r['lib']}::{r['norm']}::{r['type']}", "entity", r["name"], r["type"],
                description=r["description"])
        for r in graph_store._run(
                "MATCH (a:Entity)-[x:REL]->(b:Entity) WHERE ($lib IS NULL OR a.library_id = $lib) "
                "AND ($doc IS NULL OR x.doc_id = $doc) RETURN a.library_id AS lib, a.normalized AS an, a.type AS at, "
                "b.normalized AS bn, b.type AS bt, x.predicate AS predicate, x.evidence AS evidence, "
                "x.confidence AS confidence LIMIT $limit", lib=library_id, doc=doc, limit=min(limit * 6, NO_LIMIT)):
            edges.append({"source": f"entity::{r['lib']}::{r['an']}::{r['at']}",
                          "target": f"entity::{r['lib']}::{r['bn']}::{r['bt']}", "kind": "rel",
                          "predicate": r["predicate"], "evidence": r["evidence"], "confidence": r["confidence"]})
        if include_documents:
            for r in graph_store._run(
                    "MATCH (e:Entity)-[:MENTIONED_IN]->(d:Document) WHERE ($lib IS NULL OR e.library_id = $lib) "
                    "AND ($doc IS NULL OR d.id = $doc) RETURN DISTINCT e.library_id AS lib, e.normalized AS norm, "
                    "e.type AS type, d.id AS doc LIMIT $limit", lib=library_id, doc=doc,
                    limit=min(limit * 4, NO_LIMIT)):
                edges.append({"source": f"entity::{r['lib']}::{r['norm']}::{r['type']}",
                              "target": f"document::{r['doc']}", "kind": "mentioned_in"})
        edges = [e for e in edges if e["source"] in nodes and e["target"] in nodes]
        for e in edges:
            nodes[e["source"]]["degree"] += 1
            nodes[e["target"]]["degree"] += 1
        counts: Dict[str, int] = {}
        for n in nodes.values():
            counts[n["kind"]] = counts.get(n["kind"], 0) + 1
        counts["edges"] = len(edges)
        return {**base, "available": True, "nodes": list(nodes.values()), "edges": edges, "truncated": truncated,
                "counts": counts, "library_id": library_id}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Graph snapshot failed: %s", exc)
        return {**base, "available": True, "reason": str(exc)}
