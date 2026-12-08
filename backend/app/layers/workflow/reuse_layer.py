"""``CapabilityReuseLayer``: for each agent capability, reuse an existing agent or create
one. This layer only resists: low confidence, an insufficient safety fit and an
incompatible archetype each veto a reuse, because a wrong reuse quietly does the wrong
thing while an extra agent only costs a little.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Tuple

from app.core.context import PipelineContext
from app.layers.workflow.base import WorkflowDecisionLayer
from app.prompts_decisions import CAPABILITY_REUSE_SYSTEM_PROMPT, CAPABILITY_REUSE_USER_PROMPT

logger = logging.getLogger(__name__)

_SENSITIVE_MARKERS = ("patient", "medical", "clinical", "diagnosis", "health", "nhs", "personal", "pii", "identifier",
                      "address", "date of birth", "dob", "salary", "income", "account", "payment", "card", "iban",
                      "credit", "applicant", "customer", "employee", "candidate", "ssn", "passport")
_CONFIDENCE = {"high": 0.9, "medium": 0.6, "low": 0.3}


def _describe_exposure(spec: Any) -> str:
    texts = [spec.goal or ""]
    for c in spec.capabilities or []:
        texts += [c.purpose or "", " ".join(c.inputs or []), " ".join(c.outputs or [])]
    blob = " ".join(texts).lower().replace("_", " ")
    found = [m for m in _SENSITIVE_MARKERS if m in blob]
    first = (f"Sensitive data evident: {', '.join(found)}." if found
             else "No sensitive personal, financial or health data is evident.")
    systems = [c.connector_id for c in spec.capabilities or [] if c.kind == "connector" and c.connector_id]
    second = "External systems reachable from this workflow: " + (", ".join(systems) if systems else "none") + "."
    return "\n".join([first, second, "The final step's output is delivered to a person."])


def _confidence(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return _CONFIDENCE.get(str(value or "").lower(), 0.0)


def _agents_json(agents: List[Dict[str, Any]]) -> str:
    if not agents:
        return "(none)"
    return json.dumps([{"id": a["id"], "name": a["name"], "description": a.get("description"),
                        "instructions": a.get("instructions")} for a in agents], ensure_ascii=False)


class CapabilityReuseLayer(WorkflowDecisionLayer):
    name = "capability_reuse"
    label = "Reuse existing agents"
    phase = "capability_reuse"
    tier = "fast"
    status_message = "Checking which existing agents can be reused…"

    def should_run(self, ctx: PipelineContext) -> bool:
        return super().should_run(ctx) and any(c.kind == "agent" for c in ctx.workflow_spec.capabilities or [])

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        spec = ctx.workflow_spec
        inv = spec.inventory or {}
        caps = [{"id": c.id, "name": c.name, "purpose": c.purpose, "tier": c.tier, "inputs": c.inputs,
                 "outputs": c.outputs} for c in spec.capabilities or [] if c.kind == "agent"]
        return CAPABILITY_REUSE_SYSTEM_PROMPT, CAPABILITY_REUSE_USER_PROMPT.format(
            goal=spec.goal, exposure=_describe_exposure(spec), capabilities=json.dumps(caps, ensure_ascii=False),
            foundation_agents=_agents_json(inv.get("foundation_agents") or []),
            domain_agents=_agents_json(inv.get("domain_agents") or []),
            usecase_agents=_agents_json(inv.get("usecase_agents") or []))

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        from app.config import settings
        from app.layers.agent import archetype

        spec = ctx.workflow_spec
        caps = {c.id: c for c in spec.capabilities or [] if c.kind == "agent"}
        known = {a["id"]: a for a in (spec.inventory or {}).get("all_agents") or []}
        threshold = float(getattr(settings, "REUSE_MIN_CONFIDENCE", 0.6) or 0.6)
        reused, to_create, rejected = [], [], []
        for d in data.get("decisions") or []:
            if not isinstance(d, dict):
                continue
            cap = caps.get(d.get("capability_id"))
            if cap is None:
                logger.info("reuse decision for unknown capability %s ignored", d.get("capability_id"))
                continue
            cap.guardrail_fit = d.get("guardrail_fit")
            cap.guardrail_gap = d.get("guardrail_gap")
            agent_id = d.get("agent_id")
            if d.get("action") != "reuse" or agent_id not in known:
                cap.reuse_agent_id = None
                cap.reuse_reason = str(d.get("why") or "")[:500] or None
                to_create.append(cap.id)
                continue
            why = str(d.get("why") or "")[:500]
            if _confidence(d.get("confidence")) < threshold:
                cap.reuse_agent_id = None
                cap.reuse_reason = f"Reuse confidence too low: {why}"
                to_create.append(cap.id)
                continue
            if str(d.get("guardrail_fit") or "").lower() == "insufficient":
                cap.reuse_agent_id = None
                cap.reuse_reason = ("An existing agent matched on purpose but its safety posture was insufficient: "
                                    f"{d.get('guardrail_gap') or why}")
                rejected.append({"capability_id": cap.id, "agent_id": agent_id, "reason": cap.reuse_reason})
                to_create.append(cap.id)
                continue
            if not archetype.compatible(agent_id, cap.archetype):
                primary = (cap.archetype or {}).get("primary_type") if isinstance(cap.archetype, dict) else None
                cap.reuse_agent_id = None
                cap.reuse_reason = (f"An existing agent matched on purpose but was built as a different agent type "
                                    f"than the {primary} agent this needs.")
                to_create.append(cap.id)
                continue
            cap.reuse_agent_id = agent_id
            cap.reuse_reason = why
            reused.append({"capability_id": cap.id, "agent_id": agent_id, "agent_name": known[agent_id]["name"]})
        for cid in caps:
            if cid not in to_create and cid not in {r["capability_id"] for r in reused}:
                to_create.append(cid)
        ctx.emit("reuse_plan", {"reused": reused, "to_create": to_create, "rejected_for_safety": rejected,
                                "reasoning": data.get("reasoning")})

    def fallback(self, ctx: PipelineContext) -> None:
        for c in ctx.workflow_spec.capabilities or []:
            if c.kind == "agent":
                c.reuse_agent_id = None
                c.reuse_reason = "Reuse check unavailable."
