"""Delete rules: what a delete is refused over, what it detaches, and what it removes
from the knowledge graph.

Deletion cascades only to graph entities, never to other agents, tools, activities,
workflows or libraries:
- an agent is deleted alone (its tools are detached by the delete itself);
- a tool is detached from every agent that uses it, then deleted;
- an activity, or a tool used directly as a workflow step, is refused while any
  workflow step uses it, archived workflows included (they can be restored);
- a workflow is deleted alone;
- a library is refused while any agent has it attached.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List

logger = logging.getLogger(__name__)


class InUse(Exception):
    def __init__(self, message: str, users: List[Any]) -> None:
        self.message = message
        self.users = users
        super().__init__(message)


def _plain(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(getattr(obj, "__dict__", {}))


def _names(names: List[str]) -> str:
    shown = names[:6]
    text = ", ".join(shown[:-1]) + (f" and {shown[-1]}" if len(shown) > 1 else (shown[0] if shown else ""))
    if len(names) > 6:
        text = ", ".join(shown) + f" and {len(names) - 6} more"
    return text


def _all_agents_raw(client: Any = None) -> List[Dict[str, Any]]:
    if client is None:
        from app.dependencies import get_ai_client

        client = get_ai_client()
    out: List[Dict[str, Any]] = []
    for page in range(50):
        batch = client.agents.list(page=page, page_size=100) or []
        out.extend(_plain(a) for a in batch)
        if len(batch) < 100:
            break
    return out


def _function_names(tools: Iterable[Any]) -> List[str]:
    out = []
    for t in tools or []:
        if isinstance(t, str):
            out.append(t)
            continue
        t = _plain(t)
        if t.get("type") == "function":
            name = (t.get("function") or {}).get("name")
            if name:
                out.append(name)
    return out


def _library_ids(tools: Iterable[Any]) -> List[str]:
    out: List[str] = []
    for t in tools or []:
        t = _plain(t) if not isinstance(t, str) else {}
        if t.get("type") == "document_library":
            out.extend(i for i in t.get("library_ids") or [] if i not in out)
    return out


def agents_using_tool(name: str, client: Any = None) -> List[Dict[str, Any]]:
    return [a for a in _all_agents_raw(client) if name in _function_names(a.get("tools"))]


def agents_using_library(library_id: str, client: Any = None) -> List[Dict[str, Any]]:
    return [a for a in _all_agents_raw(client) if library_id in _library_ids(a.get("tools"))]


def workflows_using_tool(name: str) -> List[Dict[str, Any]]:
    from app.services.workflow_engine import engine

    out = []
    for wf in engine.list_workflows():
        steps = [s.id for s in wf.steps if getattr(s.type, "value", s.type) == "tool"
                 and (s.config or {}).get("tool_name") == name]
        if steps:
            out.append({"name": wf.name, "archived": bool(wf.archived), "steps": steps})
    return out


def check_tool_deletable(name: str, purpose: str = "tool") -> None:
    users = workflows_using_tool(name)
    if users:
        label = "activity" if purpose == "activity" else "tool"
        raise InUse(f"The {label} '{name}' is used by {len(users)} workflow(s): "
                    f"{_names([u['name'] for u in users])}. Remove it from those workflows (or delete them) first.",
                    users)


def check_library_deletable(library_id: str, name: str = "", client: Any = None) -> None:
    users = agents_using_library(library_id, client)
    if users:
        raise InUse(f"The library '{name or library_id}' is attached to {len(users)} agent(s): "
                    f"{_names([a.get('name') or a.get('id') for a in users])}. Detach it from those agents first.",
                    [{"id": a.get("id"), "name": a.get("name")} for a in users])


async def detach_tool_from_agents(client: Any, name: str) -> List[str]:
    import asyncio

    from app.services import agent_service

    agents = await asyncio.to_thread(agents_using_tool, name, client)
    detached = []
    for a in agents:
        current = agent_service._attachments_of(a)
        keys = [k for k in current["tools"] if k != name]
        try:
            await agent_service.update_agent(client, a["id"], {
                "tools": keys, "document_library_ids": current["document_library_ids"],
                "connectors": current["connectors"]}, skip_rules=True)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Could not detach '{name}' from agent '{a.get('name') or a['id']}': {exc}") from exc
        detached.append(a["id"])
    return detached


# --------------------------------------------------------------------------- graph cleanup
def forget_in_graph(subject_type: str, subject_id: str) -> Dict[str, Any]:
    try:
        from app.catalog import store as catalog_store

        return {"annotations_removed": catalog_store.delete_subject_annotations(subject_type, subject_id)}
    except Exception as exc:  # noqa: BLE001
        return {"annotations_removed": 0, "error": str(exc)}


def forget_concepts_in_neo4j(ids: Iterable[str]) -> Dict[str, Any]:
    ids = [i for i in ids or [] if i]
    if not ids:
        return {"deleted": 0}
    try:
        from app.rag import graph_store

        graph_store._run("MATCH (c:Concept) WHERE c.id IN $ids DETACH DELETE c", ids=ids)
        return {"deleted": len(ids)}
    except Exception as exc:  # noqa: BLE001
        return {"deleted": 0, "error": str(exc)}


def forget_library_document_in_graph(library_id: str, doc_id: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    try:
        from app.rag import graph_store

        out["graph"] = graph_store.delete_document_graph(doc_id, library_id)
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)
    try:
        from app.database import SessionLocal
        from app.rag.models import RagDocument

        db = SessionLocal()
        try:
            out["documents"] = db.query(RagDocument).filter(RagDocument.library_id == library_id,
                                                            RagDocument.provider_doc_id == doc_id).delete(
                synchronize_session=False)
            db.commit()
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001
        out["error"] = (out.get("error", "") + f"; documents: {exc}").strip("; ")
    return out
