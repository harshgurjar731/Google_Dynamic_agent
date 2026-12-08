"""A plan-time data-flow check: finds ``{{step_<id>_output.<field>}}`` references to fields
the referenced activity's output schema does not declare, so validation rejects the plan
instead of the run failing. The step-id match is non-greedy: for ``step_a_b_output.x`` it
captures the shortest id before ``_output``.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterator, List

from app.core.specs import CodeNeed  # noqa: F401 - re-exported for callers

_REF = re.compile(r"\{\{\s*step_([A-Za-z0-9_]+?)_output\.([A-Za-z0-9_]+)")


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def _steps(dag: Any) -> List[Any]:
    if isinstance(dag, dict):
        return list(dag.get("steps") or [])
    return list(getattr(dag, "steps", None) or [])


def check_output_references(dag: Any, output_schemas: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    seen = set()
    for step in _steps(dag):
        sid = step.get("id") if isinstance(step, dict) else getattr(step, "id", None)
        config = step.get("config") if isinstance(step, dict) else getattr(step, "config", None)
        for text in _strings(config or {}):
            for m in _REF.finditer(text):
                ref, field = m.group(1), m.group(2)
                props = ((output_schemas or {}).get(ref) or {}).get("properties") or {}
                if not props or field in props:
                    continue
                key = (sid, ref, field)
                if key in seen:
                    continue
                seen.add(key)
                issues.append({"severity": "error", "code": "dataflow.unknown_output_field", "step_id": sid,
                               "field": field,
                               "message": f"Step '{sid}' reads '{field}' from step '{ref}', whose activity returns "
                                          f"only: {', '.join(props)}."})
    return issues
