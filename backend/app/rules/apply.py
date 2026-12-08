"""The creation gate every agent-creation path calls.

``prepare_agent`` applies the creation-time rules to a configuration before it is sent;
``finish_agent`` stores the agent's rule selection and records the outcomes once the
agent exists. ``mode="pipeline"`` makes the engine correct designs (e.g. switch to an
approved model); ``mode="manual"`` refuses violations for agents a person made. Rule
failures are logged and the build continues.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

from app.rules import engine, runtime, store

logger = logging.getLogger(__name__)


@dataclass
class PreparedAgent:
    model: Optional[str] = None
    tool_keys: List[Any] = field(default_factory=list)
    connector_ids: List[str] = field(default_factory=list)
    guardrails: Optional[Dict[str, Any]] = None
    rules: List[Dict[str, Any]] = field(default_factory=list)
    outcomes: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def blocked(self) -> List[Dict[str, Any]]:
        return engine.blocking(self.outcomes)

    def block_message(self) -> str:
        return " ".join(f"{o.get('rule_name') or o.get('rule')}: {o.get('message')}" for o in self.blocked)

    def filter_connector_refs(self, refs: Iterable[Any]) -> List[Any]:
        keep = set(self.connector_ids)
        out = []
        for ref in refs or []:
            rid = ref.get("id") or ref.get("connector_id") if isinstance(ref, dict) else ref
            if rid in keep:
                out.append(ref)
        return out


def _selected_ids(selection: Optional[Iterable[Any]]) -> List[str]:
    out = []
    for item in selection or []:
        rid = item.get("rule_id") if isinstance(item, dict) else item
        if rid:
            out.append(str(rid))
    return out


def prepare_agent(model: Optional[str] = None, instructions: str = "", tool_keys: Optional[List[Any]] = None,
                  connector_ids: Optional[List[str]] = None, guardrails: Optional[Dict[str, Any]] = None,
                  selection: Optional[Iterable[Any]] = None, mode: str = "manual",
                  agent_id: Optional[str] = None) -> PreparedAgent:
    prepared = PreparedAgent(model=model, tool_keys=list(tool_keys or []), connector_ids=list(connector_ids or []),
                             guardrails=guardrails)
    try:
        rules = store.effective_rules("agent", _selected_ids(selection), subject_id=agent_id)
        config = {"model": model, "instructions": instructions or "", "tools": prepared.tool_keys,
                  "connectors": prepared.connector_ids, "guardrails": guardrails}
        fixed, outcomes = engine.check_agent_config(config, rules, mode)
        prepared.model = fixed.get("model") or model
        prepared.tool_keys = list(fixed.get("tools") or [])
        prepared.connector_ids = list(fixed.get("connectors") or [])
        prepared.guardrails = fixed.get("guardrails")
        prepared.rules = rules
        prepared.outcomes = outcomes
    except Exception as exc:  # noqa: BLE001 - never raises
        logger.warning("Creation rules could not be applied: %s", exc)
    return prepared


def finish_agent(agent_id: str, prepared: Optional[PreparedAgent], selection: Optional[Iterable[Any]] = None,
                 default_source: str = "user") -> List[Dict[str, Any]]:
    try:
        items = [i if isinstance(i, dict) else {"rule_id": i} for i in (selection or [])]
        store.set_agent_rules(agent_id, items, default_source)
        outcomes = list(prepared.outcomes) if prepared else []
        runtime.record(outcomes, scope="agent", subject_id=agent_id)
        return runtime.summarise(outcomes)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Rule selection for agent %s not stored: %s", agent_id, exc)
        return []
