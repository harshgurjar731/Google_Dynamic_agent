"""Rebuild a tool or activity version from a failure seen at run time.

The error text, the user's comment, the failing input and the expected output become a
new version of the same tool, built through the code-requirement pipeline with
``origin="feedback"``. Workflows pinned to the failed version then move to the new one.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.specs import CodeNeed, CodeRequirement

logger = logging.getLogger(__name__)

_SPEC_FIELDS = ("name", "description", "purpose", "kind", "input_schema", "output_schema", "examples",
                "api_details", "secrets", "side_effects", "http_fixtures", "regression_inputs")
_MAX_REGRESSION_INPUTS = 20


class RebuildError(ValueError):
    """The rebuild request cannot start."""


def spec_from_record(record: Dict[str, Any]) -> Dict[str, Any]:
    spec = record.get("spec")
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except ValueError:
            spec = None
    if isinstance(spec, dict) and spec.get("name"):
        return {k: copy.deepcopy(spec[k]) for k in _SPEC_FIELDS if k in spec}
    schema = record.get("schema") or {}
    if isinstance(schema, str):
        try:
            schema = json.loads(schema)
        except ValueError:
            schema = {}
    fn = (schema or {}).get("function") or schema or {}
    return {
        "name": record.get("name") or fn.get("name"),
        "description": fn.get("description") or record.get("description") or "",
        "purpose": record.get("purpose") or "tool",
        "kind": record.get("kind") or "pure",
        "input_schema": fn.get("parameters") or {"type": "object", "properties": {}, "required": []},
        "output_schema": record.get("output_schema"),
        "side_effects": record.get("side_effects") or "none",
        "examples": [],
    }


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def build_request(record: Dict[str, Any], error: Optional[str] = None, comment: Optional[str] = None,
                  failing_input: Optional[Dict[str, Any]] = None,
                  expected_output: Any = None) -> Tuple[Dict[str, Any], List[str]]:
    error = (error or "").strip()
    comment = (comment or "").strip()
    if not error and not comment:
        raise RebuildError("Paste the error, or say what should change — a rebuild needs one of them.")
    req = spec_from_record(record)
    if failing_input is not None:
        kept = [i for i in (req.get("regression_inputs") or []) if not _same(i, failing_input)]
        kept.append(failing_input)
        req["regression_inputs"] = kept[-_MAX_REGRESSION_INPUTS:]
    if expected_output is not None and failing_input is not None:
        examples = [e for e in (req.get("examples") or []) if not _same(e.get("input"), failing_input)]
        examples.append({"input": failing_input, "output": expected_output,
                         "note": "Added from a failed run: the rebuilt version must produce this."})
        req["examples"] = examples
    feedback: Dict[str, Any] = {"previous_code": record.get("source_code") or record.get("code") or "",
                                "runtime_error": error, "comment": comment}
    if failing_input is not None:
        feedback["failing_input"] = failing_input
    if expected_output is not None:
        feedback["expected_output"] = expected_output
    req["feedback"] = feedback
    guidance = [g for g in (comment, f"Error seen at run time: {error}" if error else "") if g]
    return req, guidance


async def rebuild_from_failure(tool_id: Any, error: Optional[str] = None, comment: Optional[str] = None,
                               failing_input: Optional[Dict[str, Any]] = None, expected_output: Any = None,
                               update_workflows: bool = True,
                               on_event: Optional[Callable[[Dict[str, Any]], Any]] = None) -> Dict[str, Any]:
    from app.layers.codegen import resolve_code_need
    from app.services.tool_resolver import resolution_to_result, tool_resolver

    record = await tool_resolver.get_tool(tool_id)
    if not record:
        raise RebuildError(f"Tool version {tool_id} was not found.")
    req, guidance = build_request(record, error, comment, failing_input, expected_output)
    need = CodeNeed(purpose=req.get("purpose") or "tool", origin="feedback", name_hint=req.get("name"),
                    intent=req.get("description") or "", guidance="\n".join(guidance),
                    requirement=CodeRequirement.from_dict(req))
    must = [failing_input] if failing_input is not None else []
    resolution = await resolve_code_need(need, on_event=on_event, must_succeed=must)
    result = resolution_to_result(resolution)
    result["previous_version"] = record.get("version")
    result["previous_tool_id"] = tool_id
    result["repinned"] = []
    if resolution.status == "built" and update_workflows:
        new_req = resolution.requirement.as_request() if resolution.requirement else req
        result["repinned"] = await asyncio.to_thread(repin_workflows, resolution.name or req.get("name"),
                                                     record.get("version"), resolution.version, new_req)
    return result


def repin_workflows(name: str, old_version: Any, new_version: Any,
                    requirement: Dict[str, Any]) -> List[Dict[str, Any]]:
    from app.services.workflow_engine import engine

    clean = {k: v for k, v in (requirement or {}).items() if k != "feedback"}
    changed: List[Dict[str, Any]] = []
    for wf in engine.list_workflows():
        steps_changed: List[str] = []
        for step in wf.steps:
            if getattr(step.type, "value", step.type) != "tool":
                continue
            cfg = dict(step.config or {})
            if cfg.get("tool_name") != name:
                continue
            pinned = cfg.get("tool_version")
            if pinned not in (None, "") and str(pinned) != str(old_version):
                continue  # held on another version on purpose
            if pinned not in (None, "") and new_version is not None:
                cfg["tool_version"] = new_version
            new_req = copy.deepcopy(clean)
            old_req = cfg.get("code_requirement") or {}
            if not new_req.get("checks") and old_req.get("checks"):
                new_req["checks"] = old_req["checks"]  # the workflow's own checks
            cfg["code_requirement"] = new_req
            step.config = cfg
            steps_changed.append(step.id)
        if steps_changed:
            engine.save_workflow(wf)
            changed.append({"workflow_name": wf.name, "steps": steps_changed, "is_deployed": wf.is_deployed})
    return changed
