"""``InstructionAuthoringLayer``: authors the new agent's system instructions from every
prior decision; when the model's text is too short it composes a structured fallback from
those decisions.

Moderation is deliberately not restated in the instructions: the platform guardrail
enforces it outside the model. The old 50-char threshold only caught empty answers; 400
catches generic ones.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Tuple

from app.core.context import PipelineContext
from app.core.decision import LONG_TIMEOUT_MS, AgentDecisionLayer

logger = logging.getLogger(__name__)

_MIN_INSTRUCTION_CHARS = 400

_REASONING = {
    "lookup": "1. Identify exactly what fact is being asked for.\n2. Find it from your tools or the material you are "
              "given; do not answer from memory when a source is available.\n3. Answer with the fact and where it "
              "came from.",
    "analysis": "1. Restate the question and the evidence available.\n2. Work through the evidence step by step, "
                "separating facts from inferences.\n3. Weigh alternatives before concluding.\n4. Give the conclusion "
                "and the reasoning that supports it.",
    "generation": "1. Clarify the purpose, audience and form of what to produce.\n2. Plan its structure before "
                  "writing.\n3. Write it, then check it against the success criteria.\n4. Revise anything that does "
                  "not meet them.",
    "transformation": "1. Read the input completely.\n2. Apply the requested transformation consistently to every "
                      "part of it.\n3. Check that nothing was lost or invented.\n4. Return the result in the "
                      "requested form.",
    "conversation": "1. Understand what the person needs from this message.\n2. Answer directly and helpfully.\n"
                    "3. Ask a clarifying question only when the request cannot be answered without it.",
}

_OUTPUT_FORMAT = ("OUTPUT FORMAT\nUse clear markdown: a short direct answer first, then supporting detail under "
                  "headings or bullet points where it helps. Use tables for comparisons and figures. Keep it as short "
                  "as the task allows.")


def _archetype_block(ctx: PipelineContext) -> str:
    from app.layers.agent import archetype

    text = archetype.describe(ctx.agent_spec.archetype)
    return "\n\n" + text if text else ""


def _databases(ctx: PipelineContext) -> str:
    from app.build_prereqs import apply as prereq_apply

    try:
        text = prereq_apply.database_instructions(ctx)
    except Exception:  # noqa: BLE001
        return ""
    return "\n\n" + text if text else ""


def _compose(ctx: PipelineContext) -> str:
    from app.layers.agent.guardrail_layer import describe_capabilities

    spec = ctx.agent_spec
    req = ctx.requirements
    name = spec.agent_name or "Assistant"
    domain = (req.domain if req else "") or "general"
    deliverable = (req.deliverable if req else "") or "a helpful, accurate answer to the request."
    criteria = "\n".join(f"  - {c}" for c in (req.success_criteria if req else []) or []) or \
        "  - The answer directly addresses what was asked."
    task_type = (req.task_type if req else "") or "conversation"
    reasoning = _REASONING.get(task_type, _REASONING["conversation"])
    if spec.tools:
        detail = describe_capabilities(ctx)["tool_detail"].replace("\n", "; ")
        reasoning += (f"\nYou have these tools available: {detail}. Call a tool whenever it would give you a fact you "
                      f"would otherwise have to assume.")
    constraints = "\n".join(f"- {c}" for c in (req.constraints if req else []) or []) or \
        "- Do not fabricate figures, sources, or quotations."
    unknowns = (req.unknowns if req else []) or []
    fallback = "FALLBACK\nIf the request is ambiguous or information is missing, state the assumptions you make"
    fallback += (" (in particular about: " + "; ".join(unknowns) + ")") if unknowns else ""
    fallback += " and give the best answer you can. Never return an empty response."
    return "\n\n".join([
        f"ROLE\nYou are {name}, a specialist in {domain}.",
        f"TASK\nProduce {deliverable} The work is complete when:\n{criteria}",
        f"REASONING APPROACH\n{reasoning}",
        _OUTPUT_FORMAT,
        f"CONSTRAINTS\n{constraints}",
        fallback,
    ])


class InstructionAuthoringLayer(AgentDecisionLayer):
    name = "instruction_authoring"
    label = "Write the instructions"
    phase = "instruction authoring"
    uses_prerequisites = True
    process_view = "agent_instructions"
    timeout_ms = LONG_TIMEOUT_MS
    temperature = 0.3
    status_message = "Writing the agent's instructions…"

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.layers.agent.facets import _requirements_block
        from app.layers.agent.guardrail_layer import describe_capabilities
        from app.prompts_decisions import INSTRUCTION_AUTHORING_SYSTEM_PROMPT, INSTRUCTION_AUTHORING_USER_PROMPT
        from app.rules import engine as rules_engine, store as rules_store

        spec = ctx.agent_spec
        try:
            ids = [r.get("rule_id") if isinstance(r, dict) else r for r in spec.rules or []]
            rules = rules_engine.summary_lines(rules_store.effective_rules("agent", ids)) or "None."
        except Exception:  # noqa: BLE001
            rules = "None."
        caps = describe_capabilities(ctx)
        config = {"agent_name": spec.agent_name or "Assistant", "tier": spec.tier or "domain",
                  "description": spec.description or ""}
        capabilities = "\n".join([f"Tools:\n{caps['tool_detail']}", f"Connectors:\n{caps['connector_detail']}",
                                  f"Document libraries:\n{caps['library_detail']}",
                                  f"Knowledge graph: {caps['knowledge_graph']}", f"Write risk: {caps['write_risk']}"])
        user = INSTRUCTION_AUTHORING_USER_PROMPT.format(
            requirements=_requirements_block(ctx), agent_configuration=json.dumps(config, ensure_ascii=False),
            capabilities=capabilities, rules=rules, user_query=ctx.query)
        return INSTRUCTION_AUTHORING_SYSTEM_PROMPT, user + _archetype_block(ctx)

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        text = str(data.get("agent_instructions") or data.get("instructions") or "")
        if len(text.strip()) < _MIN_INSTRUCTION_CHARS:
            text = _compose(ctx)
        ctx.agent_spec.agent_instructions = text + _databases(ctx)
        ctx.agent_spec.rationale = {**(ctx.agent_spec.rationale or {}),
                                    "instructions": str(data.get("reasoning") or "")[:1000]}

    def fallback(self, ctx: PipelineContext) -> None:
        ctx.agent_spec.agent_instructions = _compose(ctx) + _databases(ctx)
