"""Put a workflow in front of the Playground.

Creates (or reuses) a "gateway" agent with ``deployment_chat=True`` in the agent
registry. The agent collects the workflow's inputs conversationally and triggers the
run through the ``trigger_workflow_execution`` function tool.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

from app.config import settings

logger = logging.getLogger(__name__)

_TRIGGER_TOOL: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "trigger_workflow_execution",
        "description": "Triggers the workflow execution with the collected user inputs. Call this once all required "
                       "inputs have been gathered.",
        "parameters": {
            "type": "object",
            "properties": {"inputs": {"type": "object", "description": "The collected workflow inputs."}},
            "required": ["inputs"],
        },
    },
}


def _plain(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(getattr(obj, "__dict__", {}))


def _display(workflow_name: str) -> str:
    return (workflow_name or "workflow").replace("_", " ").replace("-", " ").strip().title()


def _build_input_schema_desc(input_schema: Optional[Dict[str, Any]]) -> str:
    props = (input_schema or {}).get("properties") or {}
    if not props:
        return "*(No inputs required — the workflow can run immediately.)*"
    lines = []
    for name, spec in props.items():
        spec = spec or {}
        lines.append(f"- **{name}** ({spec.get('type') or 'string'}): {spec.get('description') or ''}".rstrip())
    return "\n".join(lines)


def get_chat_url(agent_id: str) -> str:
    host = (settings.PUBLIC_HOST or "localhost").rstrip("/")
    host = host.split("://", 1)[-1]
    return f"https://{host}/playground?agent={agent_id}"


async def create_conversational_agent(client: Any, workflow_name: str, description: Optional[str] = None,
                                      input_schema: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from app import prompts
    from app.rules import apply as rules_apply

    display = _display(workflow_name)
    agent_name = f"[Workflow] {display}"
    try:
        existing = await client.agents.list_async(page=0, page_size=200)
        for a in existing or []:
            a = _plain(a)
            if a.get("name") == agent_name:
                return {"agent_id": a.get("id"), "agent_name": agent_name, "chat_url": get_chat_url(a.get("id")),
                        "is_new": False}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not list agents to reuse a gateway: %s", exc)

    desc = description or f"A multi-step automated pipeline: {display}"
    instructions = prompts.CONVERSATIONAL_GATEWAY_SYSTEM_PROMPT + "\n\n" + prompts.CONVERSATIONAL_GATEWAY_USER_PROMPT.format(
        workflow_display_name=display, workflow_name=workflow_name, workflow_description=desc,
        input_schema_desc=_build_input_schema_desc(input_schema))
    model = settings.ORCHESTRATOR_MODEL
    prepared = await asyncio.to_thread(rules_apply.prepare_agent, model, instructions, [], [], None, None, "pipeline")
    model = prepared.model or model
    fields: Dict[str, Any] = {
        "model": model, "name": agent_name, "description": desc, "instructions": instructions,
        "tools": [_TRIGGER_TOOL],
        "metadata": {"workflow_name": workflow_name, "source": "conversational_workflow_service",
                     "type": "workflow_gateway"},
    }
    if prepared.guardrails:
        from app.services.agent_service import build_guardrails

        fields["guardrails"] = build_guardrails([prepared.guardrails])
    try:
        fields["deployment_chat"] = True
    except Exception:  # noqa: BLE001 - kept for older SDKs that rejected the keyword
        pass
    try:
        agent = _plain(await client.agents.create_async(**fields))
    except Exception as exc:
        logger.error("Could not create the gateway agent for %s: %s", workflow_name, exc)
        raise
    agent_id = agent.get("id")
    await asyncio.to_thread(rules_apply.finish_agent, agent_id, prepared, None, "ai")
    try:
        from app.catalog import tagging

        await asyncio.to_thread(tagging.annotate_agent, agent_id, agent_name, desc, instructions, "use_case",
                                workflow_name)
    except Exception as exc:  # noqa: BLE001
        logger.debug("gateway annotation skipped: %s", exc)
    return {"agent_id": agent_id, "agent_name": agent_name, "chat_url": get_chat_url(agent_id), "is_new": True}


async def publish_as_chat(client: Any, workflow_name: str, description: Optional[str] = None,
                          input_schema: Optional[Dict[str, Any]] = None,
                          existing_agent_id: Optional[str] = None) -> Dict[str, Any]:
    if existing_agent_id:
        try:
            agent = _plain(await client.agents.update_async(existing_agent_id, deployment_chat=True))
            return {"agent_id": existing_agent_id, "agent_name": agent.get("name"),
                    "chat_url": get_chat_url(existing_agent_id), "is_new": False}
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not publish agent %s as chat (%s); creating a gateway", existing_agent_id, exc)
    return await create_conversational_agent(client, workflow_name, description, input_schema)
