"""``AgentRuleSelectionLayer``: decides which optional agent rules (defined on the Rules
page) a new agent must follow. The model may only pick from existing rules.

It runs after the guardrail layer (the rules that fit depend on what the agent holds) and
before the instructions (a JSON-answer rule changes the output format). Enforcement is
not here: it happens in assembly and at runtime.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Tuple

from app.core.context import PipelineContext
from app.core.decision import AgentDecisionLayer
from app.core.layer import NextFn

logger = logging.getLogger(__name__)


def _always_on() -> List[Dict[str, Any]]:
    from app.rules import store

    try:
        return [{"rule_id": r.get("id"), "name": r.get("name"), "summary": r.get("summary") or r.get("description")}
                for r in store.always_on_rules("agent")]
    except Exception:  # noqa: BLE001
        return []


class AgentRuleSelectionLayer(AgentDecisionLayer):
    name = "rule_selection"
    label = "Choose rules"
    phase = "rule selection"
    tier = "fast"
    process_view = "agent_rules"
    status_message = "Choosing rules…"

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.rules import store

        try:
            selectable = store.selectable_rules("agent")
        except Exception:  # noqa: BLE001
            selectable = []
        if not selectable:
            ctx.agent_spec.rules = []
            ctx.emit("status", {"message": "No optional agent rules are defined; only always-on rules apply."})
            self._emit(ctx, [], "No optional agent rules are defined.", True)
            ctx.set_layer_summary(self.name, "Only always-on rules apply.")
            return await next(ctx)
        return await super().process(ctx, next)

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.rules import select

        spec = ctx.agent_spec
        req = ctx.requirements
        subject = select.agent_subject(name=spec.agent_name, description=spec.description, tier=spec.tier,
                                       model=spec.model, domain=req.domain if req else None, tools=spec.tools,
                                       connectors=spec.connectors, document_libraries=spec.document_library_ids,
                                       requirements=req.as_prompt_block() if req else None)
        return select.build_prompt("agent", subject)

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        from app.rules import select

        selected, reasoning = select.parse_selection(data, "agent")
        ctx.agent_spec.rules = list(selected)
        ctx.agent_spec.rationale = {**(ctx.agent_spec.rationale or {}), "rules": reasoning}
        self._emit(ctx, selected, reasoning, True)

    def fallback(self, ctx: PipelineContext) -> None:
        ctx.agent_spec.rules = []
        reasoning = "Rule selection could not be made — only always-on rules apply."
        ctx.agent_spec.rationale = {**(ctx.agent_spec.rationale or {}), "rules": reasoning}
        self._emit(ctx, [], reasoning, False)

    def _emit(self, ctx: PipelineContext, selected: List[Any], reasoning: str, decided: bool) -> None:
        ctx.emit("rules_selected", {"scope": "agent", "selected": selected, "always_on": _always_on(),
                                    "reasoning": reasoning, "decided": decided})
