"""The workflow store and the local DAG executor.

Persists workflow definitions in SQLite and runs a workflow locally: sequential
steps, parallel groups via ``asyncio.gather``, conditions, workflow rules, cancel
and terminate (between steps only), live step rows, per-execution logs and a trace.
This is the engine used when a workflow is not, or cannot be, run by the workflow
worker. It has its own engine, session factory and declarative base; the tables are
created at import. Step outputs that are dicts are stored JSON-encoded under
``step_<id>_output`` and their keys are also spread into the variables.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import Column, DateTime, String, Text, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import settings
from app.db_tuning import engine_kwargs, tune
from app.services.workflow_engine.models import StepResult, StepType, WorkflowDefinition, WorkflowRun, WorkflowStatus

logger = logging.getLogger(__name__)

_engine = create_engine(settings.DATABASE_URL, **engine_kwargs(settings.DATABASE_URL))
tune(_engine)
_Session = sessionmaker(autocommit=False, autoflush=False, bind=_engine)
_Base = declarative_base()


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class _WorkflowRecord(_Base):
    __tablename__ = "workflow_definitions"

    workspace_id = Column(String, index=True, nullable=True)
    name = Column(String, primary_key=True)
    definition_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class _DeletedWorkflowRecord(_Base):
    __tablename__ = "deleted_workflows"

    workspace_id = Column(String, index=True, nullable=True)
    name = Column(String, primary_key=True)
    deleted_at = Column(DateTime, default=_now)


_Base.metadata.create_all(bind=_engine)

try:
    from app.auth import scoping

    scoping.register(_WorkflowRecord, _DeletedWorkflowRecord)
except Exception:  # pragma: no cover
    pass

MAX_STEPS = 50

_execution_store: Dict[str, WorkflowRun] = {}
_stop_requests: Dict[str, WorkflowStatus] = {}


# =========================================================================== store
def _annotate_workflow(definition: WorkflowDefinition) -> None:
    try:
        from app.catalog import tagging

        parts: List[str] = [definition.name, definition.description or ""]
        for s in definition.steps:
            cfg = s.config or {}
            for value in (s.id, s.description, cfg.get("agent_id"), cfg.get("tool_name"), cfg.get("query_template")):
                if value:
                    parts.append(str(value)[:200])
        tagging.annotate_workflow(definition.name, "\n".join(parts))
    except Exception as exc:  # noqa: BLE001 - best effort
        logger.debug("workflow annotation skipped for %s: %s", definition.name, exc)


def save_workflow(definition: WorkflowDefinition) -> str:
    forget_deleted_workflow(definition.name)
    try:
        from app.workflow_inputs import designer

        designer.finalise_definition(definition)  # mutates input_schema; returns True when it changed
    except Exception as exc:  # noqa: BLE001 - best effort
        logger.debug("finalise_definition skipped for %s: %s", definition.name, exc)
    payload = definition.model_dump_json(exclude={"created_at", "updated_at"})
    db = _Session()
    try:
        row = db.get(_WorkflowRecord, definition.name)
        if row is None:
            row = _WorkflowRecord(name=definition.name, definition_json=payload)
            db.add(row)
        else:
            row.definition_json = payload
            row.updated_at = _now()
        db.commit()
    finally:
        db.close()
    _annotate_workflow(definition)
    return definition.name


def _iso_z(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.replace(tzinfo=None).isoformat() + "Z"


def _from_record(row: _WorkflowRecord) -> Optional[WorkflowDefinition]:
    try:
        data = json.loads(row.definition_json)
        data["created_at"] = _iso_z(row.created_at)
        data["updated_at"] = _iso_z(row.updated_at)
        return WorkflowDefinition.model_validate(data)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Workflow %s could not be read: %s", getattr(row, "name", "?"), exc)
        return None


def get_workflow(name: str) -> Optional[WorkflowDefinition]:
    db = _Session()
    try:
        row = db.get(_WorkflowRecord, name)
        return _from_record(row) if row is not None else None
    finally:
        db.close()


def list_workflows() -> List[WorkflowDefinition]:
    db = _Session()
    try:
        rows = db.query(_WorkflowRecord).order_by(_WorkflowRecord.updated_at.desc()).all()
        return [wf for wf in (_from_record(r) for r in rows) if wf is not None]
    finally:
        db.close()


def delete_workflow(name: str) -> bool:
    db = _Session()
    try:
        row = db.get(_WorkflowRecord, name)
        if row is not None:
            db.delete(row)
        if db.get(_DeletedWorkflowRecord, name) is None:
            db.add(_DeletedWorkflowRecord(name=name))
        db.commit()
        return row is not None
    finally:
        db.close()


def deleted_workflow_names() -> List[str]:
    db = _Session()
    try:
        return [r.name for r in db.query(_DeletedWorkflowRecord).all()]
    finally:
        db.close()


def forget_deleted_workflow(name: str) -> None:
    db = _Session()
    try:
        row = db.get(_DeletedWorkflowRecord, name)
        if row is not None:
            db.delete(row)
            db.commit()
    finally:
        db.close()


# =========================================================================== executions
def request_stop(execution_id: str, terminate: bool = False) -> bool:
    run = _execution_store.get(execution_id)
    if run is None or run.status not in (WorkflowStatus.PENDING, WorkflowStatus.RUNNING):
        return False
    _stop_requests[execution_id] = WorkflowStatus.TERMINATED if terminate else WorkflowStatus.CANCELLED
    return True


def _running_result(step_id: str) -> StepResult:
    return StepResult(step_id=step_id, status="running", started_at_ms=int(time.time() * 1000))


def _visible_names() -> Optional[set]:
    from app.auth.context import current_workspace_id

    if not current_workspace_id():
        return None
    db = _Session()
    try:
        return {r.name for r in db.query(_WorkflowRecord.name).all()}
    finally:
        db.close()


def get_execution(execution_id: str) -> Optional[WorkflowRun]:
    run = _execution_store.get(execution_id)
    if run is not None:
        names = _visible_names()
        if names is None or run.workflow_name in names:
            return run
        return None
    from app.services.workflow_engine import run_history

    return run_history.load(execution_id)


def _sort_key(run: WorkflowRun) -> float:
    st = run.start_time
    if st is None:
        return 0.0
    if st.tzinfo is None:
        st = st.replace(tzinfo=timezone.utc)
    return st.timestamp()


def list_executions() -> List[WorkflowRun]:
    from app.services.workflow_engine import run_history

    names = _visible_names()
    live = {r.execution_id: r for r in _execution_store.values() if names is None or r.workflow_name in names}
    for run in run_history.recent():
        live.setdefault(run.execution_id, run)
    return sorted(live.values(), key=_sort_key, reverse=True)


def list_executions_for_workflow(name: str) -> List[WorkflowRun]:
    from app.services.workflow_engine import run_history

    live = {r.execution_id: r for r in _execution_store.values() if r.workflow_name == name}
    for run in run_history.recent(name):
        live.setdefault(run.execution_id, run)
    return sorted(live.values(), key=_sort_key, reverse=True)


def live_runs() -> List[WorkflowRun]:
    return list(_execution_store.values())


async def execute_workflow(name: str, input_vars: Optional[Dict[str, Any]] = None, execution_id: Optional[str] = None,
                           wait_for_result: bool = False) -> WorkflowRun:
    from app.observability import tracing
    from app.services.workflow_engine import run_history

    execution_id = execution_id or f"local-{uuid.uuid4()}"
    input_vars = dict(input_vars or {})
    workflow = get_workflow(name)
    placeholder = WorkflowRun(execution_id=execution_id, workflow_name=name, status=WorkflowStatus.RUNNING,
                              start_time=datetime.now(timezone.utc), variables=input_vars)
    _execution_store[execution_id] = placeholder
    await run_history.record(placeholder)
    attrs = {
        tracing.GEN_AI_WORKFLOW_NAME: name,
        "app.workflow.description": (workflow.description if workflow else "") or "",
        "app.workflow.step_count": len(workflow.steps) if workflow else 0,
        "app.workflow.entry_step": (workflow.entry_step if workflow else "") or "",
        "app.workflow.rules": [r.rule_id for r in (workflow.rules if workflow else [])],
        "app.execution.id": execution_id, "app.execution.source": "local", "app.workflow.input": input_vars,
    }
    run = placeholder
    with tracing.rule_tally() as tally:
        with tracing.span(f"workflow {name}", "workflow", attrs=attrs, root=True, link_current=True,
                          forced_ids=tracing.workflow_root_ids(execution_id)) as span:
            try:
                run = await _execute_workflow(name, input_vars, execution_id)
            except BaseException as exc:  # cancellation or a crash
                run = _execution_store.get(execution_id) or placeholder
                cancelled = isinstance(exc, asyncio.CancelledError)
                run.status = WorkflowStatus.TERMINATED if cancelled else WorkflowStatus.FAILED
                run.end_time = datetime.now(timezone.utc)
                run.result = {"error": "The run was stopped." if cancelled else str(exc)}
                await asyncio.shield(run_history.record(run))
                raise
            await run_history.record(run)
            result = run.result if isinstance(run.result, dict) else {}
            failed = next((s.step_id for s in run.step_results if s.status == "failed"), None)
            tracing.set_attrs(span, {
                "app.workflow.status": run.status.value, "app.workflow.output": run.result,
                "app.workflow.steps_run": len(run.step_results), "app.workflow.failed_step": failed or "",
                "app.workflow.blocked_by_rule": bool(result.get("blocked_by_rule")), **tracing.tally_attrs(tally),
            })
            if run.status == WorkflowStatus.FAILED:
                tracing.mark_error(span, result.get("error") or "workflow failed", error_type="workflow_failed")
    try:
        await asyncio.to_thread(tracing.flush)
    except Exception:  # noqa: BLE001
        pass
    return run


def _store_output(run: WorkflowRun, step_id: str, output: Any) -> None:
    run.variables[f"step_{step_id}_output"] = json.dumps(output, ensure_ascii=False, default=str) \
        if isinstance(output, dict) else output
    if isinstance(output, dict):
        for k, v in output.items():
            run.variables[k] = v


def _replace_row(run: WorkflowRun, result: StepResult) -> None:
    for i, existing in enumerate(run.step_results):
        if existing.step_id == result.step_id and existing.status == "running":
            if result.started_at_ms is None:
                result.started_at_ms = existing.started_at_ms
            run.step_results[i] = result
            return
    run.step_results.append(result)


async def _execute_workflow(name: str, input_vars: Dict[str, Any], execution_id: str) -> WorkflowRun:
    from app.services.workflow_engine import execution_logs
    from app.services.workflow_engine.output_contracts import attach_output_contracts
    from app.services.workflow_engine.step_runners import run_step

    workflow = get_workflow(name)
    if workflow is None:
        raise ValueError(f"Workflow '{name}' not found")
    run = WorkflowRun(execution_id=execution_id, workflow_name=name, status=WorkflowStatus.RUNNING,
                      start_time=datetime.now(timezone.utc), variables={**(workflow.variables or {}), **input_vars})
    _execution_store[execution_id] = run
    _stop_requests.pop(execution_id, None)
    execution_logs.install()
    exec_token = execution_logs.CURRENT_EXECUTION.set(execution_id)
    wf_token = None
    try:
        steps = [s.model_copy(deep=True) for s in workflow.steps]
        attach_output_contracts(steps)
        by_id = {s.id: s for s in steps}
        groups: Dict[str, List[Any]] = {}
        for s in steps:
            if s.parallel_group:
                groups.setdefault(s.parallel_group, []).append(s)

        rules: List[Any] = []
        max_steps = MAX_STEPS
        rules_engine = rules_runtime = None
        try:
            from app.rules import engine as rules_engine
            from app.rules import runtime as rules_runtime
            from app.rules import store as rules_store

            refs = [r.model_dump() for r in (workflow.rules or [])]
            rules = list(rules_store.effective_rules("workflow", refs, subject_id=name) or [])
            wf_token = rules_runtime.activate_workflow(rules, "workflow", name)
            max_steps = rules_engine.step_limit(rules, MAX_STEPS)
            outcomes, refusal = rules_engine.check_workflow_input(input_vars, rules)
            if outcomes:
                rules_runtime.record(outcomes, "workflow", name, None, rules_runtime.current_workflow())
            if refusal:
                run.status = WorkflowStatus.FAILED
                run.result = {"error": refusal, "blocked_by_rule": True}
                run.end_time = datetime.now(timezone.utc)
                return run
        except ImportError:
            pass

        current = workflow.entry_step or (steps[0].id if steps else None)
        visited: List[str] = []
        last_output: Any = None
        while current and len(visited) < max_steps:
            stop = _stop_requests.pop(execution_id, None)
            if stop is not None:
                run.status = stop
                run.result = {"stopped_at": current,
                              "reason": "Terminated by user" if stop == WorkflowStatus.TERMINATED else "Cancelled by user",
                              "completed_steps": [s.step_id for s in run.step_results if s.status == "completed"]}
                run.end_time = datetime.now(timezone.utc)
                return run
            if current in visited:
                logger.warning("Workflow %s: step %s already ran — stopping (cycle)", name, current)
                break
            step = by_id.get(current)
            if step is None:
                raise ValueError(f"Step '{current}' does not exist in workflow '{name}'")
            group = groups.get(step.parallel_group or "") if step.parallel_group else None
            if group and len(group) > 1:
                pending = [g for g in group if g.id not in visited]
                if pending:
                    for g in pending:
                        run.step_results.append(_running_result(g.id))
                    snapshot = dict(run.variables)

                    async def one(member: Any) -> StepResult:
                        token = execution_logs.CURRENT_STEP.set(member.id)
                        try:
                            return await run_step(member, dict(snapshot))
                        finally:
                            execution_logs.CURRENT_STEP.reset(token)

                    results = await asyncio.gather(*(one(g) for g in pending), return_exceptions=True)
                    failed_id = None
                    for member, res in zip(pending, results):
                        visited.append(member.id)
                        if isinstance(res, BaseException):
                            res = StepResult(step_id=member.id, status="failed", error=str(res))
                            failed_id = failed_id or f"parallel_group:{step.parallel_group}"
                        _replace_row(run, res)
                        if res.status == "failed":
                            failed_id = failed_id or member.id
                    if failed_id:
                        err = next((r.error for r in run.step_results if r.status == "failed"), "step failed")
                        run.status = WorkflowStatus.FAILED
                        run.result = {"error": err, "failed_step": failed_id}
                        run.end_time = datetime.now(timezone.utc)
                        return run
                    for member, res in zip(pending, results):
                        _store_output(run, member.id, res.output)
                        last_output = res.output
                current = group[0].next_steps[0] if group[0].next_steps else None
                continue

            run.step_results.append(_running_result(step.id))
            token = execution_logs.CURRENT_STEP.set(step.id)
            try:
                result = await run_step(step, run.variables)
            finally:
                execution_logs.CURRENT_STEP.reset(token)
            _replace_row(run, result)
            visited.append(step.id)
            if result.status == "failed":
                run.status = WorkflowStatus.FAILED
                run.result = {"error": result.error, "failed_step": step.id}
                run.end_time = datetime.now(timezone.utc)
                return run
            _store_output(run, step.id, result.output)
            last_output = result.output
            stype = step.type.value if isinstance(step.type, StepType) else str(step.type)
            if stype == StepType.CONDITION.value and isinstance(result.output, dict):
                current = result.output.get("next_step")
            else:
                current = step.next_steps[0] if step.next_steps else None

        if current and len(visited) >= max_steps and max_steps < MAX_STEPS and rules_engine is not None:
            rule = next((r for r in rules if getattr(r, "type", None) == "step_limit" or
                         (isinstance(r, dict) and r.get("type") == "step_limit")), None)
            rule_name = getattr(rule, "name", None) or (rule.get("name") if isinstance(rule, dict) else "step_limit")
            message = f"Blocked by rule '{rule_name}': stopped after {len(visited)} steps."
            try:
                rules_runtime.record([{"rule": rule_name, "outcome": "blocked", "message": message}], "workflow", name,
                                     None, rules_runtime.current_workflow())
            except Exception:  # noqa: BLE001
                pass
            run.status = WorkflowStatus.FAILED
            run.result = {"error": message, "blocked_by_rule": True}
            run.end_time = datetime.now(timezone.utc)
            return run
        run.status = WorkflowStatus.COMPLETED
        run.result = last_output
        run.end_time = datetime.now(timezone.utc)
        return run
    except Exception as exc:  # noqa: BLE001
        logger.exception("Workflow %s failed", name)
        run.status = WorkflowStatus.FAILED
        run.result = {"error": str(exc)}
        run.end_time = datetime.now(timezone.utc)
        return run
    finally:
        execution_logs.CURRENT_EXECUTION.reset(exec_token)
        if wf_token is not None:
            try:
                from app.rules import runtime as rules_runtime_

                rules_runtime_.reset_workflow(wf_token)
            except Exception:  # noqa: BLE001
                pass
