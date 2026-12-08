"""``PatternExpansionLayer``: adds one child capability per named sub-agent of a
multi-agent or planner-executor capability. The children are handoff targets, not
workflow steps (the topology leaves them out). After provisioning, ``wire_handoffs``
gives each parent agent ``handoffs`` to its children.

A planner-executor with no named sub-agents is not expanded: one agent writes the plan as
JSON, then executes it.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List

from app.core.context import PipelineContext
from app.core.layer import NextFn
from app.core.specs import CapabilitySpec
from app.layers.workflow.base import WorkflowStepLayer

logger = logging.getLogger(__name__)

_SUB = {"task": ("task", []), "goal": ("goal", ["planner_executor"]), "conversational": ("conversational", []),
        "planner": ("task", ["planner_executor"]), "critic": ("task", ["reflective"])}


def _slug(text: Any) -> str:
    s = "_".join(re.findall(r"[a-z0-9]+", str(text or "").lower()))[:40].strip("_")
    return s or "sub"


def children_of(spec: Any, parent_id: str) -> List[CapabilitySpec]:
    return [c for c in getattr(spec, "capabilities", None) or [] if c.expanded_from == parent_id]


class PatternExpansionLayer(WorkflowStepLayer):
    name = "pattern_expansion"
    label = "Add sub-agents"
    detail = "One handoff agent per named sub-agent of a multi-agent or planner-executor step."

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        spec = ctx.workflow_spec
        taken = {c.id for c in spec.capabilities or []}
        added = []
        for cap in list(spec.capabilities or []):
            arch = cap.archetype if isinstance(cap.archetype, dict) else None
            if cap.kind != "agent" or cap.reuse_agent_id or cap.expanded_from or not arch:
                continue
            patterns = arch.get("patterns") or []
            subs = [s for s in arch.get("sub_agents") or [] if isinstance(s, dict)]
            if not subs or not ({"multi_agent", "planner_executor"} & set(patterns)):
                continue
            for sub in subs:
                if not sub.get("name") or sub.get("capability_id"):
                    continue
                base = f"{cap.id}__{_slug(sub['name'])}"
                cid, n = base, 2
                while cid in taken:
                    cid = f"{base}_{n}"
                    n += 1
                taken.add(cid)
                primary, extra = _SUB.get(str(sub.get("type") or "task"), ("task", []))
                child_arch = {"primary_type": primary, "patterns": ["tool_using_react", *extra], "sub_agents": [],
                              "action_authority": arch.get("action_authority", "draft"),
                              "reversibility": arch.get("reversibility", "reversible"),
                              "oversight": {"model": "not_applicable", "applies_to": "every_transaction"},
                              "reflection_criteria": list(arch.get("reflection_criteria") or [])
                              if "reflective" in extra else [],
                              "model_preference": arch.get("model_preference", "platform_default"),
                              "max_tool_rounds": arch.get("max_tool_rounds"), "source": "document",
                              "confidence": arch.get("confidence", 0.0),
                              "rationale": f"Sub-agent '{sub['name']}' of {cap.name}.", "guidance_ids": [],
                              "conflicts": []}
                stages = sub.get("stages") or []
                child = CapabilitySpec(id=cid, name=str(sub["name"])[:100],
                                       purpose=str(sub.get("role") or sub["name"])[:500], tier="use_case",
                                       inputs=list(cap.inputs or []), outputs=[], kind="agent",
                                       agent_needs_tools=cap.agent_needs_tools, expanded_from=cap.id,
                                       archetype=child_arch, process_stage=stages[0] if stages else None)
                spec.capabilities.append(child)
                sub["capability_id"] = cid
                added.append({"id": cid, "name": child.name, "parent": cap.id, "type": primary})
            if "multi_agent" not in patterns:
                arch["patterns"] = patterns + ["multi_agent"]
        if added:
            ctx.emit("pattern_expansion", {"added": added})
            ctx.set_layer_summary(self.name, f"{len(added)} sub-agent(s) added.")
        else:
            ctx.set_layer_summary(self.name, "No sub-agents to add.")
        return await next(ctx)


async def wire_handoffs(ctx: PipelineContext) -> None:
    spec = ctx.workflow_spec
    provisioned = (spec.provisioned_agents or {}) if spec is not None else {}
    for cap in spec.capabilities or [] if spec is not None else []:
        children = children_of(spec, cap.id)
        parent = provisioned.get(cap.id) or {}
        parent_id = parent.get("agent_id") if isinstance(parent, dict) else None
        if not children or not parent_id:
            continue
        ids = [(provisioned.get(c.id) or {}).get("agent_id") for c in children]
        ids = [i for i in ids if i]
        if not ids:
            continue
        try:
            await ctx.client.agents.update_async(parent_id, handoffs=ids)
        except Exception as exc:  # noqa: BLE001 - never raises
            logger.warning("handoffs of %s not wired: %s", cap.id, exc)
            ctx.emit("status", {"message": f"Sub-agents of {cap.name} could not be linked: {str(exc)[:200]}"})
