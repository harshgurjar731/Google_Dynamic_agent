"""One-click revision prompts derived from validation issue codes (no LLM).

Codes are matched, never messages: validation codes are stable. When nothing is wrong,
general improvements are offered instead.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

_BY_CODE: Dict[str, str] = {
    "agent.missing_binding": "Bind step '{step}' to an existing agent that can do its job, or give it a model and "
                             "instructions of its own.",
    "agent.empty_query": "Give step '{step}' a query that tells its agent exactly what to do with the data it "
                         "receives.",
    "agent.bad_output_schema": "Give step '{step}' an output schema that is an object with the fields later steps "
                               "read.",
    "agent.empty_output_schema": "Declare the fields step '{step}' should return, so later steps can read them.",
    "tool.missing_name": "Bind step '{step}' to an activity that does its job, building one if none exists.",
    "tool.bad_arguments": "Rewrite the arguments of step '{step}' as named values the activity accepts.",
    "connector.missing_connector": "Choose the connector step '{step}' should call.",
    "connector.missing_tool": "Choose which tool of the connector step '{step}' should call.",
    "connector.bad_arguments": "Rewrite the arguments of step '{step}' as named values the connector tool accepts.",
    "condition.missing_expression": "Give condition '{step}' an expression that decides which branch to take.",
    "condition.cannot_evaluate": "Rewrite the expression of condition '{step}' so it can be evaluated from the data "
                                 "available at that point.",
    "condition.no_branches": "Connect the true and false branches of condition '{step}'.",
    "condition.dangling_branch": "Point the branches of condition '{step}' at steps that exist.",
    "transform.empty": "Write the transform code of step '{step}' so it produces what the next step needs.",
    "transform.cannot_run": "Fix the transform code of step '{step}' so it runs and assigns its result to output.",
    "step.dangling_edge": "Reconnect step '{step}' to steps that exist.",
    "step.unreachable": "Connect step '{step}' into the flow, or remove it if it is not needed.",
    "step.multiple_next": "Make the steps after '{step}' a parallel group, or chain them in order.",
    "parallel.divergent_join": "Make every step in the parallel group with '{step}' continue to the same next step.",
    "workflow.cycle": "Remove the loop in the workflow so every run finishes.",
    "dataflow.argument_shape": "Fix the arguments of step '{step}' so each one gets data of the type the activity "
                               "expects.",
    "input.undeclared": "Declare the run inputs the first step reads, so the run form asks for them.",
}

_IMPROVEMENTS: List[Dict[str, Any]] = [
    {"kind": "improve", "title": "Add a human review",
     "prompt": "Add a human review step before the final result is used, so a person approves it."},
    {"kind": "improve", "title": "Run independent steps in parallel",
     "prompt": "Run the steps that do not depend on each other in parallel."},
    {"kind": "improve", "title": "Validate inputs first",
     "prompt": "Validate the inputs at the very start, and stop with a clear message when they are incomplete."},
    {"kind": "improve", "title": "Remove unneeded steps",
     "prompt": "Remove any step that does not contribute to the final result."},
]


def _get(issue: Any, key: str) -> Any:
    return issue.get(key) if isinstance(issue, dict) else getattr(issue, key, None)


def _prompt(code: str, step_id: Optional[str], message: str) -> str:
    template = _BY_CODE.get(code)
    if template and ("{step}" not in template or step_id):
        return template.format(step=step_id or "")
    where = f" in '{step_id}'" if step_id else ""
    return f"Fix this{where}: {message}"


def suggestions_for(issues: Any, limit: int = 6) -> List[Dict[str, Any]]:
    items = list(issues or [])
    items.sort(key=lambda i: 0 if _get(i, "severity") == "error" else 1)
    out: List[Dict[str, Any]] = []
    seen = set()
    for issue in items:
        code = _get(issue, "code") or ""
        step_id = _get(issue, "step_id")
        message = _get(issue, "message") or ""
        prompt = _prompt(code, step_id, message)
        if prompt in seen:
            continue
        seen.add(prompt)
        out.append({"kind": "fix", "severity": _get(issue, "severity") or "error", "code": code, "step_id": step_id,
                    "title": message, "prompt": prompt})
        if len(out) >= limit:
            break
    return out or [dict(i) for i in _IMPROVEMENTS]
