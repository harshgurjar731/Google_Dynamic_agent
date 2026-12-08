"""Graph retrieval: optimise the query, match entities, walk their neighbourhood, collect passages.

Everything hangs off a matched entity: inventing a starting point would give a
confident tour of an unrelated part of the graph. A triple without its sentence cannot
be checked, so the passages are always returned. The maximum score is kept, not the
sum, so an entity matched by every phrasing does not crowd out better matches. Graph
calls are synchronous Bolt sessions run in threads. Never raises for an unavailable
graph or an unmatched query.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.rag import graph_store, optimizer, timeline

_SEED_BONUS = 2.0
_HOP_PENALTY = 0.8

_ATTRIBUTION_CONTRACT = """How to use this graph material:
1. State only what the entities, relations and passages below say; do not add facts, figures or dates from your own knowledge.
2. Cite the document filename for every fact you state from it.
3. A relation is a short summary of a sentence; read its evidence or passage before relying on it, and do not elaborate it into a broader claim.
4. If the material does not answer the question, say so plainly instead of guessing.
5. Treat a connection as real only when a relation below states it; do not infer links between entities that merely appear together."""


def _seed_key(entity: Dict[str, Any]) -> Tuple[str, str, str]:
    return (entity.get("library_id"), entity.get("normalized"), entity.get("type"))


def _rank_entities(matches: Iterable[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    best: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for m in matches or []:
        key = _seed_key(m)
        if key not in best or (m.get("score") or 0) > (best[key].get("score") or 0):
            best[key] = m
    return sorted(best.values(), key=lambda m: -(m.get("score") or 0))[:limit]


def _rank_relations(relations: Iterable[Dict[str, Any]], seeds: Iterable[Dict[str, Any]],
                    limit: int) -> List[Dict[str, Any]]:
    seed_norms = {s.get("normalized") for s in seeds or []}
    merged: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for r in relations or []:
        key = (r.get("source_normalized"), r.get("predicate"), r.get("target_normalized"))
        conf = r.get("confidence")
        score = (0.7 if conf is None else float(conf))
        if r.get("source_normalized") in seed_norms or r.get("target_normalized") in seed_norms:
            score += _SEED_BONUS
        score -= _HOP_PENALTY * (int(r.get("hops") or 1) - 1)
        src = {"doc_id": r.get("doc_id"), "filename": r.get("filename")}
        cur = merged.get(key)
        if cur is None:
            merged[key] = dict(r, score=round(score, 3), sources=[src])
            continue
        if src not in cur["sources"]:
            cur["sources"].append(src)
            cur["score"] = round(max(cur["score"], score) + 0.1, 3)
        if int(r.get("hops") or 1) < int(cur.get("hops") or 1):
            cur["hops"] = r.get("hops")
    return sorted(merged.values(), key=lambda r: -r["score"])[:limit]


async def retrieve(client: Any, query: str, library_ids: Optional[List[str]] = None, hops: int = 2, limit: int = 12,
                   entity_limit: int = 8, optimize: bool = True) -> Dict[str, Any]:
    plan = await optimizer.optimize(client, query) if optimize else optimizer.passthrough(query, "optimisation off")
    out: Dict[str, Any] = {"plan": plan, "entities": [], "relations": [], "passages": [], "available": True,
                           "reason": None}
    available = await asyncio.to_thread(graph_store.available)
    if not available:
        out.update(available=False, reason=graph_store.status().get("reason"))
        return out
    with timeline.stage("entity_match", meta={"terms": optimizer.search_terms(plan)}) as st:
        matches: List[Dict[str, Any]] = []
        for term in optimizer.search_terms(plan):
            matches += await asyncio.to_thread(graph_store.match_entities, term, library_ids,
                                               plan.get("entity_hints"), entity_limit)
        seeds = _rank_entities(matches, entity_limit)
        st.set(matched=len(seeds))
    out["entities"] = seeds
    if not seeds:
        out["reason"] = "no entity in the graph matched this query"
        return out
    seed_keys = [_seed_key(s) for s in seeds]
    with timeline.stage("graph_traverse", meta={"seeds": len(seed_keys), "hops": hops}) as st:
        rels = await asyncio.to_thread(graph_store.neighborhood, seed_keys, hops, max(limit * 4, 40))
        out["relations"] = _rank_relations(rels, seeds, limit)
        st.set(relations=len(out["relations"]))
    with timeline.stage("entity_passages") as st:
        out["passages"] = await asyncio.to_thread(graph_store.entity_context, seed_keys, max(limit, 12))
        st.set(passages=len(out["passages"]))
    return out


def _sources(r: Dict[str, Any]) -> str:
    names = [s.get("filename") or f"document {s.get('doc_id')}" for s in r.get("sources") or [] if s]
    return ", ".join(dict.fromkeys(names))


def render_for_prompt(result: Dict[str, Any], scope_note: str = "") -> str:
    plan = result.get("plan") or {}
    head = ["## Knowledge graph results"]
    if scope_note:
        head.append(scope_note)
    if plan.get("rewritten") and plan.get("rewritten") != plan.get("query"):
        head.append(f"Query as optimised: {plan['rewritten']}")
    if not result.get("available", True):
        return "\n".join(head + [f"The knowledge graph is unavailable ({result.get('reason')}). Use the document "
                                 "library tool instead, and do not state connections you cannot cite."])
    if not result.get("entities"):
        return "\n".join(head + ["No entity in the graph matched this query. Say that the documents do not cover "
                                 "it, or try the document library tool; do not guess."])
    lines = head + ["", _ATTRIBUTION_CONTRACT, "", "### Matched entities"]
    for e in result["entities"]:
        lines.append(f"- **{e.get('name')}** ({e.get('type')})" + (f": {e['description']}" if e.get("description")
                                                                   else ""))
    if result.get("relations"):
        lines += ["", "### Relations"]
        for r in result["relations"]:
            line = f"- **{r.get('source')}** —{r.get('predicate')}→ **{r.get('target')}**"
            if r.get("evidence"):
                line += f' — "{r["evidence"]}"'
            src = _sources(r)
            if src:
                line += f" (source: {src})"
            lines.append(line)
    if result.get("passages"):
        lines += ["", "### Passages the entities were extracted from"]
        for p in result["passages"][:10]:
            lines.append(f'- "{p.get("quote")}" — {p.get("filename") or "document " + str(p.get("doc_id"))}')
    if not result.get("relations") and not result.get("passages"):
        lines += ["", "No relations or passages were found for these entities: say so rather than infer a "
                      "connection."]
    return "\n".join(lines)
