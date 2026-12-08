"""Maps each validation issue code to the planning layer that owns it, so
``WorkflowValidationLayer`` can send the run back to the earliest responsible layer
with the problems listed. Only side-effect-free layers are owners, so nothing already
created is created twice.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

_OWNERS: Dict[str, str] = {
    "dataflow.": "data_flow",
    "tool.": "data_flow",
    "connector.no_arguments": "data_flow",
    "connector.bad_arguments": "data_flow",
    "agent.empty_query": "data_flow",
    "condition.cannot_evaluate": "data_flow",
    "condition.missing_expression": "data_flow",
    "transform.": "data_flow",
    "input.": "input_schema",
    "step.": "step_topology",
    "parallel.": "step_topology",
    "condition.dangling_branch": "step_topology",
    "condition.no_branches": "step_topology",
    "workflow.cycle": "step_topology",
    "workflow.no_terminal": "step_topology",
    "workflow.bad_entry": "step_topology",
    "workflow.no_entry": "step_topology",
    "agent.missing_binding": "step_topology",
    "human_review.": "oversight_placement",
}


def owner_of(code: Optional[str]) -> Optional[str]:
    code = code or ""
    best = ""
    for prefix in _OWNERS:
        if code.startswith(prefix) and len(prefix) > len(best):
            best = prefix
    return _OWNERS.get(best) if best else None


def _get(issue: Any, key: str) -> Any:
    return issue.get(key) if isinstance(issue, dict) else getattr(issue, key, None)


def by_owner(issues: Iterable[Any]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for issue in issues or []:
        code = _get(issue, "code") or ""
        owner = owner_of(code)
        if not owner:
            continue
        step = _get(issue, "step_id") or _get(issue, "step")
        where = f" step '{step}'" if step else ""
        out.setdefault(owner, []).append(f"[{code}]{where}: {_get(issue, 'message') or ''}".strip())
    return out
