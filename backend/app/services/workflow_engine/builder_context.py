"""Context around a step in a hand-edited (possibly unsaved) workflow.

What runs before it (with output schemas), the workflow's inputs, and what reads its
result, so an activity written from the visual builder fits its neighbours instead of
renaming their fields. Also a fan-out fixer for hand-built graphs. Pure functions; the
definition is read as plain JSON and nothing in it is required.
"""
from __future__ import annotations

import copy
import re
from collections import deque
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.services.workflow_engine.argument_shapes import activity_contract

MAX_UPSTREAM = 6
_REF_RE = re.compile(r"step_([A-Za-z0-9_]+?)_output\b")


def _plain(obj: Any) -> Any:
    dump = getattr(obj, "model_dump", None)
    if callable(dump):
        return dump(mode="json")
    return obj


def _definition(definition: Any) -> Dict[str, Any]:
    d = _plain(definition)
    return d if isinstance(d, dict) else {}


def _steps(definition: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [s for s in (definition.get("steps") or []) if isinstance(s, dict) and s.get("id")]


def _kind(step: Dict[str, Any]) -> str:
    t = step.get("type") or ""
    return getattr(t, "value", t) if not isinstance(t, str) else t


def _targets(step: Dict[str, Any]) -> List[str]:
    cfg = step.get("config") or {}
    out = list(step.get("next_steps") or [])
    if _kind(step) == "condition":
        out += [cfg.get("true_step"), cfg.get("false_step")]
    return [t for t in dict.fromkeys(out) if t]


def _parents(steps: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    groups: Dict[str, List[str]] = {}
    for s in steps:
        if s.get("parallel_group"):
            groups.setdefault(s["parallel_group"], []).append(s["id"])
    group_of = {sid: g for g, members in groups.items() for sid in members}
    parents: Dict[str, List[str]] = {s["id"]: [] for s in steps}
    for s in steps:
        for t in _targets(s):
            members = groups.get(group_of.get(t, ""), [t]) if t in group_of else [t]
            for m in members:
                if s["id"] not in parents.setdefault(m, []):
                    parents[m].append(s["id"])
    return parents


def _ancestors(start: Iterable[str], parents: Dict[str, List[str]]) -> List[str]:
    seen: List[str] = []
    queue = deque(start)
    while queue:
        cur = queue.popleft()
        if cur in seen:
            continue
        seen.append(cur)
        queue.extend(parents.get(cur, []))
    return seen


def _describe_upstream(step: Dict[str, Any], catalog: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    cfg = step.get("config") or {}
    kind = _kind(step)
    out: Dict[str, Any] = {"id": step["id"], "kind": kind, "name": step.get("description") or step["id"],
                           "variable": f"step_{step['id']}_output"}
    if kind == "tool" and cfg.get("tool_name"):
        out["activity"] = cfg["tool_name"]
    contract = activity_contract(step, catalog) or {}
    schema = contract.get("output")
    if isinstance(schema, dict) and schema:
        out["output_schema"] = schema
        out["outputs"] = sorted((schema.get("properties") or {}).keys())
    elif kind == "agent":
        out["outputs"] = "the agent's answer as text (no declared schema)"
    elif kind == "transform":
        out["outputs"] = "whatever its transform code returns (no declared schema)"
    return out


def _describe_downstream(step: Dict[str, Any], catalog: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    cfg = step.get("config") or {}
    kind = _kind(step)
    out: Dict[str, Any] = {"id": step["id"], "kind": kind, "name": step.get("description") or step["id"]}
    if kind == "tool":
        if cfg.get("tool_name"):
            out["activity"] = cfg["tool_name"]
        contract = activity_contract(step, catalog) or {}
        schema = contract.get("input")
        if isinstance(schema, dict) and schema:
            out["input_schema"] = schema
            out["inputs"] = sorted((schema.get("properties") or {}).keys())
    elif kind == "agent":
        out["reads"] = str(cfg.get("query_template") or cfg.get("query") or "")[:600]
    elif kind == "condition":
        out["reads"] = str(cfg.get("expression") or "")[:300]
    return out


def _workflow_inputs(definition: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    fields = [f for f in definition.get("input_schema") or [] if isinstance(f, dict) and f.get("name")]
    if not fields:
        return None
    props = {}
    for f in fields:
        schema = f.get("schema") or {"type": f.get("type") or "string"}
        if f.get("description"):
            schema = {**schema, "description": f["description"]}
        props[f["name"]] = schema
    return {"id": "workflow_input", "kind": "input", "name": "What the workflow is started with",
            "variable": "(top level — referenced as {{field}})",
            "output_schema": {"type": "object", "properties": props,
                              "required": [f["name"] for f in fields if f.get("required")]},
            "outputs": sorted(props)}


def step_neighbours(definition: Any, after: Optional[Iterable[str]] = None, before: Iterable[str] = (),
                    step_id: Optional[str] = None,
                    catalog: Optional[Dict[str, Any]] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    d = _definition(definition)
    steps = _steps(d)
    by_id = {s["id"]: s for s in steps}
    parents = _parents(steps)
    if step_id and step_id in by_id:
        start = parents.get(step_id, [])
        downstream_ids = _targets(by_id[step_id])
    else:
        start = [a for a in (after or []) if a]
        downstream_ids = [b for b in (before or []) if b]
    upstream_ids = [a for a in _ancestors(start, parents) if a in by_id and a != step_id][:MAX_UPSTREAM]
    upstream = [_describe_upstream(by_id[a], catalog) for a in upstream_ids]
    inputs = _workflow_inputs(d)
    if inputs:
        upstream.append(inputs)
    downstream = [_describe_downstream(by_id[b], catalog) for b in downstream_ids if b in by_id]
    return upstream, downstream


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def reference_dependencies(definition: Any) -> Dict[str, List[str]]:
    d = _definition(definition)
    steps = _steps(d)
    ids = {s["id"] for s in steps}
    deps: Dict[str, List[str]] = {}
    for s in steps:
        found: List[str] = []
        for text in _strings(s.get("config") or {}):
            for m in _REF_RE.finditer(text):
                ref = m.group(1)
                if ref in ids and ref != s["id"] and ref not in found:
                    found.append(ref)
        deps[s["id"]] = found
    return deps


def fix_fan_outs(definition: Any) -> Tuple[Dict[str, Any], List[str]]:
    d = copy.deepcopy(_definition(definition))
    steps = _steps(d)
    for s in steps:
        s["type"] = _kind(s)
    from app.layers.workflow.topology_layer import normalise_graph

    changes = normalise_graph(steps, reference_dependencies(d)) or []
    return d, list(changes)
