"""Make an agent step produce the exact fields later steps read from it, and resolve
such field references tolerantly.

Without this, agents answered with renamed keys or wrapped everything in
``{"result": ...}``, and the next step failed with "Arguments reference ..., which
no earlier step produced". The contract is computed from the whole graph, so each
step carries its fields into both the local engine and a compiled worker.
``attach_output_contracts`` mutates the step configs it is given; callers pass copies.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, Iterator, List, Optional

MISSING = object()

_REF = re.compile(r"\{\{\s*step_([A-Za-z0-9_\-]+?)_output\.([A-Za-z0-9_\-]+)")
_ANY_STEP_REF = re.compile(r"\{\{\s*step_([A-Za-z0-9_\-]+?)_output\b")
_FENCE = re.compile(r"```(?:json|JSON)?\s*\n?(.*?)```", re.S)


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def _get(step: Any, key: str, default: Any = None) -> Any:
    if isinstance(step, dict):
        return step.get(key, default)
    return getattr(step, key, default)


def _config(step: Any) -> Dict[str, Any]:
    cfg = _get(step, "config")
    if cfg is None:
        cfg = {}
        if isinstance(step, dict):
            step["config"] = cfg
        else:
            step.config = cfg
    return cfg


def _type(step: Any) -> str:
    t = _get(step, "type")
    return getattr(t, "value", t) or ""


def referenced_fields(steps: Iterable[Any]) -> Dict[str, List[str]]:
    found: Dict[str, set] = {}
    for step in steps:
        for text in _strings(_get(step, "config") or {}):
            for sid, field in _REF.findall(text):
                if sid != _get(step, "id"):
                    found.setdefault(sid, set()).add(field)
    return {sid: sorted(fields) for sid, fields in found.items()}


def checked_requirements(steps: Iterable[Any]) -> Dict[str, List[str]]:
    """For each checking activity, assign its requirements to every step its arguments reference."""
    out: Dict[str, List[str]] = {}
    for step in steps:
        cfg = _get(step, "config") or {}
        req = cfg.get("code_requirement")
        if not isinstance(req, dict) or not req.get("checks"):
            continue
        reqs = []
        for check in req.get("checks") or []:
            text = check.get("requirement") if isinstance(check, dict) else (check if isinstance(check, str) else None)
            if text:
                reqs.append(str(text))
        if not reqs:
            continue
        args = cfg.get("arguments") or cfg.get("arguments_template") or {}
        targets = {sid for text in _strings(args) for sid in _ANY_STEP_REF.findall(text)}
        for sid in targets:
            bucket = out.setdefault(sid, [])
            for r in reqs:
                if r not in bucket:
                    bucket.append(r)
    return out


def attach_output_contracts(steps: List[Any]) -> List[Any]:
    fields = referenced_fields(steps)
    reqs = checked_requirements(steps)
    for step in steps:
        if _type(step) != "agent":
            continue
        sid = _get(step, "id")
        cfg = _config(step)
        if fields.get(sid):
            existing = list(cfg.get("output_fields") or [])
            cfg["output_fields"] = existing + [f for f in fields[sid] if f not in existing]
        if reqs.get(sid):
            existing = list(cfg.get("output_requirements") or [])
            cfg["output_requirements"] = existing + [r for r in reqs[sid] if r not in existing]
    return steps


def contract_instruction(fields: Iterable[str]) -> str:
    keys = ", ".join(f'"{f}"' for f in fields)
    return ("OUTPUT FORMAT (required): later steps read your result by field name. End your answer with one JSON "
            f"object in a ```json block whose top-level keys are exactly: {keys}. Put the complete value for each key "
            "directly under it (no wrapper object, no renamed keys).")


def requirements_instruction(reqs: Optional[Iterable[str]]) -> str:
    items = [r for r in (reqs or []) if r][:12]
    if not items:
        return ""
    return ("REQUIREMENTS (a later step checks your answer against these and rejects it otherwise):\n"
            + "\n".join(f"- {r}" for r in items))


def _objects(text: Any) -> List[Dict[str, Any]]:
    if not isinstance(text, str) or not text:
        return []
    found: List[Dict[str, Any]] = []
    for block in _FENCE.findall(text):
        try:
            value = json.loads(block.strip())
        except ValueError:
            continue
        if isinstance(value, dict):
            found.append(value)
    decoder = json.JSONDecoder()
    i = 0
    while True:
        i = text.find("{", i)
        if i < 0:
            break
        try:
            value, end = decoder.raw_decode(text, i)
        except ValueError:
            i += 1
            continue
        if isinstance(value, dict) and value not in found:
            found.append(value)
        i = end
    return found


def extract_json_object(text: Any, wanted: Optional[Iterable[str]] = None) -> Optional[Dict[str, Any]]:
    objs = _objects(text)
    if not objs:
        return None
    wanted_list = list(wanted or [])
    if wanted_list:
        def score(o: Dict[str, Any]):
            hits = sum(1 for w in wanted_list if find_field(o, w) is not MISSING)
            return (hits, len(json.dumps(o, default=str)))
        return max(objs, key=score)
    return max(objs, key=lambda o: len(json.dumps(o, default=str)))


def _norm(name: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def find_field(value: Any, field: str) -> Any:
    if not isinstance(value, dict):
        return MISSING
    if field in value:
        return value[field]
    target = _norm(field)
    matches = [k for k in value if _norm(k) == target]
    if len(matches) == 1:
        return value[matches[0]]
    nested: List[Any] = []

    def walk(node: Any, depth: int) -> None:
        if depth > 4 or len(nested) > 1:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                if k == field or _norm(k) == target:
                    nested.append(v)
                walk(v, depth + 1)
        elif isinstance(node, list):
            for item in node[:50]:
                walk(item, depth + 1)

    for v in value.values():
        walk(v, 1)
    if len(nested) == 1:
        return nested[0]
    return MISSING
