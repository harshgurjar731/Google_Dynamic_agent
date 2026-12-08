"""The Neo4j knowledge graph over Bolt.

Graph model::

    (:Library {id, name})
    (:Document {id, library_id, filename})-[:IN_LIBRARY]->(:Library)
    (:Entity {library_id, name, normalized, type, description, aliases, aliases_text, confidence, source})
    (:Entity)-[:REL {predicate, evidence, doc_id, confidence, source}]->(:Entity)
    (:Entity)-[:MENTIONED_IN {quote, chunk_index}]->(:Document)

There is one REL type with the verb as a property: predicates come from an LLM, so
the set is open, and ``[:REL*1..2]`` stays one static query. Entity identity is
scoped to the library ("Apollo" the project and "Apollo" the supplier must not merge).
A connection failure is cached for 30 s so every RAG query does not pay a 5 s TCP
timeout. Calls are synchronous Bolt sessions; callers offload them to threads.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.config import settings

logger = logging.getLogger(__name__)

RETRY_AFTER_SECONDS = 30

_driver: Any = None
_failure: Optional[Tuple[str, float]] = None
_lock = threading.Lock()

_WRITE_KEYWORDS = re.compile(r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD\s+CSV|FOREACH)\b|\bCALL\s*\{",
                             re.IGNORECASE)

_CONSTRAINTS = (
    "CREATE CONSTRAINT library_id IF NOT EXISTS FOR (l:Library) REQUIRE l.id IS UNIQUE",
    "CREATE CONSTRAINT document_id IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE",
    "CREATE CONSTRAINT entity_identity IF NOT EXISTS FOR (e:Entity) REQUIRE (e.library_id, e.normalized, e.type) "
    "IS UNIQUE",
)
_FULLTEXT = ("CREATE FULLTEXT INDEX entitySearch IF NOT EXISTS FOR (e:Entity) "
             "ON EACH [e.name, e.aliases_text, e.description]")

_LUCENE_SPECIAL = re.compile(r'[+\-&|!(){}\[\]^"~*?:\\/]')
_QUERY_STOPWORDS = {
    "the", "and", "for", "are", "was", "were", "what", "which", "who", "whom", "whose", "when", "where", "why",
    "how", "does", "did", "with", "from", "that", "this", "these", "those", "about", "into", "onto", "any", "all",
    "has", "have", "had", "can", "could", "should", "would", "will", "shall", "may", "might", "must", "our", "their",
    "his", "her", "its", "you", "your", "they", "them", "there", "here", "than", "then", "also", "not", "but", "between",
    "tell", "show", "list", "give", "find", "please", "much", "many", "more", "most", "some", "such", "each", "other",
}


# --------------------------------------------------------------------------- driver
def _get_driver() -> Any:
    global _driver, _failure
    with _lock:
        if _driver is not None:
            return _driver
        if _failure and time.monotonic() - _failure[1] < RETRY_AFTER_SECONDS:
            return None
        try:
            from neo4j import GraphDatabase
        except ImportError:
            _failure = ("the neo4j driver is not installed (pip install -r requirements.txt)", time.monotonic())
            return None
        uri = settings.NEO4J_URI
        try:
            drv = GraphDatabase.driver(uri, auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
                                       connection_timeout=5.0, max_connection_lifetime=600)
            drv.verify_connectivity()
        except Exception as exc:  # noqa: BLE001
            _failure = (f"{uri} is unreachable ({exc})", time.monotonic())
            logger.warning("Neo4j unavailable: %s", _failure[0])
            return None
        _driver, _failure = drv, None
        return _driver


def reset_connection() -> None:
    global _failure
    with _lock:
        _failure = None


def close() -> None:
    global _driver
    with _lock:
        if _driver is not None:
            try:
                _driver.close()
            except Exception:  # noqa: BLE001
                pass
        _driver = None


def reset() -> Dict[str, Any]:
    """Reconnect with the current settings."""
    close()
    reset_connection()
    return status()


def available() -> bool:
    return _get_driver() is not None


def status() -> Dict[str, Any]:
    ok = available()
    return {"available": ok, "uri": settings.NEO4J_URI, "database": settings.NEO4J_DATABASE,
            "reason": None if ok else (_failure[0] if _failure else "unavailable")}


def _database() -> Optional[str]:
    return settings.NEO4J_DATABASE or None


def _run(query: str, **params: Any) -> List[Dict[str, Any]]:
    drv = _get_driver()
    if drv is None:
        return []
    try:
        with drv.session(database=_database()) as session:
            return [r.data() for r in session.run(query, **params)]
    except Exception as exc:  # noqa: BLE001
        logger.warning("Cypher failed: %s", exc)
        raise


def _write(query: str, **params: Any) -> List[Dict[str, Any]]:
    if _get_driver() is None:
        raise RuntimeError(f"The knowledge graph is unavailable: {status()['reason']}")
    return _run(query, **params)


# --------------------------------------------------------------------------- ad-hoc reads (Query tab)
def _node_out(n: Any) -> Dict[str, Any]:
    eid = getattr(n, "element_id", None) or str(getattr(n, "id", ""))
    return {"id": f"n{eid}", "element_id": eid, "labels": sorted(getattr(n, "labels", []) or []), "props": dict(n)}


def _rel_out(r: Any) -> Dict[str, Any]:
    eid = getattr(r, "element_id", None) or str(getattr(r, "id", ""))
    start = getattr(r, "start_node", None)
    end = getattr(r, "end_node", None)
    return {"id": f"r{eid}", "element_id": eid, "type": getattr(r, "type", "REL"),
            "source": f"n{getattr(start, 'element_id', '')}", "target": f"n{getattr(end, 'element_id', '')}",
            "props": dict(r)}


def _plain_value(v: Any, nodes: Dict[str, Any], edges: Dict[str, Any]) -> Any:
    try:
        from neo4j.graph import Node, Path, Relationship
    except ImportError:  # pragma: no cover
        return v
    if isinstance(v, Node):
        out = _node_out(v)
        nodes[out["id"]] = out
        return {"node": out["id"], **out["props"]}
    if isinstance(v, Relationship):
        for n in (v.start_node, v.end_node):
            if n is not None:
                o = _node_out(n)
                nodes.setdefault(o["id"], o)
        out = _rel_out(v)
        edges[out["id"]] = out
        return {"relationship": out["id"], "type": out["type"], **out["props"]}
    if isinstance(v, Path):
        for n in v.nodes:
            o = _node_out(n)
            nodes.setdefault(o["id"], o)
        for r in v.relationships:
            o = _rel_out(r)
            edges.setdefault(o["id"], o)
        return {"path": [_node_out(n)["id"] for n in v.nodes]}
    if isinstance(v, list):
        return [_plain_value(x, nodes, edges) for x in v]
    if isinstance(v, dict):
        return {k: _plain_value(x, nodes, edges) for k, x in v.items()}
    return v


def run_cypher(query: str, params: Optional[Dict[str, Any]] = None, limit: int = 200) -> Dict[str, Any]:
    if _WRITE_KEYWORDS.search(query or ""):
        raise ValueError("Only read queries are allowed here — remove CREATE, MERGE, DELETE, SET, REMOVE, DROP, "
                         "LOAD CSV, FOREACH and CALL { … }.")
    drv = _get_driver()
    if drv is None:
        raise RuntimeError(f"The knowledge graph is unavailable: {status()['reason']}")
    limit = max(1, int(limit))

    def work(tx: Any) -> Tuple[List[str], List[Any], bool]:
        result = tx.run(query, **(params or {}))
        keys = list(result.keys())
        rows, truncated = [], False
        for rec in result:
            if len(rows) >= limit:
                truncated = True
                break
            rows.append(rec)
        return keys, [[rec.get(k) for k in keys] for rec in rows], truncated

    with drv.session(database=_database()) as session:
        columns, raw_rows, truncated = session.execute_read(work)
    nodes: Dict[str, Any] = {}
    edges: Dict[str, Any] = {}
    rows = [dict(zip(columns, [_plain_value(v, nodes, edges) for v in r])) for r in raw_rows]
    counts: Dict[str, int] = {}
    for n in nodes.values():
        for label in n["labels"] or ["(none)"]:
            counts[label] = counts.get(label, 0) + 1
    return {"nodes": list(nodes.values()), "edges": [e for e in edges.values()
                                                     if e["source"] in nodes and e["target"] in nodes],
            "rows": rows, "columns": columns, "row_count": len(rows), "counts": counts, "truncated": truncated}


# --------------------------------------------------------------------------- schema
def ensure_constraints() -> bool:
    if not available():
        return False
    try:
        for q in _CONSTRAINTS:
            _run(q)
        _run(_FULLTEXT)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Neo4j constraints not ensured: %s", exc)
        return False


# --------------------------------------------------------------------------- writes
_COMMIT_ENTITIES = """
UNWIND $entities AS e
MERGE (n:Entity {library_id: $library_id, normalized: e.normalized, type: e.type})
ON CREATE SET n.name = e.name, n.description = coalesce(e.description, ''), n.aliases = coalesce(e.aliases, []),
              n.confidence = coalesce(e.confidence, 0.7), n.source = coalesce(e.source, 'llm')
ON MATCH SET n.name = CASE WHEN size(e.name) > size(coalesce(n.name, '')) THEN e.name ELSE n.name END,
             n.description = CASE WHEN coalesce(e.description, '') <> '' THEN e.description ELSE n.description END,
             n.aliases = reduce(acc = coalesce(n.aliases, []), a IN coalesce(e.aliases, []) |
                                CASE WHEN a IN acc THEN acc ELSE acc + a END),
             n.confidence = CASE WHEN coalesce(e.confidence, 0) > coalesce(n.confidence, 0)
                                 THEN e.confidence ELSE n.confidence END
SET n.aliases_text = reduce(s = '', a IN coalesce(n.aliases, []) | s + ' ' + a)
WITH n, e
MATCH (d:Document {id: $document_id})
UNWIND coalesce(e.mentions, []) AS m
MERGE (n)-[r:MENTIONED_IN {chunk_index: coalesce(m.chunk_index, 0)}]->(d)
SET r.quote = coalesce(m.quote, '')
"""

_COMMIT_RELATIONS = """
UNWIND $relations AS r
MATCH (s:Entity {library_id: $library_id, normalized: r.source_normalized, type: r.source_type})
MATCH (t:Entity {library_id: $library_id, normalized: r.target_normalized, type: r.target_type})
MERGE (s)-[x:REL {predicate: r.predicate, doc_id: $document_id}]->(t)
SET x.evidence = coalesce(r.evidence, ''), x.confidence = coalesce(r.confidence, 0.7),
    x.source = coalesce(r.source_kind, 'llm')
"""

_DELETE_ORPHANS = """
MATCH (e:Entity {library_id: $library_id})
WHERE NOT (e)-[:MENTIONED_IN]->() AND NOT (e)-[:REL]-()
WITH collect(e) AS orphans
FOREACH (o IN orphans | DETACH DELETE o)
RETURN size(orphans) AS removed
"""


def _orphans(library_id: str) -> int:
    rows = _run(_DELETE_ORPHANS, library_id=library_id)
    return int(rows[0]["removed"]) if rows else 0


def commit_document(library_id: str, library_name: str, document_id: Any, filename: str,
                    entities: Sequence[Dict[str, Any]], relations: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    doc_id = str(document_id)
    _write("MERGE (l:Library {id: $lib}) SET l.name = $name "
           "MERGE (d:Document {id: $doc}) SET d.library_id = $lib, d.filename = $filename "
           "MERGE (d)-[:IN_LIBRARY]->(l)", lib=library_id, name=library_name or library_id, doc=doc_id,
           filename=filename or "")
    _run("MATCH (:Entity)-[m:MENTIONED_IN]->(:Document {id: $doc}) DELETE m", doc=doc_id)
    _run("MATCH (:Entity {library_id: $lib})-[r:REL {doc_id: $doc}]->() DELETE r", lib=library_id, doc=doc_id)
    if entities:
        _run(_COMMIT_ENTITIES, entities=list(entities), library_id=library_id, document_id=doc_id)
    if relations:
        _run(_COMMIT_RELATIONS, relations=list(relations), library_id=library_id, document_id=doc_id)
    removed = _orphans(library_id)
    counts = _run("MATCH (e:Entity {library_id: $lib})-[m:MENTIONED_IN]->(:Document {id: $doc}) "
                  "WITH count(DISTINCT e) AS entities "
                  "OPTIONAL MATCH (:Entity {library_id: $lib})-[r:REL {doc_id: $doc}]->() "
                  "RETURN entities, count(r) AS relations", lib=library_id, doc=doc_id)
    c = counts[0] if counts else {"entities": 0, "relations": 0}
    return {"entities": int(c.get("entities") or 0), "relations": int(c.get("relations") or 0),
            "orphans_removed": removed}


def delete_document_graph(document_id: Any, library_id: Optional[str] = None) -> Dict[str, Any]:
    if not available():
        return {"available": False}
    doc = str(document_id)
    lib = library_id
    if lib is None:
        rows = _run("MATCH (d:Document {id: $doc}) RETURN d.library_id AS lib", doc=doc)
        lib = rows[0]["lib"] if rows else None
    rels = _run("MATCH ()-[r:REL {doc_id: $doc}]->() DELETE r RETURN count(*) AS n", doc=doc)
    _run("MATCH (d:Document {id: $doc}) DETACH DELETE d", doc=doc)
    removed = _orphans(lib) if lib else 0
    return {"relations_removed": int(rels[0]["n"]) if rels else 0, "orphans_removed": removed}


def delete_library_graph(library_id: str) -> Dict[str, Any]:
    if not available():
        return {"available": False}
    rows = _run("MATCH (e:Entity {library_id: $lib}) DETACH DELETE e RETURN count(*) AS n", lib=library_id)
    _run("MATCH (d:Document {library_id: $lib}) DETACH DELETE d", lib=library_id)
    _run("MATCH (l:Library {id: $lib}) DETACH DELETE l", lib=library_id)
    return {"entities_removed": int(rows[0]["n"]) if rows else 0}


# --------------------------------------------------------------------------- stats
def stats(library_ids: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    ids = [str(i) for i in library_ids or []] or None
    out: Dict[str, Any] = {"available": available(), "libraries": {}, "entities": 0, "relations": 0, "documents": 0}
    if not out["available"]:
        return out
    try:
        ents = _run("MATCH (e:Entity) WHERE $ids IS NULL OR e.library_id IN $ids "
                    "RETURN e.library_id AS lib, count(e) AS n", ids=ids)
        rels = _run("MATCH (e:Entity)-[r:REL]->() WHERE $ids IS NULL OR e.library_id IN $ids "
                    "RETURN e.library_id AS lib, count(r) AS n", ids=ids)
        docs = _run("MATCH (d:Document) WHERE $ids IS NULL OR d.library_id IN $ids "
                    "RETURN d.library_id AS lib, count(d) AS n", ids=ids)
    except Exception:  # noqa: BLE001
        return out
    for key, rows in (("entities", ents), ("relations", rels), ("documents", docs)):
        for r in rows:
            lib = out["libraries"].setdefault(r["lib"], {"entities": 0, "relations": 0, "documents": 0})
            lib[key] = int(r["n"])
            out[key] += int(r["n"])
    return out


def has_coverage(library_ids: Optional[Iterable[str]] = None) -> bool:
    return stats(library_ids).get("entities", 0) > 0


# --------------------------------------------------------------------------- retrieval
def _lucene_query(text: str, extra_terms: Optional[Iterable[str]] = None) -> str:
    words: List[str] = []
    for chunk in [text or ""] + list(extra_terms or []):
        for w in _LUCENE_SPECIAL.sub(" ", str(chunk)).lower().split():
            if len(w) > 2 and w not in _QUERY_STOPWORDS and w not in ("and", "or", "not") and w not in words:
                words.append(w)
    words = words[:24]
    return " OR ".join(f"{w}~1" if len(w) >= 6 else w for w in words)


def match_entities(query: str, library_ids: Optional[Iterable[str]] = None, hints: Optional[Iterable[str]] = None,
                   limit: int = 8) -> List[Dict[str, Any]]:
    q = _lucene_query(query, hints)
    if not q or not available():
        return []
    ids = [str(i) for i in library_ids or []] or None
    try:
        return _run("CALL db.index.fulltext.queryNodes('entitySearch', $q, {limit: $fetch}) YIELD node, score "
                    "WHERE $ids IS NULL OR node.library_id IN $ids "
                    "RETURN node.library_id AS library_id, node.name AS name, node.normalized AS normalized, "
                    "node.type AS type, node.description AS description, node.aliases AS aliases, "
                    "node.confidence AS confidence, score ORDER BY score DESC LIMIT $limit",
                    q=q, fetch=max(limit * 10, 50), ids=ids, limit=int(limit))
    except Exception:  # noqa: BLE001
        return []


def _seed_params(seeds: Iterable[Any]) -> List[Dict[str, str]]:
    out = []
    for s in seeds or []:
        if isinstance(s, dict):
            out.append({"library_id": s.get("library_id"), "normalized": s.get("normalized"), "type": s.get("type")})
        else:
            lib, norm, typ = s
            out.append({"library_id": lib, "normalized": norm, "type": typ})
    return out


def neighborhood(seeds: Iterable[Any], hops: int = 2, limit: int = 40,
                 min_confidence: float = 0.0) -> List[Dict[str, Any]]:
    seed_list = _seed_params(seeds)
    if not seed_list or not available():
        return []
    depth = max(1, min(3, int(hops)))
    query = (
        "UNWIND $seeds AS s "
        "MATCH (seed:Entity {library_id: s.library_id, normalized: s.normalized, type: s.type}) "
        f"MATCH p = (seed)-[:REL*1..{depth}]-(:Entity) "
        "UNWIND range(0, length(p) - 1) AS i "
        "WITH relationships(p)[i] AS r, i + 1 AS hop "
        "WITH r, min(hop) AS hops "
        "WHERE coalesce(r.confidence, 0.7) >= $min_conf "
        "WITH r, hops, startNode(r) AS a, endNode(r) AS b "
        "OPTIONAL MATCH (d:Document {id: r.doc_id}) "
        "RETURN a.name AS source, a.normalized AS source_normalized, a.type AS source_type, r.predicate AS predicate, "
        "b.name AS target, b.normalized AS target_normalized, b.type AS target_type, r.evidence AS evidence, "
        "r.confidence AS confidence, r.doc_id AS doc_id, d.filename AS filename, a.library_id AS library_id, hops "
        "ORDER BY hops ASC, confidence DESC LIMIT $limit")
    try:
        return _run(query, seeds=seed_list, min_conf=float(min_confidence), limit=int(limit))
    except Exception:  # noqa: BLE001
        return []


def entity_context(seeds: Iterable[Any], limit: int = 24) -> List[Dict[str, Any]]:
    seed_list = _seed_params(seeds)
    if not seed_list or not available():
        return []
    try:
        return _run("UNWIND $seeds AS s "
                    "MATCH (e:Entity {library_id: s.library_id, normalized: s.normalized, type: s.type})"
                    "-[m:MENTIONED_IN]->(d:Document) WHERE coalesce(m.quote, '') <> '' "
                    "RETURN e.name AS entity, e.type AS type, m.quote AS quote, m.chunk_index AS chunk_index, "
                    "d.id AS doc_id, d.filename AS filename LIMIT $limit", seeds=seed_list, limit=int(limit))
    except Exception:  # noqa: BLE001
        return []


def snapshot(library_id: Optional[str] = None, document_id: Any = None, limit: int = 500) -> Dict[str, Any]:
    """The legacy entity-only view at document, library or all scope."""
    if not available():
        return {"nodes": [], "edges": [], "truncated": False, "available": False}
    try:
        if document_id is not None:
            ents = _run("MATCH (e:Entity)-[:MENTIONED_IN]->(:Document {id: $doc}) RETURN DISTINCT e",
                        doc=str(document_id))
        elif library_id:
            ents = _run("MATCH (e:Entity {library_id: $lib}) RETURN e", lib=library_id)
        else:
            ents = _run("MATCH (e:Entity) RETURN e")
        rels = _run("MATCH (a:Entity)-[r:REL]->(b:Entity) "
                    "WHERE ($doc IS NULL OR r.doc_id = $doc) AND ($lib IS NULL OR a.library_id = $lib) "
                    "RETURN a.library_id AS lib, a.normalized AS an, a.type AS at, b.normalized AS bn, b.type AS bt, "
                    "r.predicate AS predicate, r.evidence AS evidence, r.confidence AS confidence, r.doc_id AS doc_id",
                    doc=str(document_id) if document_id is not None else None, lib=library_id)
    except Exception:  # noqa: BLE001
        return {"nodes": [], "edges": [], "truncated": False, "available": True}
    nodes: Dict[str, Dict[str, Any]] = {}
    for row in ents:
        e = row["e"]
        nid = f"{e.get('library_id')}::{e.get('normalized')}::{e.get('type')}"
        nodes[nid] = {"id": nid, "name": e.get("name"), "type": e.get("type"), "library_id": e.get("library_id"),
                      "description": e.get("description"), "aliases": e.get("aliases") or [],
                      "confidence": e.get("confidence")}
    edges = []
    for r in rels:
        s, t = f"{r['lib']}::{r['an']}::{r['at']}", f"{r['lib']}::{r['bn']}::{r['bt']}"
        if s in nodes and t in nodes:
            edges.append({"source": s, "target": t, "predicate": r["predicate"], "evidence": r["evidence"],
                          "confidence": r["confidence"], "doc_id": r["doc_id"]})
    truncated = len(nodes) > limit
    if truncated:
        degree: Dict[str, int] = {n: 0 for n in nodes}
        for e in edges:
            degree[e["source"]] += 1
            degree[e["target"]] += 1
        keep = set(sorted(nodes, key=lambda n: -degree[n])[:limit])
        nodes = {k: v for k, v in nodes.items() if k in keep}
        edges = [e for e in edges if e["source"] in keep and e["target"] in keep]
    return {"nodes": list(nodes.values()), "edges": edges, "truncated": truncated, "available": True}
