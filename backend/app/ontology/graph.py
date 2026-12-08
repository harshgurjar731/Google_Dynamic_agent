"""The one connected resource graph of the platform, built server-side.

Catalog concepts (industries, domains, processes, capabilities, data classes, tiers,
types and patterns), resources (agents, tools, connectors, workflows, libraries) with
annotation and composition edges, and optionally processes, process documents and
knowledge items. Narrowed by subtree, subject type, search and kind, to one hop
(unbounded reachability from "mortgage" returned 139 of 202 nodes). Rollups use sets,
so a resource tagged on a parent and a child counts once. Annotations to deleted
resources are dropped. Library contents are a separate graph (``rag.unified_graph``).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Iterable, List, Optional, Set

from app.catalog import store
from app.catalog.vocab import Predicate

logger = logging.getLogger(__name__)

COMPOSITION_KINDS = ("uses_agent", "uses_tool", "uses_connector")
_EDGE_LABELS = {
    Predicate.SERVES_DOMAIN.value: "serves",
    Predicate.HAS_TIER.value: "tier",
    Predicate.REQUIRES_CAPABILITY.value: "requires",
    Predicate.PROVIDES_CAPABILITY.value: "provides",
    Predicate.HANDLES_DATA_CLASS.value: "handles",
    Predicate.EGRESSES_TO.value: "egresses",
    Predicate.IMPLEMENTS_PROCESS.value: "implements",
    Predicate.HAS_AGENT_TYPE.value: "type",
    Predicate.HAS_PATTERN.value: "pattern",
}
PROCESS_KINDS = ("process", "subprocess", "process_document")
KNOWLEDGE_KINDS = ("knowledge",)
NODE_KINDS = ("industry", "domain", "subdomain", "process", "subprocess", "capability", "data_class", "agent_tier",
              "agent_type", "agent_pattern", "concept", "agent", "tool", "connector", "workflow", "library",
              "process_document", "knowledge")
_SUBJECT_TYPES = ("agent", "tool", "connector", "workflow", "library")


def _node(node_id: str, kind: str, label: str, **extra: Any) -> Dict[str, Any]:
    return {"id": node_id, "kind": kind, "label": label or node_id, **{k: v for k, v in extra.items() if v is not None}}


def _concept_kind(concept: Dict[str, Any]) -> str:
    scheme = concept.get("scheme_id")
    if scheme in ("domain", "process"):
        return concept.get("level_name") or scheme
    if scheme in ("capability", "data_class", "agent_tier", "agent_type", "agent_pattern"):
        return scheme
    return "concept"


# --------------------------------------------------------------------------- inventory
def _items(out: Any) -> List[Dict[str, Any]]:
    if isinstance(out, dict):
        for key in ("agents", "items", "data", "connectors"):
            if isinstance(out.get(key), list):
                return out[key]
        return []
    return list(out or [])


async def _fetch_inventory(client: Any) -> Dict[str, List[Dict[str, Any]]]:
    if client is None:
        from app.dependencies import get_ai_client

        client = get_ai_client()

    async def agents() -> List[Dict[str, Any]]:
        from app.services import agent_service

        out = await agent_service.list_agents(client, page=0, page_size=200)
        return _items(out)

    async def tools() -> List[Dict[str, Any]]:
        from app.services.tool_resolver import tool_resolver

        return list(await tool_resolver.list_tools() or [])

    async def connectors() -> List[Dict[str, Any]]:
        from app.services import connector_service

        return _items(await connector_service.list_connectors())

    async def workflows() -> List[Dict[str, Any]]:
        from app.services.workflow_engine import engine

        defs = await asyncio.to_thread(engine.list_workflows)
        out = []
        for d in defs or []:
            data = d.model_dump(mode="json") if hasattr(d, "model_dump") else dict(d)
            out.append({"name": data.get("name"), "description": data.get("description"),
                        "steps": [{"id": s.get("id"), "type": s.get("type"), "config": s.get("config") or {}}
                                  for s in data.get("steps") or []]})
        return out

    async def libraries() -> List[Dict[str, Any]]:
        from app.services import library_service

        return list(await library_service.list_libraries() or [])

    names = ("agents", "tools", "connectors", "workflows", "libraries")
    results = await asyncio.gather(agents(), tools(), connectors(), workflows(), libraries(), return_exceptions=True)
    inv: Dict[str, List[Dict[str, Any]]] = {}
    for name, res in zip(names, results):
        if isinstance(res, BaseException):
            logger.warning("Graph inventory: %s unavailable: %s", name, res)
            inv[name] = []
        else:
            inv[name] = [r for r in res if isinstance(r, dict)]
    return inv


def _subject_nodes(inventory: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Dict[str, Any]]:
    nodes: Dict[str, Dict[str, Any]] = {}
    for a in inventory.get("agents", []):
        if a.get("id"):
            nodes[f"agent:{a['id']}"] = _node(f"agent:{a['id']}", "agent", a.get("name"), subject_id=a["id"],
                                              description=a.get("description"))
    for t in inventory.get("tools", []):
        if t.get("name"):
            nodes[f"tool:{t['name']}"] = _node(f"tool:{t['name']}", "tool", t.get("name"), subject_id=t["name"],
                                               description=t.get("description"), purpose=t.get("purpose"))
    for c in inventory.get("connectors", []):
        if c.get("id"):
            nodes[f"connector:{c['id']}"] = _node(f"connector:{c['id']}", "connector", c.get("name"),
                                                  subject_id=c["id"], description=c.get("description"))
    for lib in inventory.get("libraries", []):
        if lib.get("id"):
            nodes[f"library:{lib['id']}"] = _node(f"library:{lib['id']}", "library", lib.get("name"),
                                                  subject_id=lib["id"], description=lib.get("description"))
    for w in inventory.get("workflows", []):
        if w.get("name"):
            nodes[f"workflow:{w['name']}"] = _node(f"workflow:{w['name']}", "workflow", w.get("name"),
                                                   subject_id=w["name"], description=w.get("description"))
    return nodes


def _rollup_counts(concepts: List[Dict[str, Any]], annotations: List[Dict[str, Any]],
                   known: Set[str]) -> Dict[str, Dict[str, int]]:
    parents = {c["id"]: c.get("parent_id") for c in concepts}
    sets: Dict[str, Dict[str, Set[str]]] = {}
    for a in annotations:
        if a["predicate"] != Predicate.SERVES_DOMAIN.value:
            continue
        key = f"{a['subject_type']}:{a['subject_id']}"
        if key not in known:
            continue
        cur, guard = a["concept_id"], 0
        while cur and guard < 16:
            sets.setdefault(cur, {}).setdefault(a["subject_type"], set()).add(key)
            cur = parents.get(cur)
            guard += 1
    return {cid: {t: len(v) for t, v in by.items()} for cid, by in sets.items()}


def _agent_tool_names(agent: Dict[str, Any]) -> List[str]:
    out = []
    for t in agent.get("tools") or []:
        if isinstance(t, str):
            out.append(t)
        elif isinstance(t, dict):
            if t.get("type") in ("connector", "mcp_connector") or t.get("connector_id"):
                continue
            fn = t.get("function") if isinstance(t.get("function"), dict) else None
            name = (fn or {}).get("name") or t.get("name")
            if name:
                out.append(name)
    return out


def _composition_edges(inventory: Dict[str, List[Dict[str, Any]]], nodes: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    edges: List[Dict[str, Any]] = []
    by_name = {(a.get("name") or "").lower(): a.get("id") for a in inventory.get("agents", [])}
    seen: Set[str] = set()

    def add(src: str, dst: str, kind: str, label: str) -> None:
        eid = f"c:{src}>{dst}"
        if src in nodes and dst in nodes and eid not in seen:
            seen.add(eid)
            edges.append({"id": eid, "source": src, "target": dst, "kind": kind, "label": label, "reveal": "forward"})

    for w in inventory.get("workflows", []):
        src = f"workflow:{w.get('name')}"
        for s in w.get("steps") or []:
            cfg = s.get("config") or {}
            agent_id = cfg.get("agent_id") or by_name.get(str(cfg.get("agent_name") or "").lower())
            if agent_id:
                add(src, f"agent:{agent_id}", "uses_agent", "uses")
            if cfg.get("tool_name"):
                add(src, f"tool:{str(cfg['tool_name']).split('@', 1)[0]}", "uses_tool", "calls")
            if cfg.get("connector_id"):
                add(src, f"connector:{cfg['connector_id']}", "uses_connector", "calls")
    for a in inventory.get("agents", []):
        src = f"agent:{a.get('id')}"
        for name in _agent_tool_names(a):
            add(src, f"tool:{name}", "uses_tool", "has")
        for cid in a.get("connector_ids") or []:
            add(src, f"connector:{cid}", "uses_connector", "has")
    return edges


def _attach_process_counts(nodes: Dict[str, Dict[str, Any]], concepts: List[Dict[str, Any]]) -> None:
    parents = {c["id"]: c.get("parent_id") for c in concepts}
    counts: Dict[str, int] = {}
    for link in store.all_links():
        if link["predicate"] != "part_of_domain":
            continue
        cur, guard = link["target"], 0
        while cur and guard < 16:
            counts[cur] = counts.get(cur, 0) + 1
            cur = parents.get(cur)
            guard += 1
    for cid, n in counts.items():
        if cid in nodes:
            nodes[cid]["process_count"] = n


def _process_documents(concept_ids: Iterable[str]) -> List[Dict[str, Any]]:
    ids = list(concept_ids)
    if not ids:
        return []
    try:
        from app.database import SessionLocal
        from app.process.models import ProcessDocument
    except Exception:  # noqa: BLE001
        return []
    if SessionLocal is None:
        return []
    db = SessionLocal()
    try:
        rows = db.query(ProcessDocument).filter(ProcessDocument.concept_id.in_(ids)).all()
    except Exception:  # noqa: BLE001
        return []
    finally:
        db.close()
    best: Dict[str, Any] = {}
    for r in rows:
        cur = best.get(r.concept_id)
        newer = cur is None or (getattr(r, "created_at", None) or 0) > (getattr(cur, "created_at", None) or 0)
        if cur is None or (getattr(r, "is_active", False) and not getattr(cur, "is_active", False)) or \
                (bool(getattr(r, "is_active", False)) == bool(getattr(cur, "is_active", False)) and newer):
            best[r.concept_id] = r
    return [{"id": r.id, "concept_id": r.concept_id, "title": getattr(r, "title", None) or getattr(r, "name", None)
             or f"Process document {r.id}", "is_active": bool(getattr(r, "is_active", False))} for r in best.values()]


def _prune_to_reachable(nodes: Dict[str, Dict[str, Any]], edges: List[Dict[str, Any]], roots: Iterable[str],
                        hops: int = 1) -> Set[str]:
    adj: Dict[str, Set[str]] = {}
    for e in edges:
        adj.setdefault(e["source"], set()).add(e["target"])
        adj.setdefault(e["target"], set()).add(e["source"])
    keep = {r for r in roots if r in nodes}
    frontier = set(keep)
    for _ in range(max(0, hops)):
        nxt = set()
        for n in frontier:
            nxt |= adj.get(n, set())
        nxt -= keep
        keep |= nxt
        frontier = nxt
    return keep


def _add_knowledge_items(nodes: Dict[str, Dict[str, Any]], edges: List[Dict[str, Any]]) -> None:
    try:
        from app.knowledge import store as kstore

        items = kstore.list_items(limit=2000)
    except Exception as exc:  # noqa: BLE001
        logger.debug("knowledge items not added: %s", exc)
        return
    for it in items or []:
        nid = f"knowledge:{it.get('id')}"
        nodes[nid] = _node(nid, "knowledge", it.get("title"), knowledge_kind=it.get("kind"))
        cid = it.get("concept_id")
        if cid and cid in nodes:
            edges.append({"id": f"k:{it.get('id')}", "source": nid, "target": cid, "kind": "about", "label": "about",
                          "reveal": "reverse"})


async def build_graph(client: Any = None, kinds: Optional[Iterable[str]] = None, scheme: Optional[str] = None,
                      root_concept: Optional[str] = None, subject_type: Optional[str] = None,
                      search: Optional[str] = None, include_orphans: bool = True, hops: int = 1,
                      include_processes: Optional[bool] = None) -> Dict[str, Any]:
    kinds_set = {k for k in (kinds or []) if k}
    if include_processes is None:
        include_processes = bool(root_concept or search or scheme == "process"
                                 or kinds_set & set(PROCESS_KINDS + KNOWLEDGE_KINDS))
    concepts = store.list_concepts(scheme) if scheme else store.list_concepts()
    if not include_processes:
        concepts = [c for c in concepts if c["scheme_id"] != "process"]
    nodes: Dict[str, Dict[str, Any]] = {}
    for c in concepts:
        nodes[c["id"]] = _node(c["id"], _concept_kind(c), c["label"], scheme=c["scheme_id"], level=c.get("level"),
                               definition=c.get("definition") or None)
    inventory = await _fetch_inventory(client)
    subjects = _subject_nodes(inventory)
    nodes.update(subjects)
    annotations = store.all_annotations()
    rollups = _rollup_counts(concepts, annotations, set(subjects))
    for cid, by in rollups.items():
        if cid in nodes:
            nodes[cid]["rollup"] = by
            nodes[cid]["rollup_total"] = sum(by.values())
    if include_processes:
        _attach_process_counts(nodes, concepts)
        for doc in _process_documents([c["id"] for c in concepts if c["scheme_id"] in ("process", "domain")]):
            nid = f"process_document:{doc['id']}"
            nodes[nid] = _node(nid, "process_document", doc["title"], concept_id=doc["concept_id"],
                               is_active=doc["is_active"])

    edges: List[Dict[str, Any]] = []
    for c in concepts:
        if c.get("parent_id") and c["parent_id"] in nodes:
            edges.append({"id": f"h:{c['id']}", "source": c["parent_id"], "target": c["id"], "kind": "broader",
                          "label": "contains", "reveal": "forward"})
    for a in annotations:
        src = f"{a['subject_type']}:{a['subject_id']}"
        if src not in nodes or a["concept_id"] not in nodes:
            continue
        edges.append({"id": f"a:{a['id']}", "source": src, "target": a["concept_id"], "kind": a["predicate"],
                      "label": _EDGE_LABELS.get(a["predicate"], a["predicate"]), "source_kind": a["source"],
                      "reveal": "reverse"})
    edges += _composition_edges(inventory, nodes)
    if include_processes:
        for link in store.all_links():
            if link["source"] in nodes and link["target"] in nodes:
                edges.append({"id": f"l:{link['source']}>{link['target']}", "source": link["target"],
                              "target": link["source"], "kind": link["predicate"], "label": "process",
                              "reveal": "forward"})
        for nid, n in list(nodes.items()):
            if n["kind"] == "process_document" and n.get("concept_id") in nodes:
                edges.append({"id": f"d:{nid}", "source": n["concept_id"], "target": nid, "kind": "documents",
                              "label": "documented by", "reveal": "forward"})
        if not kinds_set or kinds_set & set(KNOWLEDGE_KINDS):
            _add_knowledge_items(nodes, edges)

    keep: Optional[Set[str]] = None
    if root_concept:
        roots = [r.strip() for r in root_concept.split(",") if r.strip()]
        subtree = set(store.expand(roots))
        subtree |= set(store.processes_under(roots, include_ancestors=False))
        subtree |= {nid for nid, n in nodes.items() if n["kind"] == "process_document" and n.get("concept_id") in subtree}
        subtree |= {f"{a['subject_type']}:{a['subject_id']}" for a in annotations if a["concept_id"] in subtree}
        keep = _prune_to_reachable(nodes, edges, subtree, hops)
    if subject_type:
        allowed = {nid for nid, n in nodes.items() if n["kind"] not in _SUBJECT_TYPES or n["kind"] == subject_type}
        keep = allowed if keep is None else keep & allowed
    if search:
        s = search.lower()
        hits = {nid for nid, n in nodes.items() if s in str(n.get("label", "")).lower() or s in nid.lower()}
        hits = _prune_to_reachable(nodes, edges, hits, hops)
        keep = hits if keep is None else keep & hits
    if kinds_set:
        allowed = {nid for nid, n in nodes.items() if n["kind"] in kinds_set}
        keep = allowed if keep is None else keep & allowed
    if keep is not None:
        nodes = {k: v for k, v in nodes.items() if k in keep}
    edges = [e for e in edges if e["source"] in nodes and e["target"] in nodes]

    degree: Dict[str, int] = {}
    for e in edges:
        degree[e["source"]] = degree.get(e["source"], 0) + 1
        degree[e["target"]] = degree.get(e["target"], 0) + 1
    for nid, n in nodes.items():
        n["degree"] = degree.get(nid, 0)
    if not include_orphans:
        nodes = {k: v for k, v in nodes.items() if v["degree"] or v["kind"] in ("industry",)}
    counts: Dict[str, int] = {}
    for n in nodes.values():
        counts[n["kind"]] = counts.get(n["kind"], 0) + 1
    return {"nodes": list(nodes.values()), "edges": edges, "counts": counts,
            "totals": {"nodes": len(nodes), "edges": len(edges), "concepts": len(concepts),
                       "annotations": len(annotations)},
            "kinds": list(NODE_KINDS), "predicates": _EDGE_LABELS, "composition_kinds": list(COMPOSITION_KINDS)}
