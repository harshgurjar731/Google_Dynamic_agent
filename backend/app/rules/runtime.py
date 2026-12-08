"""The rules in force for the running agent and workflow, carried through context
variables down to the tool router and the step runners; recording of outcomes (to the
database and the trace), the tool-call guard and the chat summary.

Context copied into ``asyncio.gather`` branches still shares the same ``RuleContext``,
so outcomes recorded in branches land where the caller reads them. A refused tool call
is returned to the model as the tool's result, so the agent can explain it. An agent
step inside a workflow is governed by both its agent rules and the workflow's rules.
"""
from __future__ import annotations

import contextvars
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

_RANK = {"blocked": 0, "fixed": 1, "warned": 2, "applied": 3, "passed": 4}


@dataclass
class RuleContext:
    rules: List[Dict[str, Any]] = field(default_factory=list)
    scope: str = "agent"
    subject_id: Optional[str] = None
    conversation_id: Optional[str] = None
    outcomes: List[Dict[str, Any]] = field(default_factory=list)


ACTIVE_RULES: contextvars.ContextVar[Optional[RuleContext]] = contextvars.ContextVar("mdat_active_rules", default=None)
WORKFLOW_RULES: contextvars.ContextVar[Optional[RuleContext]] = contextvars.ContextVar("mdat_workflow_rules",
                                                                                         default=None)


def activate(rules: Iterable[Dict[str, Any]], scope: str = "agent", subject_id: Optional[str] = None,
             conversation_id: Optional[str] = None) -> contextvars.Token:
    return ACTIVE_RULES.set(RuleContext(list(rules or []), scope, subject_id, conversation_id))


def reset(token: Optional[contextvars.Token]) -> None:
    if token is None:
        return
    try:
        ACTIVE_RULES.reset(token)
    except ValueError:  # reset from a different context
        pass


def current() -> Optional[RuleContext]:
    return ACTIVE_RULES.get()


def activate_workflow(rules: Iterable[Dict[str, Any]], scope: str = "workflow",
                      subject_id: Optional[str] = None) -> contextvars.Token:
    return WORKFLOW_RULES.set(RuleContext(list(rules or []), scope, subject_id))


def reset_workflow(token: Optional[contextvars.Token]) -> None:
    if token is None:
        return
    try:
        WORKFLOW_RULES.reset(token)
    except ValueError:
        pass


def current_workflow() -> Optional[RuleContext]:
    return WORKFLOW_RULES.get()


def _execution_ids() -> Dict[str, Optional[str]]:
    try:
        from app.services.workflow_engine import execution_logs

        ex, st = execution_logs.CURRENT_EXECUTION.get(), execution_logs.CURRENT_STEP.get()
        if ex:
            return {"execution_id": ex, "step_id": st, "workflow_name": None}
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.observability import tracing

        info = tracing.temporal_activity_info()
        if info:
            return {"execution_id": info["execution_id"], "step_id": None, "workflow_name": info["workflow_type"]}
    except Exception:  # noqa: BLE001
        pass
    return {"execution_id": None, "step_id": None, "workflow_name": None}


def record(outcomes: Iterable[Dict[str, Any]], scope: str = "agent", subject_id: Optional[str] = None,
           conversation_id: Optional[str] = None, ctx: Optional[RuleContext] = None) -> List[Dict[str, Any]]:
    outcomes = [o for o in (outcomes or []) if o]
    if not outcomes:
        return []
    ids = _execution_ids()
    events = []
    for o in outcomes:
        ev = {**o, "scope": scope, "subject_id": subject_id, "conversation_id": conversation_id,
              "execution_id": o.get("execution_id") or ids["execution_id"], "step_id": o.get("step_id") or ids["step_id"]}
        ev.setdefault("rule_name", o.get("rule") or "")
        events.append(ev)
    if ctx is not None:
        ctx.outcomes.extend(events)
    try:
        from app.rules import store

        store.record_events(events)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Rule events not stored: %s", exc)
    try:
        from app.observability import tracing

        wf = ids.get("workflow_name") or (subject_id if scope == "workflow" else None)
        for ev in events:
            tracing.record_rule_outcome({**ev, "workflow_name": wf})
    except Exception:  # noqa: BLE001 - tracing failures are swallowed
        pass
    return events


def record_current(outcomes: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ctx = current()
    if ctx is None:
        return record(outcomes)
    return record(outcomes, ctx.scope, ctx.subject_id, ctx.conversation_id, ctx)


def guard_tool_call(tool_name: str, arguments: Any) -> Optional[str]:
    try:
        ctx = current()
        if ctx is None or not ctx.rules:
            return None
        from app.rules import engine

        outcomes, refusal = engine.check_tool_call(tool_name, arguments, ctx.rules)
        if outcomes:
            record(outcomes, ctx.scope, ctx.subject_id, ctx.conversation_id, ctx)
        return refusal
    except Exception as exc:  # noqa: BLE001
        logger.warning("Tool-call guard skipped: %s", exc)
        return None


def summarise(outcomes: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    best: Dict[str, Dict[str, Any]] = {}
    for o in outcomes or []:
        key = o.get("rule_id") or o.get("rule_name") or o.get("rule") or ""
        cur = best.get(key)
        if cur is None or _RANK.get(o.get("outcome"), 9) < _RANK.get(cur.get("outcome"), 9):
            best[key] = o
    rows = [{"rule_id": o.get("rule_id"), "name": o.get("rule_name") or o.get("rule"), "outcome": o.get("outcome"),
             "message": o.get("message") or "", "checkpoint": o.get("checkpoint")} for o in best.values()]
    rows.sort(key=lambda r: (_RANK.get(r["outcome"], 9), r["name"] or ""))
    return rows
