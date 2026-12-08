"""The grounded-knowledge tool, ``search_domain_knowledge``: the document graph of the agent's libraries.

It replaced three tools (``document_library``, ``query_industry_knowledge`` and
``query_knowledge_graph``) that models chose badly between. Curated industry
knowledge is no longer searched here (since 2026-11-25): it is built into agents,
workflows and their tools' code while they are planned (``app.knowledge.industry``).
``knowledge`` stays in the result, always empty, and ``domains`` is accepted, so
callers and older agents keep working. The contract guards against invented figures
and against elaborating terse triples into claims the documents never made.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Iterable, List, Optional

from app.rag import graph_store, retrieval

_CONTRACT = """Rules for using these results:
1. Answer only from the entities, relations and passages below; never add figures, dates or names that are not in them.
2. Name the document filename for every fact you take from them.
3. A relation is a terse summary of a sentence: quote or paraphrase its evidence closely and do not stretch it into a broader claim.
4. Treat two entities as connected only when a relation below says so.
5. If the results do not answer the question, say that the documents do not cover it."""

_NO_KNOWLEDGE = {"available": False, "entries": [], "reason": "industry knowledge is built into plans, not searched"}


async def _graph(client: Any, query: str, library_ids: Optional[List[str]], hops: int, limit: int,
                 optimize: bool) -> Dict[str, Any]:
    if library_ids is not None and not library_ids:
        return {"available": False, "reason": "this agent has no document library", "entities": [], "relations": [],
                "passages": [], "plan": {}}
    return await retrieval.retrieve(client, query, library_ids, hops=hops, limit=limit, optimize=optimize)


async def search(client: Any, query: str, library_ids: Optional[List[str]] = None,
                 domains: Optional[Iterable[str]] = None, hops: int = 2, limit: int = 12,
                 optimize: bool = True) -> Dict[str, Any]:
    graph = await _graph(client, query, library_ids, hops, limit, optimize)
    found = bool(graph.get("entities") or graph.get("relations"))
    return {"query": query, "graph": graph, "knowledge": dict(_NO_KNOWLEDGE), "libraries": list(library_ids or []),
            "domains": [], "found": found}


def has_coverage(library_ids: Optional[Iterable[str]], domains: Iterable[str] = ()) -> bool:
    ids = [i for i in library_ids or [] if i]
    if not ids:
        return False
    try:
        return graph_store.has_coverage(ids)
    except Exception:  # noqa: BLE001
        return False


def _sources(r: Dict[str, Any]) -> str:
    names = [s.get("filename") or f"document {s.get('doc_id')}" for s in r.get("sources") or [] if s]
    return ", ".join(dict.fromkeys(names))


def render(result: Dict[str, Any], scope_note: str = "") -> str:
    graph = result.get("graph") or {}
    plan = graph.get("plan") or {}
    head = ["## Domain knowledge"]
    if scope_note:
        head.append(scope_note)
    if plan.get("rewritten") and plan.get("rewritten") != plan.get("query"):
        head.append(f"Query as optimised: {plan['rewritten']}")
    if not graph.get("available", True):
        return "\n".join(head + [f"Unavailable ({graph.get('reason')}). Try the document library tool, and mark "
                                 "anything you state from your own knowledge with \"(unverified)\"."])
    if not result.get("found"):
        return "\n".join(head + ["Nothing matched in this agent's documents. Say that the documents do not cover "
                                 "this; do not guess or fill the gap from general knowledge."])
    lines = head + ["", _CONTRACT, "", "### From your documents — matched entities"]
    for e in (graph.get("entities") or [])[:8]:
        lines.append(f"- **{e.get('name')}** ({e.get('type')})" + (f": {e['description']}" if e.get("description")
                                                                   else ""))
    if graph.get("relations"):
        lines += ["", "### From your documents — how they connect"]
        for r in graph["relations"]:
            hops = int(r.get("hops") or 1)
            line = f"- **{r.get('source')}** —{r.get('predicate')}→ **{r.get('target')}** " \
                   f"[{hops} hop{'s' if hops != 1 else ''} from the match]"
            if r.get("evidence"):
                line += f' — "{r["evidence"]}"'
            src = _sources(r)
            if src:
                line += f" (source: {src})"
            lines.append(line)
    if graph.get("passages"):
        lines += ["", "### From your documents — the passages these came from"]
        for p in graph["passages"][:8]:
            lines.append(f'- "{p.get("quote")}" — {p.get("filename") or "document " + str(p.get("doc_id"))}')
    return "\n".join(lines)


def search_sync(client: Any, query: str, library_ids: Optional[List[str]] = None, **kwargs: Any) -> Dict[str, Any]:
    """For synchronous callers outside an event loop."""
    return asyncio.run(search(client, query, library_ids, **kwargs))
