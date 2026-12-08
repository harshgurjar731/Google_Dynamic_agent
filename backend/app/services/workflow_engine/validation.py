"""Structural validation of a ``WorkflowDefinition``.

The gate that stops a malformed DAG reaching the compiler, the local engine or the
workflow server. Runs on live builder validation (non-blocking), on save and on publish
(errors block). Every issue has a stable ``code`` so the frontend can attach a fix
without matching on message text. Pure: no I/O.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set

from app.services.workflow_engine.models import (
    StepType,
    ValidationIssue,
    ValidationResponse,
    WorkflowDefinition,
    WorkflowStep,
)

MAX_STEPS = 50
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
_STEP_ID_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
_ON_TIMEOUT = ("fail", "approve", "escalate")


def _type(step: WorkflowStep) -> str:
    t = step.type
    return getattr(t, "value", t)


class _Issues:
    def __init__(self) -> None:
        self.items: List[ValidationIssue] = []

    def error(self, code: str, message: str, step_id: Optional[str] = None, field: Optional[str] = None) -> None:
        self.items.append(ValidationIssue(severity="error", code=code, message=message, step_id=step_id, field=field))

    def warn(self, code: str, message: str, step_id: Optional[str] = None, field: Optional[str] = None) -> None:
        self.items.append(ValidationIssue(severity="warning", code=code, message=message, step_id=step_id,
                                          field=field))


def _finalise(issues: List[ValidationIssue]) -> ValidationResponse:
    errors = sum(1 for i in issues if i.severity == "error")
    warnings = sum(1 for i in issues if i.severity == "warning")
    return ValidationResponse(valid=errors == 0, issues=issues, error_count=errors, warning_count=warnings)


# --------------------------------------------------------------------------- per-step checks
def _is_object_schema(schema: Any) -> bool:
    return isinstance(schema, dict) and schema.get("type") == "object"


def _check_agent(step: WorkflowStep, out: _Issues) -> None:
    cfg = step.config or {}
    if not cfg.get("agent_id") and not cfg.get("model") and not cfg.get("instructions"):
        out.error("agent.missing_binding",
                  f"Agent step '{step.id}' has no agent: pick an agent, or give it a model and instructions.",
                  step.id, "agent_id")
    query = cfg.get("query_template") or cfg.get("query")
    if not (isinstance(query, str) and query.strip()):
        out.warn("agent.empty_query", f"Agent step '{step.id}' has no query; the agent receives the previous "
                                      f"output only.", step.id, "query_template")
    if "output_schema" in cfg and cfg.get("output_schema") is not None:
        schema = cfg["output_schema"]
        if not _is_object_schema(schema):
            out.error("agent.bad_output_schema",
                      f"Agent step '{step.id}' has an output schema that is not an object schema. Use for example "
                      f'{{"type": "object", "properties": {{"decision": {{"type": "string"}}}}}}.',
                      step.id, "output_schema")
            return
        props = schema.get("properties") or {}
        if not props:
            out.warn("agent.empty_output_schema", f"Agent step '{step.id}' has an output schema with no "
                                                  f"properties, so nothing is extracted.", step.id, "output_schema")
        missing = [r for r in (schema.get("required") or []) if r not in props]
        if missing:
            out.warn("agent.bad_output_schema", f"Agent step '{step.id}' requires fields that are not declared: "
                                                f"{', '.join(missing)}.", step.id, "output_schema")


def _check_tool(step: WorkflowStep, out: _Issues) -> None:
    cfg = step.config or {}
    if not cfg.get("tool_name"):
        out.error("tool.missing_name", f"Tool step '{step.id}' has no tool (activity) name.", step.id, "tool_name")
    args = cfg.get("arguments") if "arguments" in cfg else cfg.get("arguments_template")
    if args is not None and not isinstance(args, dict):
        out.error("tool.bad_arguments", f"Tool step '{step.id}' has arguments that are not an object of "
                                        f"name -> value.", step.id, "arguments")


def _check_connector(step: WorkflowStep, out: _Issues) -> None:
    cfg = step.config or {}
    if not (cfg.get("connector_id") or cfg.get("connector_name")):
        out.error("connector.missing_connector", f"Connector step '{step.id}' has no connector.", step.id,
                  "connector_id")
    if not cfg.get("tool_name"):
        out.error("connector.missing_tool", f"Connector step '{step.id}' has no connector tool.", step.id,
                  "tool_name")
    args = cfg.get("arguments")
    if args is not None and not isinstance(args, dict):
        out.error("connector.bad_arguments", f"Connector step '{step.id}' has arguments that are not an object of "
                                             f"name -> value.", step.id, "arguments")
    elif not args:
        out.warn("connector.no_arguments",
                 f"Connector step '{step.id}' sends no arguments. If the arguments depend on the conversation, "
                 f"attach the connector to an agent instead and let it decide.", step.id, "arguments")


def _check_condition(step: WorkflowStep, ids: Set[str], out: _Issues) -> None:
    from app.services.workflow_engine.expression_sandbox import check_condition

    cfg = step.config or {}
    expr = cfg.get("expression")
    if not (expr or "").strip():
        out.error("condition.missing_expression", f"Condition step '{step.id}' has no expression.", step.id,
                  "expression")
    else:
        problem = check_condition(expr)
        if problem:
            out.error("condition.cannot_evaluate", f"Condition step '{step.id}': {problem}", step.id, "expression")
    branches = [b for b in (cfg.get("true_step"), cfg.get("false_step")) if b]
    if not branches and not step.next_steps:
        out.error("condition.no_branches", f"Condition step '{step.id}' has no true or false branch.", step.id,
                  "true_step")
    for key in ("true_step", "false_step"):
        target = cfg.get(key)
        if target and target not in ids:
            out.error("condition.dangling_branch", f"Condition step '{step.id}' {key.replace('_step', '')} branch "
                                                   f"points to unknown step '{target}'.", step.id, key)


def _check_transform(step: WorkflowStep, out: _Issues) -> None:
    from app.services.workflow_engine.expression_sandbox import check_transform

    cfg = step.config or {}
    code = cfg.get("transform_code")
    if not (code or "").strip() and not cfg.get("mappings"):
        out.error("transform.empty", f"Transform step '{step.id}' needs transform code or mappings.", step.id,
                  "transform_code")
        return
    if (code or "").strip():
        problem = check_transform(code)
        if problem:
            out.error("transform.cannot_run", f"Transform step '{step.id}': {problem}", step.id, "transform_code")


def _check_human_review(step: WorkflowStep, ids: Set[str], out: _Issues) -> None:
    cfg = step.config or {}
    if step.parallel_group:
        out.error("human_review.parallel", f"Human review step '{step.id}' cannot be in a parallel group: a "
                                           f"review pauses the run.", step.id, "parallel_group")
    subject = cfg.get("review_of")
    if subject and subject not in ids:
        out.error("human_review.unknown_subject", f"Human review step '{step.id}' reviews unknown step "
                                                  f"'{subject}'.", step.id, "review_of")
    on_timeout = cfg.get("on_timeout")
    if on_timeout and on_timeout not in _ON_TIMEOUT:
        out.error("human_review.on_timeout", f"Human review step '{step.id}': on_timeout must be fail, approve or "
                                             f"escalate.", step.id, "on_timeout")
    if not cfg.get("reviewer_role") and not cfg.get("escalate_to"):
        out.warn("human_review.no_reviewer", f"Human review step '{step.id}' names no reviewer role; anyone who can "
                                             f"review runs may decide.", step.id, "reviewer_role")


# --------------------------------------------------------------------------- graph helpers
def _successors(step: WorkflowStep, ids: Set[str]) -> List[str]:
    out = list(step.next_steps or [])
    if _type(step) == StepType.CONDITION.value:
        cfg = step.config or {}
        out += [cfg.get("true_step"), cfg.get("false_step")]
    return [s for s in dict.fromkeys(out) if s and s in ids]


def _groups(steps: Iterable[WorkflowStep]) -> Dict[str, List[WorkflowStep]]:
    groups: Dict[str, List[WorkflowStep]] = {}
    for s in steps:
        if s.parallel_group:
            groups.setdefault(s.parallel_group, []).append(s)
    return groups


def _find_cycle(by_id: Dict[str, WorkflowStep], ids: Set[str], starts: List[str]) -> Optional[List[str]]:
    WHITE, GREY, BLACK = 0, 1, 2
    colour = {i: WHITE for i in ids}
    for start in starts:
        if colour.get(start) != WHITE:
            continue
        stack = [(start, iter(_successors(by_id[start], ids)))]
        path = [start]
        colour[start] = GREY
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                colour[node] = BLACK
                stack.pop()
                path.pop()
                continue
            if colour.get(nxt) == GREY:
                return path[path.index(nxt):] + [nxt]
            if colour.get(nxt) == WHITE:
                colour[nxt] = GREY
                stack.append((nxt, iter(_successors(by_id[nxt], ids))))
                path.append(nxt)
    return None


# --------------------------------------------------------------------------- inputs
def _validate_input_schema(definition: WorkflowDefinition, out: _Issues) -> None:
    from app.workflow_inputs import schema as input_schema

    seen: Set[str] = set()
    for field in definition.input_schema or []:
        name = (field or {}).get("name")
        if not input_schema.valid_name(name):
            out.error("input.bad_name", f"Input name '{name}' must start with a letter or underscore and use only "
                                        f"letters, digits and underscores.", None, "input_schema")
            continue
        if name in seen:
            out.error("input.duplicate", f"Input '{name}' is declared more than once.", None, "input_schema")
            continue
        seen.add(name)
        raw_type = (field or {}).get("type")
        if raw_type and input_schema.normalise_type(raw_type) not in input_schema.INPUT_TYPES:
            out.warn("input.bad_type", f"Input '{name}' has unknown type '{raw_type}'; it is treated as text.",
                     None, "input_schema")
        if not input_schema.readers_of(definition, name):
            out.warn("input.unused", f"Input '{name}' is declared but no step reads it.", None, "input_schema")
        if input_schema.is_file_field(field):
            unknown = input_schema.unknown_accept(field)
            if unknown:
                out.error("input.bad_accept", f"File input '{name}' accepts unknown kinds: {', '.join(unknown)}.",
                          None, "input_schema")
            if not input_schema.consumer_agent_ids(definition, name):
                out.warn("input.document_no_agent", f"File input '{name}' is not read by any agent step, so its "
                                                    f"documents are not searched.", None, "input_schema")
    for name in input_schema.implicit_inputs(definition):
        out.warn("input.undeclared", f"The entry step reads '{name}', which is not a declared input.",
                 definition.entry_step, "input_schema")


# --------------------------------------------------------------------------- main
def validate_workflow(definition: WorkflowDefinition) -> ValidationResponse:
    out = _Issues()
    # identity
    if not _NAME_RE.match(definition.name or ""):
        out.error("workflow.bad_name", "Workflow name must be 3–64 characters, lowercase, starting with a letter, "
                                       "using only letters, digits and underscores.", None, "name")
    steps = list(definition.steps or [])
    if not steps:
        out.error("workflow.no_steps", "The workflow has no steps.")
        return _finalise(out.items)
    if len(steps) > MAX_STEPS:
        out.error("workflow.too_many_steps", f"The workflow has {len(steps)} steps; the limit is {MAX_STEPS}.")
    # ids
    ids: Set[str] = set()
    for s in steps:
        if not _STEP_ID_RE.match(s.id or ""):
            out.error("step.bad_id", f"Step id '{s.id}' must start with a letter or underscore and use only letters, "
                                     f"digits and underscores (at most 64).", s.id, "id")
        if s.id in ids:
            out.error("step.duplicate_id", f"Step id '{s.id}' is used more than once.", s.id, "id")
        ids.add(s.id)
    by_id = {s.id: s for s in steps}
    # entry
    if not definition.entry_step:
        out.error("workflow.no_entry", "The workflow has no entry step.", None, "entry_step")
    elif definition.entry_step not in ids:
        out.error("workflow.bad_entry", f"Entry step '{definition.entry_step}' is not a step of this workflow.",
                  None, "entry_step")
    # edges
    for s in steps:
        for nxt in s.next_steps or []:
            if nxt == s.id:
                out.error("step.self_loop", f"Step '{s.id}' points to itself.", s.id, "next_steps")
            elif nxt not in ids:
                out.error("step.dangling_edge", f"Step '{s.id}' points to unknown step '{nxt}'.", s.id, "next_steps")
        if _type(s) != StepType.CONDITION.value and len(s.next_steps or []) > 1:
            groups = {by_id[n].parallel_group for n in s.next_steps if n in by_id}
            if len(groups) != 1 or None in groups:
                out.warn("step.multiple_next", f"Step '{s.id}' has more than one next step; the engine follows only "
                                               f"the first. Use a parallel group to fan out.", s.id, "next_steps")
    # per step type
    for s in steps:
        t = _type(s)
        if t == StepType.AGENT.value:
            _check_agent(s, out)
        elif t == StepType.TOOL.value:
            _check_tool(s, out)
        elif t == StepType.CONNECTOR.value:
            _check_connector(s, out)
        elif t == StepType.CONDITION.value:
            _check_condition(s, ids, out)
        elif t == StepType.TRANSFORM.value:
            _check_transform(s, out)
        elif t == StepType.HUMAN_REVIEW.value:
            _check_human_review(s, ids, out)
    # parallel groups
    groups = _groups(steps)
    for name, members in groups.items():
        if len(members) == 1:
            out.warn("parallel.single_member", f"Parallel group '{name}' has only one step.", members[0].id,
                     "parallel_group")
        joins = {(m.next_steps or [None])[0] for m in members}
        if len(joins) > 1:
            out.error("parallel.divergent_join", f"Steps in parallel group '{name}' continue to different steps; "
                                                 f"they must all join at the same next step.", members[0].id,
                      "next_steps")
        for m in members:
            if _type(m) == StepType.CONDITION.value:
                out.error("parallel.condition_member", f"Condition step '{m.id}' cannot be in parallel group "
                                                       f"'{name}'.", m.id, "parallel_group")
    # reachability
    entry = definition.entry_step if definition.entry_step in ids else steps[0].id
    reached: Set[str] = set()
    todo = [entry]
    while todo:
        cur = todo.pop()
        if cur in reached:
            continue
        reached.add(cur)
        step = by_id[cur]
        todo.extend(_successors(step, ids))
        if step.parallel_group:
            todo.extend(m.id for m in groups.get(step.parallel_group, []))
    for s in steps:
        if s.id not in reached:
            out.warn("step.unreachable", f"Step '{s.id}' cannot be reached from the entry step.", s.id)
    # cycles
    cycle = _find_cycle(by_id, ids, [entry] + [s.id for s in steps])
    if cycle:
        out.error("workflow.cycle", "Workflow contains a cycle: " + " -> ".join(cycle))
    # inputs
    try:
        _validate_input_schema(definition, out)
    except Exception as exc:  # noqa: BLE001 - input checks never break validation
        out.warn("input.unchecked", f"Run inputs could not be checked: {exc}")
    # terminals
    if all(_successors(s, ids) for s in steps):
        out.error("workflow.no_terminal", "Every step continues to another step; the workflow never finishes.")
    return _finalise(out.items)


def format_errors(resp: ValidationResponse) -> str:
    parts = []
    for i in resp.issues:
        if i.severity != "error":
            continue
        where = f" {i.step_id}" if i.step_id else ""
        parts.append(f"[{i.code}]{where}: {i.message}")
    return "; ".join(parts)
