"""The Ontology Architect: a platform-owned, non-deletable agent that proposes a library's schema.

It samples a library's documents and proposes entity types, closed predicates and the
library's extraction prompt as a draft for a person to review. The schema is per
library, not per document (per-document schemas would fragment entity identity). It
never decides the evidence rules or output format: generated instructions that
overrode output contracts broke parsers twice. Adopting an existing architect by its
metadata stops duplicates after a database reset.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from app.config import settings

logger = logging.getLogger(__name__)

ARCHITECT_KEY = "ontology_architect"
ARCHITECT_NAME = "Ontology Architect"
ARCHITECT_METADATA = {"system": "ontology_architect", "protected": "true"}
SAMPLE_DOCUMENTS = 4
SAMPLE_CHARS = 6000
_TIMEOUT_MS = 120000
_TEMPERATURE = 0.1

ARCHITECT_INSTRUCTIONS = """You design the content schema for one document library: the entity types and relation predicates a knowledge graph built from these documents should use, and a short extraction prompt for this library.

Design rules:
- Propose 6 to 12 entity types. Each is a TitleCase singular noun (for example Supplier, Contract, Regulation) with a one-sentence description and up to 3 examples taken from the excerpts.
- Propose 8 to 20 relation predicates as a closed list. Each is a lower_snake_case verb phrase (for example supplies, governed_by, approves) with a one-sentence description and the entity types it connects (source_types, target_types).
- Justify every type and predicate by the excerpts: include only what these documents actually talk about. Prefer the documents' own vocabulary.
- Do not create types for generic things every document has (pages, sections, dates on their own) unless the documents are about them.
- The prompt tells an extractor what matters in this library: which entities and relations to focus on and how this library's documents name them. Keep it under 150 words. Do not mention output format, JSON, evidence rules or confidence scores; those are fixed elsewhere.
- The summary says in one or two sentences what this library contains and what it can answer.

Return only JSON:
{"summary": "...",
 "entity_types": [{"name": "...", "description": "...", "examples": ["..."]}],
 "predicates": [{"name": "...", "description": "...", "source_types": ["..."], "target_types": ["..."]}],
 "prompt": "..."}"""


def _plain(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(getattr(obj, "__dict__", {}))


async def _find_existing(client: Any, max_pages: int = 3) -> Optional[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    for page in range(max_pages):
        batch = [_plain(a) for a in await client.agents.list_async(page=page, page_size=100) or []]
        found += [a for a in batch if (a.get("metadata") or {}).get("system") == ARCHITECT_KEY]
        if len(batch) < 100:
            break
    found.sort(key=lambda a: str(a.get("created_at") or ""))
    return found[0] if found else None


async def ensure_agent(client: Any, reset: bool = False) -> Optional[Dict[str, Any]]:
    from app.rag import scope, store

    reg = store.get_system_agent(ARCHITECT_KEY)
    if reg:
        try:
            await client.agents.get_async(agent_id=reg["agent_id"])
        except Exception:  # noqa: BLE001
            store.clear_system_agent(ARCHITECT_KEY)
            reg = None
    if reg and reset:
        await client.agents.update_async(reg["agent_id"], instructions=ARCHITECT_INSTRUCTIONS,
                                         completion_args={"temperature": _TEMPERATURE},
                                         metadata=dict(ARCHITECT_METADATA))
        scope.invalidate(reg["agent_id"])
        return reg
    if reg:
        return reg
    existing = await _find_existing(client)
    if existing:
        return store.set_system_agent(ARCHITECT_KEY, existing["id"], existing.get("name") or ARCHITECT_NAME,
                                      existing.get("model"))
    agent = _plain(await client.agents.create_async(
        name=ARCHITECT_NAME, model=settings.ORCHESTRATOR_MODEL, instructions=ARCHITECT_INSTRUCTIONS,
        description="Proposes the entity types and relations for a document library's knowledge graph. "
                    "Platform-owned — cannot be deleted.",
        metadata=dict(ARCHITECT_METADATA), completion_args={"temperature": _TEMPERATURE}, tools=[]))
    return store.set_system_agent(ARCHITECT_KEY, agent["id"], ARCHITECT_NAME, agent.get("model"))


async def attach_library(client: Any, agent_id: str, library_id: str) -> bool:
    """Best effort: accumulate the library on the architect's single document_library tool."""
    from app.rag import scope

    try:
        agent = _plain(await client.agents.get_async(agent_id=agent_id))
        tools = [_plain(t) if not isinstance(t, str) else t for t in agent.get("tools") or []]
        lib_tool = next((t for t in tools if isinstance(t, dict) and t.get("type") == "document_library"), None)
        if lib_tool is None:
            tools.append({"type": "document_library", "library_ids": [library_id]})
        elif library_id in (lib_tool.get("library_ids") or []):
            return False
        else:
            lib_tool["library_ids"] = list(lib_tool.get("library_ids") or []) + [library_id]
        await client.agents.update_async(agent_id, tools=tools)
        scope.invalidate(agent_id)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.info("Architect library attach skipped: %s", exc)
        return False


async def _sample_library(client: Any, library_id: str) -> List[Dict[str, Any]]:
    from app.rag import store

    docs = store.list_documents(library_id)
    docs.sort(key=lambda d: d["status"] in ("failed", "unsupported"))
    samples: List[Dict[str, Any]] = []
    for d in docs:
        if len(samples) >= SAMPLE_DOCUMENTS:
            break
        try:
            content = await client.libraries.documents.text_content_async(library_id, d["provider_doc_id"])
            text = str((content.get("text") if hasattr(content, "get") else getattr(content, "text", "")) or "")
        except Exception:  # noqa: BLE001
            continue
        if text.strip():
            samples.append({"id": d["id"], "name": d["filename"], "text": text[:SAMPLE_CHARS]})
    return samples


def _parse(text: str) -> Dict[str, Any]:
    s = (text or "").strip()
    m = re.match(r"^```[a-zA-Z]*\s*(.*?)\s*```$", s, re.S)
    if m:
        s = m.group(1)
    try:
        data = json.loads(s)
    except ValueError:
        m = re.search(r"\{.*\}", s, re.S)
        try:
            data = json.loads(m.group(0)) if m else {}
        except ValueError:
            data = {}
    return data if isinstance(data, dict) else {}


def _message_text(result: Any) -> str:
    res = _plain(result)
    choice = (res.get("choices") or [{}])[0]
    choice = _plain(choice)
    msg = choice.get("message")
    if not msg and choice.get("messages"):
        msg = choice["messages"][-1]
    msg = _plain(msg)
    content = msg.get("content")
    if isinstance(content, list):
        return "".join(str(_plain(c).get("text") or "") for c in content)
    return str(content or "")


async def propose(client: Any, library_id: str, library_name: str = "") -> Dict[str, Any]:
    from app.rag import library_ontology, timeline

    reg = await ensure_agent(client)
    agent_id = reg["agent_id"] if reg else None
    trace_id = timeline.start("ingest", f"library:{library_id}")
    with timeline.stage("sample_documents") as st:
        samples = await _sample_library(client, library_id)
        st.set(documents=len(samples))
    if not samples:
        raise ValueError("This library has no readable document text yet. Upload a document and let it finish "
                         "indexing, then propose an ontology.")
    if agent_id:
        await attach_library(client, agent_id, library_id)
    excerpts = "\n\n".join(f'--- Document: "{s["name"]}" ---\n{s["text"]}' for s in samples)
    user = f'Library: "{library_name or library_id}"\n\nExcerpts from its documents:\n\n{excerpts}'
    with timeline.stage("design_schema", meta={"agent_id": agent_id}) as st:
        messages = [{"role": "user", "content": user}]
        if agent_id:
            result = await client.agents.complete_async(agent_id=agent_id, messages=messages,
                                                        response_format={"type": "json_object"},
                                                        timeout_ms=_TIMEOUT_MS)
        else:
            result = await client.chat.complete_async(
                model=settings.ORCHESTRATOR_MODEL, temperature=_TEMPERATURE, timeout_ms=_TIMEOUT_MS,
                response_format={"type": "json_object"},
                messages=[{"role": "system", "content": ARCHITECT_INSTRUCTIONS}] + messages)
        data = _parse(_message_text(result))
        st.set(types=len(data.get("entity_types") or []), predicates=len(data.get("predicates") or []))
    if not data.get("entity_types"):
        raise ValueError("The architect could not design a schema from these documents. Try again, or write the "
                         "types and predicates by hand.")
    draft = library_ontology.save_draft(library_id, data.get("entity_types"), data.get("predicates"),
                                        prompt=data.get("prompt"), summary=data.get("summary"),
                                        source_document_ids=[s["id"] for s in samples],
                                        model=(reg or {}).get("model") or settings.ORCHESTRATOR_MODEL)
    return {**draft, "trace_id": trace_id}


def status() -> Dict[str, Any]:
    from app.rag import store

    reg = store.get_system_agent(ARCHITECT_KEY) or {}
    return {"agent_id": reg.get("agent_id"), "name": reg.get("name") or ARCHITECT_NAME, "model": reg.get("model"),
            "protected": True}


def is_protected(agent_id: Optional[str]) -> bool:
    if not agent_id:
        return False
    from app.rag import store

    return agent_id in store.system_agent_ids()
