"""LLM rule selection, shared by the chat pipeline, both workflow rule layers and the
"Suggest with AI" button. The model picks only from enabled, optional rules of the right
scope; invented rule ids are dropped (the same policy as invented tool keys). Every
knowledge block's refs (process, guidance, industry) are passed through so the caller
can record them. Never raises.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.rules import store

logger = logging.getLogger(__name__)


def _rules_block(rules: Iterable[Dict[str, Any]]) -> str:
    lines = [f"- {r['id']} / {r['name']} / {r.get('summary') or ''} / {r.get('description') or ''}" for r in rules or []]
    return "\n".join(lines) if lines else "None."


def build_prompt(scope: str, subject: str) -> Tuple[str, str]:
    from app import prompts_decisions as pd

    template = pd.AGENT_RULE_SELECTION_USER_PROMPT if scope == "agent" else pd.WORKFLOW_RULE_SELECTION_USER_PROMPT
    user = template.format(subject=subject, always_on=_rules_block(store.always_on_rules(scope)),
                           selectable=_rules_block(store.selectable_rules(scope)))
    return pd.RULE_SELECTION_SYSTEM_PROMPT, user


def parse_selection(data: Any, scope: str) -> Tuple[List[Dict[str, Any]], str]:
    data = data if isinstance(data, dict) else {}
    selectable = {r["id"]: r for r in store.selectable_rules(scope)}
    raw = data.get("selected") or data.get("rules") or []
    out: List[Dict[str, Any]] = []
    dropped: List[str] = []
    seen = set()
    for item in raw if isinstance(raw, list) else []:
        rid = item.get("rule_id") or item.get("id") if isinstance(item, dict) else item
        reason = item.get("reason") if isinstance(item, dict) else ""
        if rid not in selectable or rid in seen:
            if rid:
                dropped.append(str(rid))
            continue
        seen.add(rid)
        out.append({"rule_id": rid, "name": selectable[rid]["name"], "reason": str(reason or "")[:500], "source": "ai"})
    if dropped:
        logger.info("Rule selection dropped unknown or duplicate ids: %s", ", ".join(dropped))
    return out, str(data.get("reasoning") or "")


def agent_subject(name: Optional[str] = None, description: Optional[str] = None, tier: Optional[str] = None,
                  model: Optional[str] = None, domain: Optional[str] = None, tools: Optional[List[Any]] = None,
                  connectors: Optional[List[Any]] = None, document_libraries: Optional[List[Any]] = None,
                  instructions: Optional[str] = None, requirements: Any = None) -> str:
    return json.dumps({"name": name, "description": description, "tier": tier, "model": model, "domain": domain,
                       "tools": tools or [], "connectors": connectors or [],
                       "document_libraries": document_libraries or [],
                       "instructions_excerpt": (instructions or "")[:1500], "requirements": requirements},
                      indent=2, default=str)


def workflow_subject(definition: Any, goal: Optional[str] = None, guardrail_review: Optional[Dict[str, Any]] = None) -> str:
    d = definition.model_dump() if hasattr(definition, "model_dump") else dict(definition or {})
    steps = [{"id": s.get("id"), "type": s.get("type"), "description": s.get("description"),
              "agent_id": s.get("agent_id"), "connector_id": s.get("connector_id") or (s.get("config") or {}).get("connector_id"),
              "tool_name": s.get("tool_name") or (s.get("config") or {}).get("tool_name")} for s in d.get("steps") or []]
    subject: Dict[str, Any] = {"name": d.get("name"), "description": d.get("description"), "goal": goal,
                               "inputs": list((d.get("input_schema") or {}).get("properties", {}).keys())
                               if isinstance(d.get("input_schema"), dict) else d.get("inputs"),
                               "steps": steps}
    if guardrail_review:
        subject["safety_review"] = {"missing_gates": guardrail_review.get("missing_gates"),
                                    "data_exposure": guardrail_review.get("data_exposure")}
    return json.dumps(subject, indent=2, default=str)


async def select_rules(client: Any, scope: str, subject: str, phase: str = "rule_selection",
                       extra: str = "") -> Dict[str, Any]:
    if not store.selectable_rules(scope):
        return {"selected": [], "reasoning": "No optional rules are defined for this scope.", "decided": True}
    try:
        from app.config import settings
        from app.core.decision import decide, parse_json

        system, user = build_prompt(scope, subject)
        raw = await decide(client, settings.ORCHESTRATOR_MODEL, system, user + (extra or ""), phase=phase)
        data = parse_json(raw, {})
        selected, reasoning = parse_selection(data, scope)
        out: Dict[str, Any] = {"selected": selected, "reasoning": reasoning, "decided": True}
        if extra:
            for key in ("process_refs", "guidance_refs", "industry_refs"):
                out[key] = (data or {}).get(key) or []
        return out
    except Exception as exc:  # noqa: BLE001 - never raises
        logger.warning("Rule selection failed: %s", exc)
        return {"selected": [], "reasoning": "Rule selection could not be made — only always-on rules apply.",
                "decided": False}
