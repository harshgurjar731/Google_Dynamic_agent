"""``AgentArchetypeLayer``: decides each designed agent's primary type, patterns and
oversight.

It decides deterministically wherever the process document, the guidance or the
execution profile allows (``archetype_rules``), and makes one batched model call for the
rest. If that call fails, the defaults stand, which is the agent the platform always
built: tool-using, task in workflows, conversational in chat.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.layer import Layer, NextFn
from app.layers.agent import archetype_rules as rules

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are an agent architect. For each unit of work, decide what kind of agent should do it.

Primary types:
- "task": a bounded, well-defined job with a structured result (extract, classify, check, calculate, draft, look up).
- "goal": an outcome with no fixed procedure; the agent must plan, act, check progress and re-plan.
- "conversational": a multi-turn exchange with a person.

Patterns (zero or more):
- "tool_using_react": reasons and calls tools step by step.
- "planner_executor": writes a plan first, then executes it.
- "reflective": checks its own output against criteria before returning it.
- "multi_agent": coordinates specialised sub-agents.

Rules:
- Prefer "task". Choose "goal" only when the steps genuinely cannot be known in advance. Choose "conversational" only
  when a person talks with the agent.
- Add a pattern only when the work needs it. Deterministic hints already decided may be refined, not contradicted.
- Confidence is "high", "medium" or "low".

Return JSON:
{"decisions": [{"id": "the work id", "primary_type": "task" | "goal" | "conversational",
                "patterns": ["..."], "confidence": "high" | "medium" | "low", "rationale": "one sentence"}],
 "reasoning": "one or two sentences"}"""

_CONFIDENCE = {"high": 0.9, "medium": 0.6, "low": 0.3}


def _work_line(work: Tuple[str, str, str, Any], hint: Any = None) -> str:
    wid, name, purpose, _ = work
    line = f"- {wid} / {name} / {purpose}"
    if hint is not None and getattr(hint, "source", "default") != "default":
        pats = ", ".join(hint.patterns) or "none"
        line += f" (deterministic hints so far: type {hint.primary_type}, patterns {pats})"
    return line


class AgentArchetypeLayer(Layer):
    name = "agent_archetype"
    label = "Choose agent types"
    detail = "Task, goal or conversational, the patterns and the oversight of each agent."

    def __init__(self, pipeline: str = "workflow"):
        self.pipeline = pipeline

    def should_run(self, ctx: PipelineContext) -> bool:
        if not self.enabled:
            return False
        if self.pipeline == "workflow":
            from app.layers.workflow.base import workflow_ready

            return workflow_ready(ctx) and any(getattr(c, "kind", None) == "agent"
                                               for c in ctx.workflow_spec.capabilities or [])
        return not ctx.agent_id and not ctx.conversation_id

    def _targets(self, ctx: PipelineContext) -> List[Tuple[str, str, str, Any]]:
        if self.pipeline == "workflow":
            return [(c.id, c.name, c.purpose, c) for c in ctx.workflow_spec.capabilities or [] if c.kind == "agent"]
        intent = (ctx.requirements.intent if ctx.requirements is not None else "") or ctx.query
        return [("agent", "The requested agent", (intent or "")[:600], None)]

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.knowledge import pipeline as guidance_pipeline
        from app.process import pipeline as process_pipeline

        ctx.emit("status", {"message": "Choosing agent types…"})
        facts = process_pipeline.active(ctx) or {}
        items = guidance_pipeline.items(ctx)
        targets = self._targets(ctx)
        partials: Dict[str, List[Any]] = {}
        hints: Dict[str, Any] = {}
        undecided = []
        for t in targets:
            p, decided = rules.deterministic(facts, t[3], ctx.requirements, items)
            partials[t[0]] = p
            hints[t[0]] = rules.compose(rules.default_for(self.pipeline), p)
            if not decided:
                undecided.append(t)

        model_partials: Dict[str, Dict[str, Any]] = {}
        llm_reasoning = ""
        if undecided:
            try:
                model_partials, llm_reasoning = await self._ask_model(ctx, undecided, hints)
            except Exception as exc:  # noqa: BLE001 - defaults stand
                logger.warning("archetype model call failed: %s", exc)
                llm_reasoning = "The model could not be asked; defaults were used for the rest."

        decisions, conflicts, counts = [], [], {}
        for wid, name, _purpose, cap in targets:
            spec = rules.resolve(self.pipeline, partials[wid], model_partials.get(wid))
            if cap is not None:
                cap.archetype = spec.to_dict()
            else:
                ctx.agent_spec.archetype = spec
                ctx.agent_spec.rationale = {**(ctx.agent_spec.rationale or {}), "archetype": spec.rationale}
            if spec.guidance_ids:
                guidance_pipeline.record_applied(ctx, self.name, spec.guidance_ids, f"decided {spec.primary_type}",
                                                 target=wid)
            conflicts += [f"{name}: {c}" for c in spec.conflicts]
            counts[spec.source] = counts.get(spec.source, 0) + 1
            decisions.append({"id": wid, "name": name, "primary_type": spec.primary_type, "patterns": spec.patterns,
                              "oversight": spec.oversight.to_dict(), "source": spec.source,
                              "rationale": spec.rationale})
        if conflicts:
            ctx.metadata["archetype_conflicts"] = conflicts
        ctx.emit("archetype", {"decisions": decisions, "conflicts": conflicts})
        parts = [f"{d['name']}: {d['primary_type']}" + (" + " + ", ".join(d["patterns"]) if d["patterns"] else "")
                 for d in decisions]
        by = ", ".join(f"{n} by {s}" for s, n in counts.items())
        summary = "; ".join(parts) + (f". Decided {by}." if by else "")
        if conflicts:
            summary += " Conflicts: " + " ".join(conflicts)
        if llm_reasoning:
            summary += " " + llm_reasoning
        ctx.set_layer_summary(self.name, summary[:900])
        return await next(ctx)

    async def _ask_model(self, ctx: PipelineContext, undecided: List[Tuple[str, str, str, Any]],
                         hints: Dict[str, Any]) -> Tuple[Dict[str, Dict[str, Any]], str]:
        from app.config import settings
        from app.core.decision import decide, parse_json
        from app.knowledge import industry_pipeline
        from app.knowledge import pipeline as guidance_pipeline
        from app.process import pipeline as process_pipeline

        work = "\n".join(_work_line(t, hints.get(t[0])) for t in undecided)
        user = ("WORK TO CLASSIFY:\n" + work + process_pipeline.block(ctx, "archetype")
                + guidance_pipeline.block(ctx, "archetype") + industry_pipeline.block(ctx, "agent_archetype"))
        raw = await decide(ctx.client, getattr(settings, "ORCHESTRATOR_MODEL", None), SYSTEM_PROMPT, user,
                           phase=self.name)
        data = parse_json(raw)
        if not isinstance(data, dict):
            raise ValueError("The archetype decision did not return JSON.")
        ids = {t[0] for t in undecided}
        out: Dict[str, Dict[str, Any]] = {}
        for d in data.get("decisions") or []:
            if not isinstance(d, dict) or d.get("id") not in ids or d.get("primary_type") not in rules.TYPES:
                continue
            out[d["id"]] = {"primary_type": d["primary_type"], "source": "llm",
                            "patterns_add": [p for p in d.get("patterns") or [] if p in rules.PATTERNS],
                            "confidence": _CONFIDENCE.get(str(d.get("confidence") or "medium"), 0.6),
                            "rationale": str(d.get("rationale") or "")[:400]}
        for mod in (process_pipeline, guidance_pipeline, industry_pipeline):
            try:
                mod.record_refs(ctx, self.name, data)
            except Exception as exc:  # noqa: BLE001
                logger.debug("refs not recorded: %s", exc)
        return out, str(data.get("reasoning") or "")[:400]
