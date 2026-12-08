"""``GuardrailConfigLayer``: decides the moderation guardrail (version, action,
per-category thresholds, tool-round budget) from what the assembled agent can do.

Topic categories that are the agent's own subject are hard-exempted (threshold 1.0): a
clinical agent scores near 1 on ``health``, and leaving a category out does not skip it —
it is evaluated at ``MODERATION_DEFAULT_THRESHOLD`` and blocks. ``pii`` is exempted for
agents whose inputs are records about people: such data is protected by who may run the
workflow, not by refusing to read it. Guardrails run outside the model; they are never
prose in the instructions.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.decision import AgentDecisionLayer
from app.core.specs import V1_CATEGORIES, V2_CATEGORIES, GuardrailSpec
from app.prompts_decisions import GUARDRAIL_CONFIG_SYSTEM_PROMPT, GUARDRAIL_CONFIG_USER_PROMPT

logger = logging.getLogger(__name__)

_VALID_ACTIONS = {"block", "none"}
_TOPIC_CATEGORY_DOMAINS: Dict[str, Tuple[str, ...]] = {
    "health": ("health", "clinical", "medical", "medicine", "patient", "diagnos", "pharma", "drug", "nhs", "care",
               "hospital", "therap", "nurs"),
    "financial": ("financ", "banking", "mortgage", "lending", "loan", "credit", "invest", "insurance", "payment",
                  "tax", "accounting", "underwrit", "claim", "treasury", "trading", "actuar"),
    "law": ("law", "legal", "regulat", "compliance", "contract", "litigation", "statut", "policy", "governance",
            "juris"),
}
_CATEGORY_DISABLED = 1.0
_PERSONAL_DATA_WORDS = ("customer", "client", "applicant", "patient", "employee", "candidate", "member", "tenant",
                        "borrower", "claimant", "policyholder", "student", "individual",
                        "email", "phone", "address", "postcode", "zip", "dob", "date of birth",
                        "passport", "national insurance", "ssn", "social security", "identity", "kyc", "pii",
                        "personal", "salary", "payroll", "account holder", "beneficiary")


def handles_personal_data(text: Any) -> bool:
    low = str(text or "").lower()
    return any(w in low for w in _PERSONAL_DATA_WORDS)


def _own_topic_categories(domain: Any) -> List[str]:
    low = str(domain or "").lower()
    return [cat for cat, words in _TOPIC_CATEGORY_DOMAINS.items() if any(w in low for w in words)]


def parse_guardrails(data: Optional[Dict[str, Any]], domain: str = "", personal_data: bool = False) -> GuardrailSpec:
    data = data if isinstance(data, dict) else {}
    version = data.get("version") if data.get("version") in ("v1", "v2") else "v2"
    valid = V1_CATEGORIES if version == "v1" else V2_CATEGORIES
    action = data.get("action") if data.get("action") in _VALID_ACTIONS else "block"
    raw = data.get("categories") or data.get("thresholds") or {}
    thresholds: Dict[str, float] = {}
    if isinstance(raw, list):
        raw = {str(c.get("category") if isinstance(c, dict) else c):
               (c.get("threshold") if isinstance(c, dict) else 0.5) for c in raw}
    for cat, value in (raw.items() if isinstance(raw, dict) else []):
        if cat not in valid:
            logger.info("guardrail category %s is not a %s category; dropped", cat, version)
            continue
        try:
            thresholds[cat] = max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            continue
    exempt = [c for c in _own_topic_categories(domain) if c in valid]
    if personal_data and "pii" in valid:
        exempt.append("pii")
    for cat in exempt:
        thresholds[cat] = _CATEGORY_DISABLED
    try:
        rounds = max(1, min(10, int(data.get("max_tool_rounds") or 5)))
    except (TypeError, ValueError):
        rounds = 5
    return GuardrailSpec(enabled=bool(data.get("enabled")) and bool(thresholds), version=version, action=action,
                         thresholds=thresholds, ignore_other_categories=bool(data.get("ignore_other_categories")),
                         block_on_error=bool(data.get("block_on_error", True)), max_tool_rounds=rounds,
                         rationale=str(data.get("reasoning") or "")[:500])


def describe_capabilities(ctx: PipelineContext) -> Dict[str, Any]:
    from app.services import tool_registry

    spec = ctx.agent_spec
    tool_why = ctx.metadata.get("tool_justification") or {}
    conn_why = ctx.metadata.get("connector_justification") or {}
    tools = [f"- {t}: {tool_registry.describe_tool(t)}" + (f" (why: {tool_why[t]})" if tool_why.get(t) else "")
             for t in spec.tools or [] if isinstance(t, str)]
    conns = []
    for c in spec.connectors or []:
        cid = c if isinstance(c, str) else (c.get("connector_id") or c.get("id"))
        conns.append(f"- {cid}" + (f" (why: {conn_why[cid]})" if conn_why.get(cid) else ""))
    libs = [f"- {lid}" for lid in spec.document_library_ids or []]
    return {"tool_detail": "\n".join(tools) or "(no tools)", "connector_detail": "\n".join(conns) or "(no connectors)",
            "library_detail": "\n".join(libs) or "(no document libraries)",
            "knowledge_graph": "enabled" if spec.knowledge_graph else "disabled",
            "write_risk": ctx.metadata.get("write_risk") or "none"}


class GuardrailConfigLayer(AgentDecisionLayer):
    name = "guardrail_config"
    label = "Configure guardrails"
    phase = "guardrail_config"
    tier = "fast"
    process_view = "agent_guardrail"
    status_message = "Configuring guardrails…"

    def _domain(self, ctx: PipelineContext) -> str:
        req = ctx.requirements
        return " ".join(x for x in ((req.domain if req else ""), (ctx.agent_spec.description or "")) if x)

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        caps = describe_capabilities(ctx)
        req = ctx.requirements.as_prompt_block() if ctx.requirements is not None else "{}"
        config = json.dumps(ctx.agent_spec.to_config(), default=str, ensure_ascii=False)[:6000]
        return GUARDRAIL_CONFIG_SYSTEM_PROMPT, GUARDRAIL_CONFIG_USER_PROMPT.format(
            requirements=req, agent_configuration=config, domain=self._domain(ctx) or "general", **caps)

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        req = ctx.requirements
        text = " ".join(str(x or "") for x in (self._domain(ctx), ctx.query, req.intent if req else "",
                                                req.deliverable if req else "", ctx.agent_spec.description))
        spec = parse_guardrails(data, self._domain(ctx) + " " + (ctx.query or ""), personal_data=handles_personal_data(text))
        ctx.agent_spec.guardrails = spec
        ctx.agent_spec.rationale = {**(ctx.agent_spec.rationale or {}), "guardrails": spec.rationale}
        ctx.emit("guardrails", {"summary": spec.describe(), "max_tool_rounds": spec.max_tool_rounds,
                                "reasoning": spec.rationale})

    def fallback(self, ctx: PipelineContext) -> None:
        ctx.agent_spec.guardrails = GuardrailSpec(enabled=False, max_tool_rounds=5,
                                                  rationale="Not configured — the guardrail decision could not be "
                                                            "made.")
