"""The five independent agent decisions that run concurrently in the ``agent_facets``
ParallelGroup: tools, connectors, libraries and knowledge graph, model and temperature,
and identity (tier, name, description). Each validates its choice against the real
inventory.

Invented ids fail agent creation far from their cause, so every id is validated here.
``document_library`` and ``search_domain_knowledge`` are owned by the library layer;
offering them to tool selection let two concurrent layers disagree. Tier and name are
one decision (the naming convention depends on the tier). No branch reads another's
output. Tools and connectors are equipped separately, each by its own facet, because
the facets run concurrently and one would overwrite the other's assignment.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Tuple

from app.core.context import PipelineContext
from app.core.decision import AgentDecisionLayer

logger = logging.getLogger(__name__)

_VALID_TIERS = {"foundation", "domain", "use_case"}
_LIBRARY_OWNED_KEYS = {"document_library", "search_domain_knowledge"}


def _inventory(ctx: PipelineContext) -> Dict[str, Any]:
    from app.layers.agent.inventory_layer import INVENTORY_KEY

    inv = ctx.metadata.get(INVENTORY_KEY)
    return inv if isinstance(inv, dict) else {}


def _requirements_block(ctx: PipelineContext) -> str:
    return ctx.requirements.as_prompt_block() if ctx.requirements is not None else "{}"


def _kept(selected: Any, valid: Iterable[str], what: str) -> List[str]:
    allowed = set(valid or [])
    out: List[str] = []
    dropped = 0
    for s in selected if isinstance(selected, list) else []:
        key = s if isinstance(s, str) else (s.get("id") if isinstance(s, dict) else None)
        if key in allowed:
            if key not in out:
                out.append(key)
        else:
            dropped += 1
    if dropped:
        logger.info("Dropped %d invented %s", dropped, what)
    return out


def _equip(ctx: PipelineContext, tools: bool = False, connectors: bool = False) -> None:
    from app.build_prereqs import apply as prereq_apply

    try:
        added = prereq_apply.equip_agent_spec(ctx, ctx.agent_spec, tools=tools, connectors=connectors)
        if added:
            logger.info("Prerequisite choices added: %s", ", ".join(added))
    except Exception as exc:  # noqa: BLE001
        logger.warning("prerequisite equipment failed: %s", exc)


def _why(data: Dict[str, Any], key: str) -> Dict[str, str]:
    raw = data.get(key)
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def _rationale(ctx: PipelineContext, key: str, text: Any) -> None:
    ctx.agent_spec.rationale = {**(ctx.agent_spec.rationale or {}), key: str(text or "")[:1000]}


class ToolSelectionLayer(AgentDecisionLayer):
    name = "tool_selection"
    label = "Choose tools"
    phase = "tool selection"
    tier = "fast"
    uses_prerequisites = True
    process_view = "agent_tools"
    status_message = "Choosing tools…"

    def _keys(self, ctx: PipelineContext) -> List[str]:
        from app.services import tool_registry

        keys = _inventory(ctx).get("tool_keys") or list(tool_registry.AVAILABLE_TOOL_KEYS)
        return [k for k in keys if k not in _LIBRARY_OWNED_KEYS]

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.prompts_decisions import TOOL_SELECTION_SYSTEM_PROMPT, TOOL_SELECTION_USER_PROMPT
        from app.safety import apply as safety

        inv = _inventory(ctx)
        return safety.apply(TOOL_SELECTION_SYSTEM_PROMPT, "tool_selection"), TOOL_SELECTION_USER_PROMPT.format(
            requirements=_requirements_block(ctx), tool_descriptions=inv.get("tool_descriptions") or "",
            tool_keys=", ".join(self._keys(ctx)), user_query=ctx.query)

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        ctx.agent_spec.tools = _kept(data.get("tools"), self._keys(ctx), "tools")
        _rationale(ctx, "tools", data.get("reasoning"))
        ctx.metadata["facet_tools_justification"] = _why(data, "per_tool_justification")
        _equip(ctx, tools=True)

    def fallback(self, ctx: PipelineContext) -> None:
        ctx.agent_spec.tools = []
        _equip(ctx, tools=True)


class ConnectorSelectionLayer(AgentDecisionLayer):
    name = "connector_selection"
    label = "Choose connectors"
    phase = "connector selection"
    tier = "fast"
    uses_prerequisites = True
    process_view = "agent_connectors"
    status_message = "Choosing connectors…"

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.prompts_decisions import CONNECTOR_SELECTION_SYSTEM_PROMPT, CONNECTOR_SELECTION_USER_PROMPT

        inv = _inventory(ctx)
        return CONNECTOR_SELECTION_SYSTEM_PROMPT, CONNECTOR_SELECTION_USER_PROMPT.format(
            requirements=_requirements_block(ctx), connector_descriptions=inv.get("connector_descriptions") or "",
            connector_ids=", ".join(inv.get("connector_ids") or []) or "(none)", user_query=ctx.query)

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        valid = _inventory(ctx).get("connector_ids") or []
        ctx.agent_spec.connectors = _kept(data.get("connectors"), valid, "connectors")
        _rationale(ctx, "connectors", data.get("reasoning"))
        _equip(ctx, connectors=True)
        chosen = set(c if isinstance(c, str) else c.get("id") for c in ctx.agent_spec.connectors or [])
        ctx.metadata["facet_write_risk"] = [c for c in data.get("write_risk") or [] if c in chosen]
        ctx.metadata["facet_connector_justification"] = _why(data, "per_connector_justification")

    def fallback(self, ctx: PipelineContext) -> None:
        ctx.agent_spec.connectors = []
        _equip(ctx, connectors=True)


class LibrarySelectionLayer(AgentDecisionLayer):
    name = "library_selection"
    label = "Choose document libraries"
    phase = "library selection"
    tier = "fast"
    process_view = "agent_libraries"
    status_message = "Choosing document libraries…"

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.prompts_decisions import LIBRARY_SELECTION_SYSTEM_PROMPT, LIBRARY_SELECTION_USER_PROMPT

        inv = _inventory(ctx)
        return LIBRARY_SELECTION_SYSTEM_PROMPT, LIBRARY_SELECTION_USER_PROMPT.format(
            requirements=_requirements_block(ctx), library_descriptions=inv.get("library_descriptions") or "",
            library_ids=", ".join(inv.get("library_ids") or []) or "(none)", user_query=ctx.query)

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        spec = ctx.agent_spec
        spec.document_library_ids = _kept(data.get("document_library_ids"), _inventory(ctx).get("library_ids") or [],
                                          "libraries")
        spec.knowledge_graph = bool(data.get("knowledge_graph"))
        lib = data.get("create_library")
        if not spec.document_library_ids and isinstance(lib, dict) and str(lib.get("name") or "").strip():
            spec.requested_library = {"name": str(lib["name"]).strip()[:100],
                                      "description": str(lib.get("description") or "")[:500]}
        _rationale(ctx, "libraries", data.get("reasoning"))

    def fallback(self, ctx: PipelineContext) -> None:
        ctx.agent_spec.document_library_ids = []
        ctx.agent_spec.knowledge_graph = False


class ModelSelectionLayer(AgentDecisionLayer):
    name = "model_selection"
    label = "Choose the model"
    phase = "model selection"
    tier = "fast"
    status_message = "Choosing the model…"

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.prompts_decisions import MODEL_SELECTION_SYSTEM_PROMPT, MODEL_SELECTION_USER_PROMPT

        req = ctx.requirements
        caps = {"complexity": req.complexity, "modality": req.modality, "task_type": req.task_type} if req else {}
        return MODEL_SELECTION_SYSTEM_PROMPT, MODEL_SELECTION_USER_PROMPT.format(
            requirements=_requirements_block(ctx), capabilities=caps, user_query=ctx.query)

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        from app.config import resolve_agent_model

        ctx.agent_spec.model = resolve_agent_model(data.get("tier") or data.get("model"))
        try:
            ctx.agent_spec.temperature = max(0.0, min(1.0, float(data.get("temperature", 0.3))))
        except (TypeError, ValueError):
            ctx.agent_spec.temperature = 0.3
        _rationale(ctx, "model", data.get("reasoning"))

    def fallback(self, ctx: PipelineContext) -> None:
        from app.config import settings

        ctx.agent_spec.model = settings.DEFAULT_AGENT_MODEL
        ctx.agent_spec.temperature = 0.3


class IdentityLayer(AgentDecisionLayer):
    name = "identity"
    label = "Name the agent"
    phase = "identity"
    tier = "fast"
    process_view = "agent_identity"
    status_message = "Naming the agent…"

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.prompts_decisions import IDENTITY_SYSTEM_PROMPT, IDENTITY_USER_PROMPT

        req = ctx.requirements
        caps = {"intent": req.intent, "deliverable": req.deliverable, "domain": req.domain} if req else {}
        return IDENTITY_SYSTEM_PROMPT, IDENTITY_USER_PROMPT.format(
            requirements=_requirements_block(ctx), capabilities=caps, existing_agents="(not listed)",
            user_query=ctx.query)

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        spec = ctx.agent_spec
        tier = data.get("tier") if data.get("tier") in _VALID_TIERS else "domain"
        spec.tier = ctx.tier if ctx.tier in _VALID_TIERS else tier
        spec.agent_name = str(data.get("agent_name") or "Dynamic Agent")[:100]
        spec.description = str(data.get("description") or "")[:500]
        _rationale(ctx, "identity", data.get("reasoning"))

    def fallback(self, ctx: PipelineContext) -> None:
        req = ctx.requirements
        domain = (req.domain if req else "") or "general"
        ctx.agent_spec.tier = ctx.tier if ctx.tier in _VALID_TIERS else "domain"
        ctx.agent_spec.agent_name = f"{domain.strip().title()} Assistant"[:100]
        ctx.agent_spec.description = ((req.deliverable if req else "") or "Assists with the user's request.")[:500]
