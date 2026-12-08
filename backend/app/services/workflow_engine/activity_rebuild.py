"""Retry building the activity behind one tool step of a saved workflow.

Runs the code-requirement pipeline (with its smoke test and rollback). The step is
re-bound only when the result is usable; the caller saves the definition.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Tuple

from app.core.specs import CapabilitySpec, CodeNeed, CodeRequirement, CodeResolution
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep

logger = logging.getLogger(__name__)


class RebuildError(Exception):
    """The step is missing or is not an activity step."""


def _need_for(definition: WorkflowDefinition, step: WorkflowStep) -> CodeNeed:
    cfg = step.config or {}
    stored = cfg.get("code_requirement")
    if isinstance(stored, dict) and stored.get("name"):
        return CodeNeed(purpose="activity", origin="runtime", requirement=CodeRequirement.from_dict(stored),
                        name_hint=stored.get("name"))
    from app.layers.codegen.contracts import _REF, _strings

    outputs: List[str] = []
    for other in definition.steps:
        if other.id == step.id:
            continue
        for text in _strings(other.config or {}):
            for m in _REF.finditer(text):
                if m.group(1) == step.id and m.group(2) not in outputs:
                    outputs.append(m.group(2))
    args = cfg.get("arguments") or cfg.get("arguments_template") or {}
    capability = CapabilitySpec(id=step.id, name=cfg.get("tool_name") or step.id,
                                purpose=step.description or cfg.get("tool_name") or step.id,
                                inputs=list(args.keys()) if isinstance(args, dict) else [], outputs=outputs,
                                kind="activity")
    return CodeNeed(purpose="activity", origin="workflow", intent=step.description or capability.purpose,
                    name_hint=cfg.get("tool_name"), goal=definition.description or definition.name,
                    capability=capability.__dict__.copy())


async def rebuild_step_activity(definition: WorkflowDefinition, step_id: str) -> Tuple[CodeResolution, bool]:
    step = next((s for s in definition.steps if s.id == step_id), None)
    if step is None:
        raise RebuildError(f"Step '{step_id}' is not in workflow '{definition.name}'.")
    stype = getattr(step.type, "value", step.type)
    if stype != "tool":
        raise RebuildError(f"Step '{step_id}' is a {stype} step, not an activity step.")
    from app.layers.codegen import resolve_code_need

    resolution = await resolve_code_need(_need_for(definition, step))
    if resolution.status not in ("reused", "built", "pending_approval"):
        return resolution, False
    cfg = dict(step.config or {})
    cfg["tool_name"] = resolution.name or cfg.get("tool_name")
    if resolution.version is not None:
        cfg["tool_version"] = resolution.version
    else:
        cfg.pop("tool_version", None)
    if resolution.requirement is not None:
        cfg["code_requirement"] = resolution.requirement.as_request()
    step.config = cfg
    return resolution, True
