"""Which libraries a graph lookup searches when the tool call carries no agent identity.

An explicit override first (``CURRENT_LIBRARIES``), then the calling agent's own
``document_library`` tool (cached for five minutes), otherwise every library. The two
retrieval paths therefore always search the same documents, because both are scoped
by the agent's own ``document_library`` tool. The cache keeps the tool hot path from
re-reading an agent definition that changes perhaps weekly.
"""
from __future__ import annotations

import logging
import threading
import time
from contextvars import ContextVar
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

CURRENT_LIBRARIES: ContextVar[Optional[List[str]]] = ContextVar("rag_current_libraries", default=None)

_TTL_SECONDS = 300
_cache: Dict[str, Tuple[List[str], float]] = {}
_lock = threading.Lock()


def _field(obj: Any, name: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def library_ids_from_tools(tools: Any) -> List[str]:
    out: List[str] = []
    for t in tools or []:
        if _field(t, "type") != "document_library" and _field(t, "name") != "document_library":
            continue
        for lib in _field(t, "library_ids") or []:
            lib = str(lib)
            if lib and lib not in out:
                out.append(lib)
    return out


def invalidate(agent_id: Optional[str] = None) -> None:
    with _lock:
        if agent_id is None:
            _cache.clear()
        else:
            _cache.pop(str(agent_id), None)


def libraries_for_agent(client: Any, agent_id: Optional[str]) -> List[str]:
    if not agent_id:
        return []
    key = str(agent_id)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[1] < _TTL_SECONDS:
            return list(hit[0])
    try:
        agent = client.agents.get(agent_id=key)
        libs = library_ids_from_tools(_field(agent, "tools"))
    except Exception as exc:  # noqa: BLE001 - a read failure caches []
        logger.debug("Agent %s libraries not read: %s", key, exc)
        libs = []
    with _lock:
        _cache[key] = (libs, now)
    return list(libs)


def resolve(client: Any, agent_id: Optional[str] = None) -> List[str]:
    """[] means every library."""
    override = CURRENT_LIBRARIES.get()
    if override is not None:
        return list(override)
    return libraries_for_agent(client, agent_id)
