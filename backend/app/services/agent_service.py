"""Agent registry wrapper.

Lists, gets, creates, updates and deletes agents through the AI client
(``client.agents.*`` -> ``providers.google.agent_registry``). Applies the governance
rules at creation and on every edit, builds the guardrail dicts, resolves each agent's
tier, mirrors classifications into the concept store, and keeps tools, libraries,
connectors and the knowledge tool in one ``tools`` array.

``_V1_THRESHOLD_FIELDS`` / ``_V2_THRESHOLD_FIELDS`` are the source of truth that
``providers/google/safety.py`` imports.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Iterable, List, Optional, Set

from app.config import map_model_name, settings
from app.exceptions import AgentNotFoundError, ProviderAPIError

logger = logging.getLogger(__name__)

_V1_THRESHOLD_FIELDS = ("sexual", "hate_and_discrimination", "violence_and_threats",
                        "dangerous_and_criminal_content", "selfharm", "health", "financial", "law", "pii")
_V2_THRESHOLD_FIELDS = ("sexual", "hate_and_discrimination", "violence_and_threats", "dangerous", "criminal",
                        "selfharm", "health", "financial", "law", "pii", "jailbreaking")

TIERS = ("foundation", "domain", "use_case")
DEFAULT_TIER = "domain"
_FOUNDATION_KEYWORDS = ("jailbreak", "moderation", "moderator", "guardrail", "topic_control", "reviewer",
                        "review_agent", "output_moderation", "final_response_generation",
                        "final_response_generator", "safety", "routing")
_USE_CASE_KEYWORDS = ("mortgage", "vehicle_finance", "vehicle_loan", "car_loan", "personal_loan", "insurance",
                      "home_loan", "auto_loan", "credit_card")
_COMPLETION_KEYS = ("temperature", "top_p", "max_tokens", "random_seed", "presence_penalty", "frequency_penalty",
                    "reasoning_effort", "stop", "response_format")

_classification_tasks: Set[asyncio.Task] = set()


def _plain(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(getattr(obj, "__dict__", {}))


def _status_of(exc: Exception) -> int:
    return int(getattr(exc, "status", None) or getattr(exc, "status_code", None) or 502)


def _provider_error(action: str, exc: Exception) -> Exception:
    if isinstance(exc, (ProviderAPIError, AgentNotFoundError)):
        return exc
    status = _status_of(exc)
    status = status if 400 <= status < 500 else (503 if status == 503 else 502)
    msg = getattr(exc, "message", None) or str(exc)
    return ProviderAPIError(f"Failed to {action}: {msg}", status)


# --------------------------------------------------------------------------- tools array
def _tool_key(tool: Any) -> Optional[str]:
    t = _plain(tool)
    ttype = t.get("type")
    if ttype == "function":
        return (t.get("function") or {}).get("name")
    if ttype == "connector":
        return None
    return ttype


def _keep_tools(tools: Iterable[Any], keys: Iterable[str]) -> List[Dict[str, Any]]:
    wanted = set(keys or [])
    return [_plain(t) for t in tools or [] if _tool_key(t) in wanted]


async def _current_attachments(client: Any, agent_id: str) -> Dict[str, Any]:
    try:
        agent = _plain(await client.agents.get_async(agent_id))
    except Exception:  # noqa: BLE001
        return {"tools": [], "document_library_ids": [], "connectors": []}
    return _attachments_of(agent)


current_attachments = _current_attachments


def _attachments_of(agent: Dict[str, Any]) -> Dict[str, Any]:
    from app.services.connector_service import extract_connector_refs

    keys: List[str] = []
    libs: List[str] = []
    for raw in agent.get("tools") or []:
        t = _plain(raw)
        if t.get("type") == "document_library":
            for lid in t.get("library_ids") or []:
                if lid not in libs:
                    libs.append(lid)
            if "document_library" not in keys:
                keys.append("document_library")
            continue
        key = _tool_key(t)
        if key and key not in keys:
            keys.append(key)
    return {"tools": keys, "document_library_ids": libs, "connectors": extract_connector_refs(agent.get("tools"))}


def _connector_ids(connectors: Iterable[Any]) -> List[str]:
    out = []
    for c in connectors or []:
        cid = c if isinstance(c, str) else (_plain(c).get("connector_id") or _plain(c).get("id"))
        if cid:
            out.append(cid)
    return out


def _filter_connectors(connectors: Iterable[Any], keep_ids: Iterable[str]) -> List[Any]:
    keep = set(keep_ids or [])
    return [c for c in connectors or [] if (c if isinstance(c, str) else
                                            (_plain(c).get("connector_id") or _plain(c).get("id"))) in keep]


# --------------------------------------------------------------------------- guardrails
def _moderation_config(raw: Dict[str, Any], v2: bool) -> Optional[Dict[str, Any]]:
    raw = _plain(raw)
    valid = _V2_THRESHOLD_FIELDS if v2 else _V1_THRESHOLD_FIELDS
    thresholds = raw.get("custom_category_thresholds") or {}
    clean = {k: float(v) for k, v in thresholds.items()
             if k in valid and isinstance(v, (int, float)) and not isinstance(v, bool)}
    cfg: Dict[str, Any] = {}
    if raw.get("model_name"):
        cfg["model_name"] = raw["model_name"]
    if raw.get("action"):
        cfg["action"] = raw["action"]
    if raw.get("ignore_other_categories"):
        cfg["ignore_other_categories"] = True
    if clean:
        cfg["custom_category_thresholds"] = clean
    return cfg or None


def _build_guardrails(guardrails: Optional[Iterable[Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for g in guardrails or []:
        g = _plain(g)
        entry: Dict[str, Any] = {}
        if g.get("moderation_llm_v2") is not None:
            cfg = _moderation_config(g["moderation_llm_v2"], True)
            if cfg:
                entry["moderation_llm_v2"] = cfg
        elif g.get("moderation_llm_v1") is not None:
            cfg = _moderation_config(g["moderation_llm_v1"], False)
            if cfg:
                entry["moderation_llm_v1"] = cfg
        if not entry:
            continue  # nothing set
        if g.get("block_on_error") is not None:
            entry["block_on_error"] = bool(g["block_on_error"])
        out.append(entry)
    return out


build_guardrails = _build_guardrails


def _first_guardrail(guardrails: Optional[Iterable[Any]]) -> Optional[Dict[str, Any]]:
    items = [_plain(g) for g in guardrails or []]
    return items[0] if items else None


# --------------------------------------------------------------------------- tiers
def _infer_tier(name: str, instructions: str = "") -> str:
    low = (name or "").lower()
    text = f"{low} {(instructions or '').lower()}"
    if any(k in text for k in _FOUNDATION_KEYWORDS):
        return "foundation"
    if any(k in low for k in _USE_CASE_KEYWORDS):
        return "use_case"
    return DEFAULT_TIER


def _annotated_tier(agent_id: str) -> Optional[str]:
    try:
        from app.catalog import store as catalog_store

        return catalog_store.tier_for_agent(agent_id)
    except Exception:  # noqa: BLE001
        return None


def resolve_tier(agent: Dict[str, Any], explicit: Optional[str] = None,
                 annotated: Optional[str] = None) -> str:
    tier = explicit or (agent.get("metadata") or {}).get("tier")
    if tier in TIERS:
        return tier
    if annotated is None and agent.get("id"):
        annotated = _annotated_tier(agent["id"])
    if annotated in TIERS:
        return annotated
    return _infer_tier(agent.get("name") or "", agent.get("instructions") or "")


def record_agent_annotations(agent_id: str, data: Dict[str, Any], source: str = "user") -> None:
    """Best effort: mirror tier, domains, capabilities and data classes into the concept store."""
    try:
        from app.catalog import store as catalog_store

        tier = data.get("tier")
        if tier:
            catalog_store.set_annotations("agent", agent_id, "has_tier", [f"agent_tier.{tier}"], source)
        for key, predicate in (("domains", "serves_domain"), ("capabilities", "requires_capability"),
                               ("data_classes", "handles_data_class")):
            if key in data and data[key] is not None:
                catalog_store.set_annotations("agent", agent_id, predicate, list(data[key] or []), source)
    except Exception as exc:  # noqa: BLE001
        logger.debug("agent annotations for %s skipped: %s", agent_id, exc)


def schedule_classification(client: Any, subject_type: str, subject_id: str, name: str = "",
                            description: str = "", instructions: str = "") -> None:
    """Start LLM classification in the background; never blocks, never raises."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    try:
        from app.catalog import tagging

        async def _run() -> None:
            try:
                res = tagging.classify_and_apply(client, subject_type, subject_id, name=name,
                                                 description=description, instructions=instructions)
                if asyncio.iscoroutine(res):
                    await res
            except Exception as exc:  # noqa: BLE001
                logger.debug("classification of %s %s failed: %s", subject_type, subject_id, exc)

        task = loop.create_task(_run())
        _classification_tasks.add(task)
        task.add_done_callback(_classification_tasks.discard)
    except Exception as exc:  # noqa: BLE001
        logger.debug("classification not scheduled: %s", exc)


# --------------------------------------------------------------------------- reads
def _has_knowledge_graph(tools: Iterable[Any]) -> bool:
    from app.services.tool_registry import DOMAIN_SEARCH_TOOL

    return any(_tool_key(t) == DOMAIN_SEARCH_TOOL for t in tools or [])


def _completion(agent: Dict[str, Any]) -> Dict[str, Any]:
    args = agent.get("completion_args") or {}
    return {k: args.get(k) for k in _COMPLETION_KEYS if args.get(k) is not None}


def _is_protected(agent: Dict[str, Any], protected_ids: Set[str]) -> bool:
    return agent.get("id") in protected_ids or str((agent.get("metadata") or {}).get("protected")).lower() == "true"


def _protected_ids() -> Set[str]:
    try:
        from app.rag import store as rag_store

        return set(rag_store.system_agent_ids() or [])
    except Exception:  # noqa: BLE001
        return set()


def _summary(agent: Dict[str, Any], tier: str, protected_ids: Set[str]) -> Dict[str, Any]:
    from app.services.connector_service import extract_connector_refs

    tools = agent.get("tools") or []
    return {
        "id": agent.get("id"), "name": agent.get("name"), "model": agent.get("model"),
        "description": agent.get("description") or "", "instructions": agent.get("instructions") or "",
        "tools": tools, "connectors": extract_connector_refs(tools), "created_at": agent.get("created_at"),
        "protected": _is_protected(agent, protected_ids), "knowledge_graph": _has_knowledge_graph(tools),
        "tier": tier, "completion_args": _completion(agent), **_completion(agent),
    }


async def list_agents(client: Any, page: int = 0, page_size: int = 100) -> Dict[str, Any]:
    try:
        raw = await client.agents.list_async(page=page, page_size=page_size)
    except Exception as exc:  # noqa: BLE001
        raise _provider_error("list agents", exc) from exc
    agents = [_plain(a) for a in (raw or [])]
    tiers: Dict[str, str] = {}
    try:
        from app.catalog import store as catalog_store

        tiers = catalog_store.tiers_for_agents([a.get("id") for a in agents]) or {}
    except Exception:  # noqa: BLE001
        tiers = {}
    protected = _protected_ids()
    items = [_summary(a, resolve_tier(a, annotated=tiers.get(a.get("id")) or ""), protected) for a in agents]
    total_pages = page + 1 if len(agents) < page_size else page + 2
    return {"agents": items, "items": items, "page": page, "page_size": page_size, "total_pages": total_pages}


async def get_agent(client: Any, agent_id: str) -> Dict[str, Any]:
    try:
        agent = _plain(await client.agents.get_async(agent_id))
    except Exception as exc:  # noqa: BLE001
        if _status_of(exc) == 404:
            raise AgentNotFoundError(agent_id) from exc
        raise _provider_error("get agent", exc) from exc
    logger.info("Agent %s tools=%s instructions=%r", agent_id,
                [_tool_key(t) for t in agent.get("tools") or []], (agent.get("instructions") or "")[:200])
    out = _summary(agent, resolve_tier(agent), _protected_ids())
    out["guardrails"] = agent.get("guardrails") or []
    out["metadata"] = agent.get("metadata") or {}
    out["document_library_ids"] = _attachments_of(agent)["document_library_ids"]
    return out


# --------------------------------------------------------------------------- writes
def _completion_args(data: Dict[str, Any]) -> Dict[str, Any]:
    args = dict(data.get("completion_args") or {})
    for k in _COMPLETION_KEYS:
        if data.get(k) is not None:
            args[k] = data[k]
    return args


def _rule_block(prepared: Any) -> None:
    if prepared is not None and prepared.blocked:
        raise ProviderAPIError(f"Blocked by rules — {prepared.block_message()}", 422)


async def create_agent(client: Any, data: Dict[str, Any]) -> Dict[str, Any]:
    from app.rag import rag_tools
    from app.rules import apply as rules_apply
    from app.services.tool_registry import get_tools

    model = map_model_name(data.get("model") or settings.DEFAULT_AGENT_MODEL)
    name = data.get("name") or "Agent"
    instructions = data.get("instructions") or "You are a helpful assistant."
    lib_ids = list(data.get("document_library_ids") or [])
    keys = list(data.get("tools") or [])
    if not keys and lib_ids:
        keys = ["document_library"]
    connectors = list(data.get("connectors") or [])
    guardrails = list(data.get("guardrails") or [])

    prepared = await asyncio.to_thread(rules_apply.prepare_agent, model, instructions, keys,
                                       _connector_ids(connectors), _first_guardrail(guardrails),
                                       data.get("rules"), "manual")
    _rule_block(prepared)
    model = prepared.model or model
    keys = [k for k in prepared.tool_keys if isinstance(k, str)]
    connectors = _filter_connectors(connectors, prepared.connector_ids)
    if prepared.guardrails:
        guardrails = [prepared.guardrails] + guardrails[1:]

    keys = rag_tools.with_rag_tools(keys, lib_ids, bool(data.get("knowledge_graph")))
    tools = get_tools(keys, lib_ids, connectors)
    tier = data.get("tier")
    metadata = dict(data.get("metadata") or {})
    if tier:
        metadata["tier"] = tier
    fields: Dict[str, Any] = {"model": model, "name": name, "instructions": instructions,
                              "description": data.get("description") or "", "tools": tools,
                              "completion_args": _completion_args(data), "metadata": metadata,
                              "guardrails": _build_guardrails(guardrails)}
    try:
        agent = _plain(await client.agents.create_async(**fields))
    except Exception as exc:  # noqa: BLE001
        raise _provider_error("create agent", exc) from exc
    agent_id = agent.get("id")
    record_agent_annotations(agent_id, data, data.get("annotation_source") or "user")
    outcomes = await asyncio.to_thread(rules_apply.finish_agent, agent_id, prepared, data.get("rules"))
    if not data.get("domains"):
        schedule_classification(client, "agent", agent_id, name, fields["description"], instructions)
    return {"id": agent_id, "name": agent.get("name"), "model": agent.get("model"), "rule_outcomes": outcomes}


async def _apply_update_rules(agent_id: str, agent: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
    """Re-run the creation rules on an edit; fix rules rewrite the edit's own parts."""
    from app.rules import apply as rules_apply
    from app.rules import store as rules_store

    current = _attachments_of(agent)
    keys = list(data["tools"]) if "tools" in data and data["tools"] is not None else current["tools"]
    connectors = list(data["connectors"]) if data.get("connectors") is not None else current["connectors"]
    guardrails = data.get("guardrails") if data.get("guardrails") is not None else agent.get("guardrails")
    try:
        selection = await asyncio.to_thread(rules_store.agent_assignments, agent_id)
    except Exception:  # noqa: BLE001
        selection = None
    prepared = await asyncio.to_thread(
        rules_apply.prepare_agent, data.get("model") or agent.get("model"),
        data.get("instructions") if data.get("instructions") is not None else agent.get("instructions") or "",
        keys, _connector_ids(connectors), _first_guardrail(guardrails), selection, "manual", agent_id)
    try:
        from app.rules import runtime as rules_runtime

        rules_runtime.record(prepared.outcomes, scope="agent", subject_id=agent_id)
    except Exception:  # noqa: BLE001
        pass
    _rule_block(prepared)
    out = dict(data)
    if prepared.model and prepared.model != (data.get("model") or agent.get("model")):
        out["model"] = prepared.model
    if "tools" in data and data["tools"] is not None:
        out["tools"] = [k for k in prepared.tool_keys if isinstance(k, str)]
    if data.get("connectors") is not None:
        out["connectors"] = _filter_connectors(connectors, prepared.connector_ids)
    if prepared.guardrails and prepared.guardrails != _first_guardrail(guardrails):
        rest = list(guardrails or [])[1:]
        out["guardrails"] = [prepared.guardrails] + rest
    return out


async def update_agent(client: Any, agent_id: str, data: Dict[str, Any], skip_rules: bool = False) -> Dict[str, Any]:
    from app.rag import rag_tools, scope
    from app.services.tool_registry import get_tools

    try:
        agent = _plain(await client.agents.get_async(agent_id))
    except Exception as exc:  # noqa: BLE001
        if _status_of(exc) == 404:
            raise AgentNotFoundError(agent_id) from exc
        raise _provider_error("get agent", exc) from exc
    data = dict(data or {})
    touches = any(data.get(k) is not None for k in ("model", "instructions", "tools", "connectors", "guardrails"))
    if touches and not skip_rules:
        data = await _apply_update_rules(agent_id, agent, data)

    fields: Dict[str, Any] = {}
    for key in ("name", "instructions", "description"):
        if data.get(key) is not None:
            fields[key] = data[key]
    if data.get("model"):
        fields["model"] = map_model_name(data["model"])
    if data.get("tier") is not None or data.get("metadata") is not None:
        metadata = dict(agent.get("metadata") or {})
        metadata.update(data.get("metadata") or {})
        if data.get("tier"):
            metadata["tier"] = data["tier"]
        fields["metadata"] = metadata
    completion = _completion_args(data)
    if completion:
        fields["completion_args"] = {**(agent.get("completion_args") or {}), **completion}
    if data.get("guardrails") is not None:
        fields["guardrails"] = _build_guardrails(data["guardrails"])  # an explicit list, even empty, replaces

    if any(k in data for k in ("tools", "document_library_ids", "connectors", "knowledge_graph")):
        current = _attachments_of(agent)
        keys = list(data["tools"]) if data.get("tools") is not None else current["tools"]
        lib_ids = list(data["document_library_ids"]) if data.get("document_library_ids") is not None \
            else current["document_library_ids"]
        connectors = list(data["connectors"]) if data.get("connectors") is not None else current["connectors"]
        kg = data["knowledge_graph"] if data.get("knowledge_graph") is not None \
            else _has_knowledge_graph(agent.get("tools"))
        if data.get("tools") is not None and lib_ids and "document_library" not in keys \
                and data.get("document_library_ids") is not None:
            keys.append("document_library")
        if data.get("document_library_ids") is not None and not lib_ids:
            keys = [k for k in keys if k != "document_library"]
        keys = rag_tools.with_rag_tools(keys, lib_ids, bool(kg))
        fields["tools"] = get_tools(keys, lib_ids, connectors)
        try:
            scope.invalidate(agent_id)
        except Exception:  # noqa: BLE001
            pass

    if fields:
        try:
            agent = _plain(await client.agents.update_async(agent_id, **fields))
        except Exception as exc:  # noqa: BLE001
            if _status_of(exc) == 404:
                raise AgentNotFoundError(agent_id) from exc
            raise _provider_error("update agent", exc) from exc
    sent = {k: data[k] for k in ("tier", "domains", "capabilities", "data_classes") if k in data}
    if sent:
        record_agent_annotations(agent_id, sent, data.get("annotation_source") or "user")
    return {"id": agent.get("id") or agent_id, "name": agent.get("name"), "model": agent.get("model")}


async def delete_agent(client: Any, agent_id: str) -> Dict[str, Any]:
    metadata: Dict[str, Any] = {}
    try:
        metadata = _plain(await client.agents.get_async(agent_id)).get("metadata") or {}
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.rag import optimizer

        protected = optimizer.is_protected(agent_id, metadata)
    except Exception:  # noqa: BLE001
        protected = agent_id in _protected_ids() or str(metadata.get("protected")).lower() == "true"
    if protected:
        raise ProviderAPIError(
            "This agent is part of the platform and cannot be deleted. The query optimiser preprocesses every "
            "knowledge-graph retrieval; edit its instructions if you need to change how it behaves.", 403)
    try:
        await client.agents.delete_async(agent_id)
    except Exception as exc:  # noqa: BLE001
        status = _status_of(exc)
        if status == 404:
            raise AgentNotFoundError(agent_id) from exc
        if status == 403:
            raise ProviderAPIError(f"Permission denied: you cannot delete agent {agent_id}.", 403) from exc
        raise _provider_error("delete agent", exc) from exc
    try:
        from app.workflow_inputs import documents as wf_documents

        await asyncio.to_thread(wf_documents.forget_agent, agent_id)
    except Exception as exc:  # noqa: BLE001
        logger.debug("run-input libraries of %s not forgotten: %s", agent_id, exc)
    return {"deleted": True, "id": agent_id}
