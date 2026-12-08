"""Dry runs: a workflow run end to end with its side effects stubbed.

Used by the planner's Verify stage and the review's "Test". Agents, activities,
conditions and transforms run for real, because they are what the dry run tests;
connector calls and human reviews are stubbed. The flag is a ContextVar, so it
reaches parallel branches through ``asyncio.gather`` and never leaks into other
requests.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Iterator

from app.services.workflow_engine.models import StepResult, StepType

_ACTIVE: ContextVar[bool] = ContextVar("workflow_dry_run", default=False)


def active() -> bool:
    return bool(_ACTIVE.get())


@contextmanager
def enabled() -> Iterator[None]:
    token = _ACTIVE.set(True)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def _type(step: Any) -> str:
    t = getattr(step, "type", None)
    return getattr(t, "value", t) or ""


def stubs(step: Any) -> bool:
    return active() and _type(step) in (StepType.CONNECTOR.value, StepType.HUMAN_REVIEW.value)


def stub_result(step: Any, variables: Dict[str, Any]) -> StepResult:
    if _type(step) == StepType.HUMAN_REVIEW.value:
        return StepResult(step_id=step.id, status="completed",
                          output={"review": {"decision": "approved", "comment": "dry run — approved automatically",
                                             "decided_by": "dry-run", "dry_run": True}},
                          output_preview="Dry run: approved automatically")
    from app.services.workflow_engine.step_runners import resolve_connector_arguments

    cfg = step.config or {}
    tool = cfg.get("tool_name")
    try:
        args = resolve_connector_arguments(step, variables)
    except Exception as exc:  # noqa: BLE001
        return StepResult(step_id=step.id, status="failed", error=f"Dry run: connector arguments: {exc}")
    return StepResult(step_id=step.id, status="completed",
                      output={"dry_run": True, "connector": cfg.get("connector_name") or cfg.get("connector_id"),
                              "tool": tool, "would_send": args},
                      output_preview=f"Dry run: would call {tool}")
