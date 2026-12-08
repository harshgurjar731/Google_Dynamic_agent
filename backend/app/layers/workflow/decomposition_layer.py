"""``GoalDecompositionLayer``: breaks the goal into ordered capabilities (units of work),
deliberately without looking at the inventory, and maps them to process stages when
process knowledge is present.

Capability ids are the join key for every later layer (they become step ids), so they are
made unique. ``kind`` is not decided here: ``ExecutionModeLayer`` decides it.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.decision import LONG_TIMEOUT_MS
from app.core.specs import CapabilitySpec
from app.layers.workflow.base import WorkflowDecisionLayer
from app.prompts_decisions import GOAL_DECOMPOSITION_SYSTEM_PROMPT, GOAL_DECOMPOSITION_USER_PROMPT

logger = logging.getLogger(__name__)

_VALID_TIERS = ("foundation", "domain", "use_case")


def _slug(text: Any, fallback: str = "step") -> str:
    s = re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", str(text or "").lower())).strip("_")[:64]
    return s or fallback


def _str_list(value: Any, size: int = 200) -> List[str]:
    if isinstance(value, str):
        value = [value]
    return [str(v).strip()[:size] for v in value or [] if str(v or "").strip()]


def _stage_ref(ctx: PipelineContext, value: Any) -> Optional[str]:
    from app.process import pipeline as process_pipeline

    if not value:
        return None
    pack = process_pipeline.active(ctx)
    if not pack:
        return None
    v = str(value).strip()
    ref = v if v.startswith("stage:") else f"stage:{v}"
    return ref if ref in (pack.get("refs") or {}) else None


def _record_stage_mapping(ctx: PipelineContext, caps: List[CapabilitySpec], layer: str) -> None:
    from app.process import pipeline as process_pipeline

    pack = process_pipeline.active(ctx)
    if not pack:
        return
    covered: Dict[str, List[str]] = {}
    for c in caps:
        if c.process_stage:
            covered.setdefault(c.process_stage, []).append(c.id)
    rows = []
    for ref, info in (pack.get("refs") or {}).items():
        if info.get("type") != "stage":
            continue
        if ref in covered:
            rows.append({"ref": ref, "how": "performed by capability " + ", ".join(f"'{i}'" for i in covered[ref])})
        else:
            rows.append({"ref": ref, "how": "no capability covers this stage"})
    process_pipeline.record(ctx, layer, rows)


class GoalDecompositionLayer(WorkflowDecisionLayer):
    name = "goal_decomposition"
    label = "Break the goal into steps"
    phase = "goal_decomposition"
    process_view = "decomposition"
    timeout_ms = LONG_TIMEOUT_MS
    status_message = "Decomposing the goal into capabilities…"

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        inv = ctx.workflow_spec.inventory or {}
        scope = inv.get("scope_description") or "no specific domain matched"
        return GOAL_DECOMPOSITION_SYSTEM_PROMPT, GOAL_DECOMPOSITION_USER_PROMPT.format(
            goal=ctx.workflow_spec.goal or ctx.query, scope_description=scope)

    def process_block(self, ctx: PipelineContext) -> str:
        text = super().process_block(ctx)
        if not text:
            return ""
        return (text + "\n\nGive every capability a \"process_stage\" (the stage ref it performs, e.g. stage:intake), "
                       "or, when it performs none, a \"process_deviation\" sentence saying why it is needed anyway.")

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        spec = ctx.workflow_spec
        spec.workflow_name = _slug(data.get("workflow_name") or spec.goal, "generated_workflow")
        spec.description = str(data.get("description") or spec.goal or "")[:1000]
        raw = [c for c in data.get("capabilities") or [] if isinstance(c, dict)]
        if not raw:
            raise ValueError("decomposition returned no capabilities")
        caps: List[CapabilitySpec] = []
        seen = set()
        for i, c in enumerate(raw):
            cid = _slug(c.get("id") or c.get("name"), f"step_{i + 1}")
            if cid in seen:
                cid = f"{cid}_{i}"
            seen.add(cid)
            tier = c.get("tier") if c.get("tier") in _VALID_TIERS else "domain"
            caps.append(CapabilitySpec(
                id=cid, name=str(c.get("name") or cid)[:100], purpose=str(c.get("purpose") or "")[:500], tier=tier,
                inputs=_str_list(c.get("inputs")), outputs=_str_list(c.get("outputs")),
                depends_on=[_slug(d) for d in _str_list(c.get("depends_on"))],
                parallelisable=bool(c.get("parallelisable")), process_stage=_stage_ref(ctx, c.get("process_stage")),
                process_deviation=(str(c.get("process_deviation"))[:300] if c.get("process_deviation") else None)))
        ids = {c.id for c in caps}
        for c in caps:
            unknown = [d for d in c.depends_on if d not in ids or d == c.id]
            if unknown:
                logger.info("capability %s: dropped unknown dependencies %s", c.id, unknown)
            c.depends_on = [d for d in c.depends_on if d in ids and d != c.id]
        spec.capabilities = caps
        _record_stage_mapping(ctx, caps, self.name)
        ctx.emit("capabilities", {"workflow_name": spec.workflow_name, "description": spec.description,
                                  "capabilities": [{"id": c.id, "name": c.name, "purpose": c.purpose, "tier": c.tier,
                                                    "inputs": c.inputs, "outputs": c.outputs,
                                                    "depends_on": c.depends_on, "parallelisable": c.parallelisable,
                                                    "process_stage": c.process_stage} for c in caps],
                                  "reasoning": data.get("reasoning")})

    def fallback(self, ctx: PipelineContext) -> None:
        ctx.emit("fatal_error", {"error": "Could not decompose the goal into capabilities. Try stating the goal more "
                                          "concretely."})
        ctx.set_error("Goal decomposition failed")
