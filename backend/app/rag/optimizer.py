"""The query optimiser every RAG query passes through.

It produces a rewrite, sub-queries and entity hints with one JSON call to the
platform-owned, non-deletable "Query Optimizer" agent (created at temperature 0).
There is no search toolkit on this platform: ``toolkit_available()`` is False and the
backend is always "native". ``agents.complete`` does not accept ``temperature``:
determinism is set when the agent is created. Existing instructions are never
overwritten on boot, so user edits survive; an existing optimiser is adopted by its
metadata, which stops duplicates when the SQLite file is reset. ``optimize`` never
raises. The cache key ignores the workspace (the plan is only text).
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from app.config import settings

logger = logging.getLogger(__name__)

OPTIMIZER_KEY = "query_optimizer"
OPTIMIZER_NAME = "Query Optimizer"
OPTIMIZER_METADATA = {"system": "query_optimizer", "protected": "true"}
MAX_SUB_QUERIES = 4
MAX_ENTITY_HINTS = 8
_TIMEOUT_MS = 30000
_CACHE: Dict[str, Dict[str, Any]] = {}
_CACHE_MAX = 256

REWRITE_DIRECTIVE = """Rewrite the user's question as a precise search query for a knowledge graph built from the user's own documents.
Keep every name, number, date and identifier exactly as written. Expand abbreviations only when the expansion is certain. Remove filler and politeness. Do not answer the question and do not add facts.
When the question asks about several things, split it into short, independent sub-queries. Name the specific people, organisations, products, systems, regulations or other entities the question is about as entity hints, spelled as they would appear in a document."""

OPTIMIZER_INSTRUCTIONS = REWRITE_DIRECTIVE + """

Return only JSON:
{"rewritten": "<the search query>",
 "sub_queries": ["<up to 4 short independent queries, or none>"],
 "entity_hints": ["<up to 8 entity names>"],
 "intent": "lookup | relation | enumeration | comparison | summary"}"""

_SENTENCE_STARTERS = {"What", "Which", "Who", "Whom", "Whose", "When", "Where", "Why", "How", "Does", "Do", "Did",
                      "Is", "Are", "Was", "Were", "Can", "Could", "Should", "Would", "Will", "Tell", "Show", "List",
                      "Give", "Find", "Please", "The", "A", "An", "In", "On", "For", "Of", "And", "Or"}
_INTENTS = ("lookup", "relation", "enumeration", "comparison", "summary")


def _cache_key(query: str) -> str:
    return re.sub(r"\s+", " ", (query or "").strip().lower())[:300]


def _parse(text: Any) -> Dict[str, Any]:
    s = str(text or "").strip()
    fence = re.match(r"^```[a-zA-Z]*\s*(.*?)\s*```$", s, re.S)
    if fence:
        s = fence.group(1)
    try:
        data = json.loads(s)
    except ValueError:
        m = re.search(r"\{.*\}", s, re.S)
        data = json.loads(m.group(0)) if m else {}
    return data if isinstance(data, dict) else {}


def _strings(v: Any, limit: int) -> List[str]:
    out: List[str] = []
    for x in v if isinstance(v, list) else []:
        x = str(x or "").strip()
        if x and x.lower() not in {o.lower() for o in out}:
            out.append(x)
    return out[:limit]


def passthrough(query: str, reason: str = "") -> Dict[str, Any]:
    return {"query": query, "backend": "passthrough", "agent_id": None, "rewritten": query, "sub_queries": [],
            "entity_hints": _capitalised_terms(query), "intent": "lookup", "reason": reason}


def toolkit_available() -> bool:
    return False


def backend_name() -> str:
    return "native"


def _capitalised_terms(text: str) -> List[str]:
    out: List[str] = []
    for m in re.finditer(r"\b(?:[A-Z][\w&.-]*)(?:\s+[A-Z][\w&.-]*)*\b|\b[A-Z]{2,}\b", text or ""):
        words = m.group(0).split()
        while words and words[0] in _SENTENCE_STARTERS:
            words = words[1:]
        term = " ".join(words)
        if term and (len(words) > 1 or term.isupper() or m.start() > 0) and term not in out:
            out.append(term)
    return out[:MAX_ENTITY_HINTS]


def _text_of(result: Any) -> str:
    try:
        choices = result.get("choices") if hasattr(result, "get") else getattr(result, "choices", None)
        msg = choices[0].get("message") if hasattr(choices[0], "get") else choices[0].message
        content = msg.get("content") if hasattr(msg, "get") else msg.content
        if isinstance(content, list):
            return "".join(str(c.get("text") if hasattr(c, "get") else c) for c in content)
        return str(content or "")
    except Exception:  # noqa: BLE001
        return ""


async def _native_plan(client: Any, query: str, instructions: str, agent_id: Optional[str]) -> Dict[str, Any]:
    messages = [{"role": "user", "content": query}]
    if agent_id:
        result = await client.agents.complete_async(agent_id=agent_id, messages=messages,
                                                    response_format={"type": "json_object"}, timeout_ms=_TIMEOUT_MS)
    else:
        result = await client.chat.complete_async(model=settings.ORCHESTRATOR_MODEL,
                                                  messages=[{"role": "system", "content": instructions}] + messages,
                                                  response_format={"type": "json_object"}, temperature=0,
                                                  timeout_ms=_TIMEOUT_MS)
    return _parse(_text_of(result))


async def optimize(client: Any, query: str) -> Dict[str, Any]:
    query = (query or "").strip()
    if not query:
        return passthrough(query, "empty query")
    key = _cache_key(query)
    if key in _CACHE:
        return dict(_CACHE[key])
    from app.rag import store, timeline

    with timeline.stage("optimize_query", meta={"query": query[:300]}) as st:
        try:
            reg = store.get_system_agent(OPTIMIZER_KEY)
            agent_id = reg["agent_id"] if reg else None
            data = await _native_plan(client, query, OPTIMIZER_INSTRUCTIONS, agent_id)
            rewritten = str(data.get("rewritten") or "").strip() or query
            if rewritten.startswith("{") or rewritten.startswith("```"):
                rewritten = query
            intent = str(data.get("intent") or "lookup").strip().lower()
            plan = {"query": query, "backend": backend_name(), "agent_id": agent_id, "rewritten": rewritten,
                    "sub_queries": _strings(data.get("sub_queries"), MAX_SUB_QUERIES),
                    "entity_hints": _strings(data.get("entity_hints"), MAX_ENTITY_HINTS),
                    "intent": intent if intent in _INTENTS else "lookup"}
            st.set(rewritten=rewritten, sub_queries=len(plan["sub_queries"]), hints=len(plan["entity_hints"]))
        except Exception as exc:  # noqa: BLE001 - never raises
            st.skip(f"optimisation unavailable: {exc}")
            return passthrough(query, str(exc))
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[key] = plan
    return dict(plan)


def search_terms(plan: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for t in [plan.get("rewritten"), plan.get("query")] + list(plan.get("sub_queries") or []):
        t = str(t or "").strip()
        if t and t.lower() not in {o.lower() for o in out}:
            out.append(t)
    return out


# --------------------------------------------------------------------------- the system agent
def _plain(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(getattr(obj, "__dict__", {}))


async def _find_existing_agent(client: Any, max_pages: int = 3) -> Optional[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    for page in range(max_pages):
        batch = await client.agents.list_async(page=page, page_size=100)
        items = [_plain(a) for a in batch or []]
        found += [a for a in items if (a.get("metadata") or {}).get("system") == OPTIMIZER_KEY]
        if len(items) < 100:
            break
    if not found:
        return None
    found.sort(key=lambda a: str(a.get("created_at") or ""))
    return found[0]


async def ensure_system_agent(client: Any, reset: bool = False) -> Optional[Dict[str, Any]]:
    from app.rag import scope, store

    reg = store.get_system_agent(OPTIMIZER_KEY)
    if reg:
        try:
            await client.agents.get_async(agent_id=reg["agent_id"])
        except Exception:  # noqa: BLE001 - gone: forget it
            store.clear_system_agent(OPTIMIZER_KEY)
            reg = None
    if reg and reset:
        await client.agents.update_async(reg["agent_id"], instructions=OPTIMIZER_INSTRUCTIONS,
                                         completion_args={"temperature": 0.0}, metadata=dict(OPTIMIZER_METADATA))
        scope.invalidate(reg["agent_id"])
        _CACHE.clear()
        return reg
    if reg:
        return reg
    existing = await _find_existing_agent(client)
    if existing:
        return store.set_system_agent(OPTIMIZER_KEY, existing["id"], existing.get("name") or OPTIMIZER_NAME,
                                      existing.get("model"))
    agent = _plain(await client.agents.create_async(
        name=OPTIMIZER_NAME, model=settings.ORCHESTRATOR_MODEL, instructions=OPTIMIZER_INSTRUCTIONS,
        description="Rewrites questions into precise knowledge-graph searches. Platform-owned — cannot be deleted.",
        metadata=dict(OPTIMIZER_METADATA), completion_args={"temperature": 0.0}, tools=[]))
    return store.set_system_agent(OPTIMIZER_KEY, agent["id"], OPTIMIZER_NAME, agent.get("model"))


def is_protected(agent_id: Optional[str], metadata: Optional[Dict[str, Any]] = None) -> bool:
    if str((metadata or {}).get("protected")).lower() == "true":
        return True
    if not agent_id:
        return False
    from app.rag import store

    return agent_id in store.system_agent_ids()


def status() -> Dict[str, Any]:
    from app.rag import store

    reg = store.get_system_agent(OPTIMIZER_KEY) or {}
    return {"agent_id": reg.get("agent_id"), "name": reg.get("name") or OPTIMIZER_NAME, "model": reg.get("model"),
            "backend": backend_name(), "toolkit_available": toolkit_available(), "protected": True,
            "cached_queries": len(_CACHE)}
