"""Test a built workflow's parts on request, without running the whole workflow.

Not a pytest file: production code called by the planner review's test action.
Activities are checked against their worked examples, agents are checked to exist in
the agent registry, and the definition is validated structurally.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List

from app.core.specs import CodeRequirement
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep
from app.services.workflow_engine.validation import validate_workflow

logger = logging.getLogger(__name__)


def _type(step: WorkflowStep) -> str:
    return getattr(step.type, "value", step.type)


def _row(step: WorkflowStep, status: str, detail: str) -> Dict[str, Any]:
    return {"step_id": step.id, "type": _type(step), "status": status, "detail": detail}


async def _approved_version(name: str, pinned: Any) -> Any:
    from app.services.tool_resolver import tool_resolver

    versions = await tool_resolver.get_tool_versions(name)
    for v in versions or []:
        status = (v.get("status") or "").lower()
        if status not in ("approved", "active"):
            continue
        if pinned not in (None, ""):
            if str(v.get("version")) == str(pinned):
                return v
        elif v.get("is_active"):
            return v
    return None


async def _test_tool(step: WorkflowStep) -> Dict[str, Any]:
    cfg = step.config or {}
    name = cfg.get("tool_name")
    if not name:
        return _row(step, "failed", "No activity is bound to this step.")
    req = CodeRequirement.from_dict(cfg.get("code_requirement")) if isinstance(cfg.get("code_requirement"), dict) \
        else None
    if req is not None and req.examples:
        from app.layers.codegen import smoke

        if smoke.smoke_testable(req):
            problems = smoke.smoke_test(req, {"tool_name": name, "version": cfg.get("tool_version")})
            if asyncio.iscoroutine(problems):
                problems = await problems
            problems = list(problems or [])
            if problems:
                return _row(step, "failed", "; ".join(str(p) for p in problems))
            return _row(step, "passed", f"matched {min(len(req.examples), 3)} worked example(s)")
    found = await _approved_version(name, cfg.get("tool_version"))
    if found is None:
        which = f"version {cfg.get('tool_version')}" if cfg.get("tool_version") not in (None, "") else "active version"
        return _row(step, "failed", f"Activity '{name}' has no approved {which}.")
    return _row(step, "passed", "exists (not executed — it has side effects or no worked examples)")


async def _test_agent(step: WorkflowStep, client: Any) -> Dict[str, Any]:
    cfg = step.config or {}
    agent_id = cfg.get("agent_id")
    if not agent_id and cfg.get("model"):
        return _row(step, "skipped", "inline model step — no agent to check")
    if not agent_id:
        return _row(step, "failed", "No agent is bound to this step.")
    await client.agents.get_async(agent_id)
    return _row(step, "passed", f"agent {agent_id} exists")


async def _test_step(step: WorkflowStep, client: Any) -> Dict[str, Any]:
    try:
        t = _type(step)
        if t == "tool":
            return await _test_tool(step)
        if t == "agent":
            return await _test_agent(step, client)
        return _row(step, "skipped", "not tested (connectors and other steps act on live systems)")
    except Exception as exc:  # noqa: BLE001 - one step never stops the others
        return _row(step, "failed", f"{type(exc).__name__}: {exc}")


async def test_workflow(definition: WorkflowDefinition, client: Any) -> Dict[str, Any]:
    validation = validate_workflow(definition)
    errors = [i.model_dump() for i in validation.issues if i.severity == "error"]
    steps: List[Dict[str, Any]] = list(await asyncio.gather(*(_test_step(s, client) for s in definition.steps)))
    passed = sum(1 for s in steps if s["status"] == "passed")
    failed = sum(1 for s in steps if s["status"] == "failed")
    skipped = len(steps) - passed - failed
    return {
        "workflow_name": definition.name,
        "passed": validation.valid and failed == 0,
        "validation": {"valid": validation.valid, "issues": errors},
        "steps": steps,
        "summary": f"{passed} passed, {failed} failed, {skipped} not tested",
    }


test_workflow.__test__ = False  # not a pytest test
