"""``ExecutionModeLayer``: decides how each capability runs (agent, activity or
connector) and prunes redundant capabilities by merging them into a successor.

A public API routed to "connector" with nothing bound used to fail at run time, so a
connector mode without an attachable connector becomes an HTTP activity. A pruned step
never runs, so it costs nothing and cannot fail.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Tuple

from app.core.context import PipelineContext
from app.core.decision import LONG_TIMEOUT_MS
from app.layers.workflow.base import WorkflowDecisionLayer
from app.prompts_decisions import EXECUTION_MODE_SYSTEM_PROMPT, EXECUTION_MODE_USER_PROMPT

logger = logging.getLogger(__name__)

_VALID_MODES = {"agent", "activity", "connector"}


def _capabilities_json(caps: List[Any]) -> str:
    return json.dumps([{"id": c.id, "name": c.name, "purpose": c.purpose, "tier": c.tier, "inputs": c.inputs,
                        "outputs": c.outputs, "depends_on": c.depends_on, "parallelisable": c.parallelisable}
                       for c in caps], ensure_ascii=False, indent=1)


def _activities_text(inv: Dict[str, Any]) -> str:
    acts = [{"name": a.get("name"), "description": (a.get("description") or "")[:300]}
            for a in inv.get("activities") or []]
    text = json.dumps(acts, ensure_ascii=False) if acts else "(none yet)"
    tools = inv.get("tool_descriptions") or ""
    return text + (f"\n\nBuilt-in agent tools:\n{tools}" if tools else "")


class ExecutionModeLayer(WorkflowDecisionLayer):
    name = "execution_mode"
    label = "Decide how each step runs"
    phase = "execution_mode"
    timeout_ms = LONG_TIMEOUT_MS
    status_message = "Deciding how each step should run…"

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        spec = ctx.workflow_spec
        inv = spec.inventory or {}
        connectors = inv.get("connector_descriptions") if inv.get("connector_ids") else "None are attachable."
        return EXECUTION_MODE_SYSTEM_PROMPT, EXECUTION_MODE_USER_PROMPT.format(
            goal=spec.goal, capabilities=_capabilities_json(spec.capabilities or []),
            activities=_activities_text(inv), connectors=connectors or "None are attachable.")

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        spec = ctx.workflow_spec
        decisions = [d for d in data.get("modes") or data.get("decisions") or [] if isinstance(d, dict)]
        if not decisions:
            raise ValueError("execution mode returned no decisions")
        caps = {c.id: c for c in spec.capabilities or []}
        attachable = set((spec.inventory or {}).get("connector_ids") or [])
        pruned: Dict[str, str] = {}
        out = []
        for d in decisions:
            cap = caps.get(d.get("capability_id"))
            if cap is None:
                continue
            mode = d.get("mode") if d.get("mode") in _VALID_MODES else "agent"
            why = str(d.get("why") or "")[:500]
            connector_id = d.get("connector_id")
            if mode == "connector" and connector_id not in attachable:
                mode = "activity"
                connector_id = None
                why = (why + " No attachable connector, so it runs as an HTTP activity.").strip()
            cap.kind = mode
            cap.connector_id = connector_id if mode == "connector" else None
            cap.mode_rationale = why
            cap.agent_needs_tools = bool(d.get("agent_needs_tools")) if mode == "agent" else None
            target = d.get("merge_into")
            if d.get("redundant") and target in caps:
                if cap.tier == "foundation":
                    logger.info("not pruning %s: a safety gate merged into the step it guards is not a gate", cap.id)
                elif target == cap.id:
                    logger.info("not pruning %s: it cannot merge into itself", cap.id)
                elif cap.parallelisable and caps[target].parallelisable:
                    logger.info("not pruning %s: both it and %s are parallelisable", cap.id, target)
                else:
                    pruned[cap.id] = target
            out.append({"capability_id": cap.id, "mode": mode, "connector_id": cap.connector_id, "why": why})
        if pruned:
            _prune(spec, pruned)
        counts: Dict[str, int] = {}
        for c in spec.capabilities or []:
            counts[c.kind or "agent"] = counts.get(c.kind or "agent", 0) + 1
        for c in spec.capabilities or []:
            if not c.kind:
                c.kind = "agent"
        ctx.emit("execution_modes", {"counts": counts, "pruned": pruned, "decisions": out,
                                     "reasoning": data.get("reasoning")})

    def fallback(self, ctx: PipelineContext) -> None:
        for c in ctx.workflow_spec.capabilities or []:
            c.kind = "agent"
            c.mode_rationale = "Defaulted — the execution-mode decision could not be made."


def _prune(spec: Any, pruned: Dict[str, str]) -> None:
    def final(cid: str) -> str:
        seen = set()
        while cid in pruned and cid not in seen:
            seen.add(cid)
            cid = pruned[cid]
        return cid

    caps = {c.id: c for c in spec.capabilities or []}
    for removed in pruned:
        target = caps.get(final(removed))
        if target is None or target.id == removed:
            continue
        for o in caps[removed].outputs or []:
            if o not in target.outputs:
                target.outputs.append(o)
    kept = [c for c in spec.capabilities if c.id not in pruned]
    for c in kept:
        deps = []
        for d in c.depends_on or []:
            d = final(d) if d in pruned else d
            if d != c.id and d not in deps:
                deps.append(d)
        c.depends_on = deps
    spec.capabilities = kept
