"""Carries an agent's knowledge into a deployment package, and back out in the deployed worker.

On the platform it exports the agents' libraries' Neo4j subgraph and the reference
tables; in the deployed worker's bootstrap it imports them into the package's own
Neo4j and database, re-keying agent annotations to the deployed agent ids. It does the
same for rules and rule selections. Library ids are not re-keyed: the deployed agents
are created with the same ``document_library`` tool definitions, so the graph scope
lines up. The import is idempotent (graph skipped on a matching hash; rows upserted by
primary key). ``INSERT OR REPLACE`` is SQLite syntax, so the target must be SQLite.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

_TABLES = ("ontology_schemes", "ontology_concepts", "ontology_annotations", "industry_knowledge")
_LIBRARY_TABLES = ("rag_library_ontology", "rag_documents")
_RULE_TABLES = ("rule_categories", "rules")
_BATCH = 500


class KnowledgeExportError(RuntimeError):
    """The knowledge graph could not be packaged."""


def _jsonable(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    iso = getattr(v, "iso_format", None) or getattr(v, "isoformat", None)
    return iso() if callable(iso) else str(v)


# --------------------------------------------------------------------------- export
def _export_graph(library_ids: List[str]) -> Dict[str, Any]:
    from app.rag import graph_store

    if not graph_store.available():
        raise KnowledgeExportError(f"The knowledge graph is unreachable ({graph_store.status().get('reason')}), so "
                                   "the agent's graph cannot be packaged. Start Neo4j and try again.")
    ids = list(library_ids or [])
    run = graph_store._run
    return _jsonable({
        "libraries": run("MATCH (l:Library) WHERE l.id IN $ids RETURN l.id AS id, l.name AS name", ids=ids),
        "documents": run("MATCH (d:Document)-[:IN_LIBRARY]->(l:Library) WHERE l.id IN $ids "
                         "RETURN d.id AS id, d.library_id AS library_id, d.filename AS filename", ids=ids),
        "entities": run("MATCH (e:Entity) WHERE e.library_id IN $ids RETURN e.library_id AS library_id, "
                        "e.name AS name, e.normalized AS normalized, e.type AS type, e.description AS description, "
                        "e.aliases AS aliases, e.aliases_text AS aliases_text, e.confidence AS confidence, "
                        "e.source AS source", ids=ids),
        "relations": run("MATCH (a:Entity)-[r:REL]->(b:Entity) WHERE a.library_id IN $ids "
                         "RETURN a.library_id AS library_id, a.normalized AS source_normalized, a.type AS source_type, "
                         "b.normalized AS target_normalized, b.type AS target_type, r.predicate AS predicate, "
                         "r.evidence AS evidence, r.doc_id AS doc_id, r.confidence AS confidence, r.source AS source",
                         ids=ids),
        "mentions": run("MATCH (e:Entity)-[m:MENTIONED_IN]->(d:Document) WHERE e.library_id IN $ids "
                        "RETURN e.library_id AS library_id, e.normalized AS normalized, e.type AS type, "
                        "d.id AS doc_id, m.quote AS quote, m.chunk_index AS chunk_index", ids=ids),
    })


def _existing_tables(conn: Any) -> set:
    from sqlalchemy import inspect

    return set(inspect(conn).get_table_names())


def _rows(conn: Any, table: str, where: str = "", params: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    from sqlalchemy import text

    result = conn.execute(text(f'SELECT * FROM "{table}" {where}'), params or {})
    return [_jsonable(dict(r._mapping)) for r in result]


def _export_rows(library_ids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    from sqlalchemy import bindparam, text

    from app.database import engine

    out: Dict[str, List[Dict[str, Any]]] = {}
    if engine is None:
        return out
    with engine.connect() as conn:
        have = _existing_tables(conn)
        for t in _TABLES:
            if t in have:
                out[t] = _rows(conn, t)
        for t in _LIBRARY_TABLES:
            if t in have and library_ids:
                q = text(f'SELECT * FROM "{t}" WHERE library_id IN :ids').bindparams(bindparam("ids", expanding=True))
                out[t] = [_jsonable(dict(r._mapping)) for r in conn.execute(q, {"ids": list(library_ids)})]
    return out


def _hash(data: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def export_knowledge(library_ids: Iterable[str]) -> Dict[str, Any]:
    ids = [str(i) for i in library_ids or [] if i]
    data: Dict[str, Any] = {"library_ids": ids, "graph": _export_graph(ids), "tables": _export_rows(ids)}
    data["hash"] = _hash({"graph": data["graph"], "tables": data["tables"]})
    return data


def export_rules(agent_ids: Iterable[str]) -> Dict[str, Any]:
    from sqlalchemy import bindparam, text

    from app.database import engine

    ids = [str(i) for i in agent_ids or [] if i]
    out: Dict[str, Any] = {"tables": {}}
    if engine is None:
        return out
    with engine.connect() as conn:
        have = _existing_tables(conn)
        for t in _RULE_TABLES:
            if t in have:
                out["tables"][t] = _rows(conn, t)
        if "rule_assignments" in have and ids:
            q = text('SELECT * FROM "rule_assignments" WHERE agent_id IN :ids').bindparams(
                bindparam("ids", expanding=True))
            out["tables"]["rule_assignments"] = [_jsonable(dict(r._mapping)) for r in conn.execute(q, {"ids": ids})]
    return out


# --------------------------------------------------------------------------- import
def _rekey(table: str, row: Dict[str, Any], agent_ids: Dict[str, str]) -> Dict[str, Any]:
    row = dict(row)
    if table == "ontology_annotations" and row.get("subject_type") == "agent":
        row["subject_id"] = agent_ids.get(str(row.get("subject_id")), row.get("subject_id"))
    elif table == "rule_assignments":
        row["agent_id"] = agent_ids.get(str(row.get("agent_id")), row.get("agent_id"))
    elif table == "rules" and row.get("targets"):
        targets = row["targets"]
        if isinstance(targets, str):
            try:
                targets = json.loads(targets)
            except ValueError:
                targets = None
        if isinstance(targets, list):
            row["targets"] = json.dumps([agent_ids.get(str(t), t) for t in targets])
    return row


def _value(v: Any) -> Any:
    return json.dumps(v) if isinstance(v, (dict, list)) else v


def _import_rows(tables: Dict[str, List[Dict[str, Any]]], agent_ids: Dict[str, str]) -> int:
    from sqlalchemy import text

    from app.database import engine
    from app.db_setup import prepare_database

    prepare_database(seed_rules=False)
    n = 0
    with engine.begin() as conn:
        have = _existing_tables(conn)
        for table, rows in (tables or {}).items():
            if table not in have:
                continue
            for row in rows or []:
                row = _rekey(table, row, agent_ids)
                cols = list(row.keys())
                sql = (f'INSERT OR REPLACE INTO "{table}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) '
                       f'VALUES ({", ".join(":" + c for c in cols)})')
                conn.execute(text(sql), {c: _value(row[c]) for c in cols})
                n += 1
    return n


def _batches(rows: List[Dict[str, Any]]) -> Iterable[List[Dict[str, Any]]]:
    for i in range(0, len(rows), _BATCH):
        yield rows[i:i + _BATCH]


def _import_graph(graph: Dict[str, Any], digest: str, timeout: int = 180) -> str:
    from app.rag import graph_store

    deadline = time.monotonic() + timeout
    while not graph_store.available():
        if time.monotonic() > deadline:
            return f"graph skipped: Neo4j did not become available within {timeout} s"
        time.sleep(3)
        graph_store.reset_connection()
    graph_store.ensure_constraints()
    run = graph_store._run
    seed = run("MATCH (s:DeploySeed {id: 'knowledge'}) RETURN s.hash AS hash")
    if seed and seed[0].get("hash") == digest:
        return "graph already imported"
    for b in _batches(graph.get("libraries") or []):
        run("UNWIND $rows AS r MERGE (l:Library {id: r.id}) SET l.name = r.name", rows=b)
    for b in _batches(graph.get("documents") or []):
        run("UNWIND $rows AS r MERGE (d:Document {id: r.id}) SET d.library_id = r.library_id, d.filename = r.filename "
            "WITH d, r MATCH (l:Library {id: r.library_id}) MERGE (d)-[:IN_LIBRARY]->(l)", rows=b)
    for b in _batches(graph.get("entities") or []):
        run("UNWIND $rows AS r MERGE (e:Entity {library_id: r.library_id, normalized: r.normalized, type: r.type}) "
            "SET e.name = r.name, e.description = r.description, e.aliases = coalesce(r.aliases, []), "
            "e.aliases_text = r.aliases_text, e.confidence = r.confidence, e.source = r.source", rows=b)
    for b in _batches(graph.get("relations") or []):
        run("UNWIND $rows AS r "
            "MATCH (a:Entity {library_id: r.library_id, normalized: r.source_normalized, type: r.source_type}) "
            "MATCH (b:Entity {library_id: r.library_id, normalized: r.target_normalized, type: r.target_type}) "
            "MERGE (a)-[x:REL {predicate: r.predicate, doc_id: r.doc_id}]->(b) "
            "SET x.evidence = r.evidence, x.confidence = r.confidence, x.source = r.source", rows=b)
    for b in _batches(graph.get("mentions") or []):
        run("UNWIND $rows AS r "
            "MATCH (e:Entity {library_id: r.library_id, normalized: r.normalized, type: r.type}) "
            "MATCH (d:Document {id: r.doc_id}) "
            "MERGE (e)-[m:MENTIONED_IN {chunk_index: coalesce(r.chunk_index, 0)}]->(d) SET m.quote = r.quote", rows=b)
    run("MERGE (s:DeploySeed {id: 'knowledge'}) SET s.hash = $hash", hash=digest)
    return summary({"graph": graph})


def summary(data: Dict[str, Any]) -> str:
    g = (data or {}).get("graph") or {}
    libs = len(g.get("libraries") or [])
    return (f"{len(g.get('entities') or [])} entities, {len(g.get('relations') or [])} relations, "
            f"{len(g.get('documents') or [])} documents in {libs} {'library' if libs == 1 else 'libraries'}")


def import_knowledge(data: Dict[str, Any], agent_ids: Optional[Dict[str, str]] = None,
                     graph_timeout: int = 180) -> str:
    if not data:
        return ""
    n = _import_rows(data.get("tables") or {}, agent_ids or {})
    graph = _import_graph(data.get("graph") or {}, data.get("hash") or _hash(data), graph_timeout)
    return f"{n} knowledge rows; {graph}"


def import_rules(data: Dict[str, Any], agent_ids: Optional[Dict[str, str]] = None) -> str:
    tables = (data or {}).get("tables") or {}
    n = _import_rows(tables, agent_ids or {})
    rules = len(tables.get("rules") or [])
    selections = len(tables.get("rule_assignments") or [])
    return f"{rules} rules, {selections} agent selections ({n} rows)"
