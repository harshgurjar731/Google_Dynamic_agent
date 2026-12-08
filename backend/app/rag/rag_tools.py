"""Attach and detach the grounded-knowledge tool (``search_domain_knowledge``) on agents.

The tool is opt-in through the agent's ``knowledge_graph`` flag; it used to attach
itself wherever there was a library or a domain, which was wrong, and the boot
reconcile no longer adds or removes it. This module also strips the two retired
retrieval tools and migrates older agents off them (an agent still carrying
``query_industry_knowledge`` would call a name the registry no longer executes). The
tools array mixes four shapes; a naive append produces duplicates the API rejects.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)


def _registry():
    from app.services import tool_registry

    return tool_registry


def _key_matches(key: Any, name: str) -> bool:
    k = str(key or "")
    return k == name or k.startswith(name + ":")


def tool_key_present(keys: Iterable[Any], name: str) -> bool:
    return any(_key_matches(k, name) for k in keys or [])


def with_rag_tools(tool_keys: Optional[Iterable[str]], library_ids: Optional[Iterable[str]] = None,
                   knowledge_graph: Optional[bool] = None) -> List[str]:
    reg = _registry()
    legacy = set(reg.LEGACY_RETRIEVAL_TOOLS)
    keys = [k for k in (tool_keys or []) if not any(_key_matches(k, n) for n in legacy)]
    if library_ids and not tool_key_present(keys, "document_library"):
        keys.append("document_library")
    if knowledge_graph is True and not tool_key_present(keys, reg.DOMAIN_SEARCH_TOOL):
        keys.append(reg.DOMAIN_SEARCH_TOOL)
    elif knowledge_graph is False:
        keys = [k for k in keys if not _key_matches(k, reg.DOMAIN_SEARCH_TOOL)]
    return keys


def _name_of(tool: Any) -> Optional[str]:
    if isinstance(tool, str):
        return tool
    get = tool.get if hasattr(tool, "get") else (lambda k, d=None: getattr(tool, k, d))
    t = get("type")
    if t == "function":
        fn = get("function")
        if fn is not None:
            return fn.get("name") if hasattr(fn, "get") else getattr(fn, "name", None)
        return get("name")
    return t or get("name")


def spec_present(tools: Iterable[Any], name: str) -> bool:
    return any(_name_of(t) == name for t in tools or [])


def has_knowledge_graph(tools: Iterable[Any]) -> bool:
    return spec_present(tools, _registry().DOMAIN_SEARCH_TOOL)


def library_ids_of(tools: Iterable[Any]) -> List[str]:
    from app.rag import scope

    return scope.library_ids_from_tools(tools)


def agent_has_coverage(tools: Iterable[Any], agent_id: Optional[str] = None) -> bool:
    from app.rag import domain_search

    return domain_search.has_coverage(library_ids_of(tools))


def _plain(t: Any) -> Any:
    if isinstance(t, (str, dict)):
        return t
    dump = getattr(t, "model_dump", None)
    return dump() if callable(dump) else t


def _without(tools: Iterable[Any], names: Iterable[str]) -> List[Any]:
    names = set(names)
    return [_plain(t) for t in tools or [] if _name_of(t) not in names]


async def attach_to_agent(client: Any, agent_id: str, existing_tools: Iterable[Any]) -> bool:
    from app.rag import scope

    reg = _registry()
    tools = _without(existing_tools, reg.LEGACY_RETRIEVAL_TOOLS)
    if spec_present(tools, reg.DOMAIN_SEARCH_TOOL) and len(tools) == len(list(existing_tools or [])):
        return False
    if not spec_present(tools, reg.DOMAIN_SEARCH_TOOL):
        tools.append(reg.ALL_TOOLS[reg.DOMAIN_SEARCH_TOOL])
    await client.agents.update_async(agent_id, tools=tools)
    scope.invalidate(agent_id)
    return True


async def detach_from_agent(client: Any, agent_id: str, existing_tools: Iterable[Any]) -> bool:
    from app.rag import scope

    reg = _registry()
    existing = list(existing_tools or [])
    tools = _without(existing, list(reg.LEGACY_RETRIEVAL_TOOLS) + [reg.DOMAIN_SEARCH_TOOL])
    if len(tools) == len(existing):
        return False
    await client.agents.update_async(agent_id, tools=tools)
    scope.invalidate(agent_id)
    return True


async def backfill_rag_tool(client: Any, page_size: int = 200) -> Dict[str, int]:
    """Migration only: agents carrying a legacy retrieval tool get the current one."""
    reg = _registry()
    counts = {"checked": 0, "attached": 0, "detached": 0, "unchanged": 0, "failed": 0}
    page = 0
    while True:
        try:
            batch = await client.agents.list_async(page=page, page_size=page_size)
        except Exception as exc:  # noqa: BLE001
            logger.warning("RAG tool backfill could not list agents: %s", exc)
            break
        items = [_plain(a) for a in batch or []]
        for a in items:
            counts["checked"] += 1
            tools = a.get("tools") or [] if isinstance(a, dict) else []
            if not any(spec_present(tools, n) for n in reg.LEGACY_RETRIEVAL_TOOLS):
                counts["unchanged"] += 1
                continue
            try:
                if await attach_to_agent(client, a["id"], tools):
                    counts["attached"] += 1
                else:
                    counts["unchanged"] += 1
            except Exception as exc:  # noqa: BLE001
                counts["failed"] += 1
                logger.warning("RAG tool backfill failed for %s: %s", a.get("id"), exc)
        if len(items) < page_size:
            break
        page += 1
    return counts
