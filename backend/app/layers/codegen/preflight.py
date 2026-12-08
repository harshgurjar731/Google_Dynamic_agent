"""R6 pre-flight: deterministic repairs and checks on an authored ``CodeRequirement``
before a synthesis job is queued.

A new build must never take an existing name: it would silently become the next version
of an unrelated tool. Example outputs are validated without ``required``, because an
example may leave out fields it cannot predict.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, Iterable, List, Optional

PURE = "No external API. This is a pure computation using the standard library."
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
_TYPE_MAP = {"float": "number", "double": "number", "decimal": "number", "int": "integer", "str": "string",
             "text": "string", "bool": "boolean", "dict": "object", "map": "object", "list": "array",
             "tuple": "array"}
_SIDE_EFFECTS = ("none", "read-only", "write", "delete")


def fix_types(schema: Any) -> Any:
    if isinstance(schema, list):
        return [fix_types(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for k, v in schema.items():
        if k == "type":
            if isinstance(v, list):
                out[k] = [_TYPE_MAP.get(str(t).lower(), t) for t in v]
            elif isinstance(v, str):
                out[k] = _TYPE_MAP.get(v.lower(), v)
            else:
                out[k] = v
        elif isinstance(v, (dict, list)):
            out[k] = fix_types(v)
        else:
            out[k] = v
    return out


def _without_required(schema: Any) -> Any:
    if isinstance(schema, list):
        return [_without_required(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    return {k: _without_required(v) for k, v in schema.items() if k != "required"}


def _validate(instance: Any, schema: Dict[str, Any]) -> List[str]:
    try:
        from jsonschema import Draft202012Validator
    except ImportError:  # pragma: no cover
        return []
    try:
        validator = Draft202012Validator(schema)
        return [f"{'/'.join(str(p) for p in e.absolute_path) or '(root)'}: {e.message}"
                for e in validator.iter_errors(instance)][:5]
    except Exception as exc:  # noqa: BLE001
        return [str(exc)[:200]]


def _schema_problem(schema: Any) -> Optional[str]:
    try:
        from jsonschema import Draft202012Validator
    except ImportError:  # pragma: no cover
        return None
    try:
        Draft202012Validator.check_schema(schema)
        return None
    except Exception as exc:  # noqa: BLE001
        return str(getattr(exc, "message", exc))[:300]


def _snake(text: Any) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", str(text or "").lower())).strip("_")


def normalise(req: Any, taken_names: Iterable[str] = (), keep_name: bool = False) -> Any:
    ins = fix_types(copy.deepcopy(req.input_schema or {}))
    if not isinstance(ins, dict):
        ins = {}
    ins["type"] = "object"
    if not isinstance(ins.get("properties"), dict):
        ins["properties"] = {}
    ins["required"] = [r for r in ins.get("required") or [] if r in ins["properties"]]
    req.input_schema = ins
    outs = fix_types(copy.deepcopy(req.output_schema)) if req.output_schema else None
    if isinstance(outs, dict) and outs:
        outs["type"] = "object"
        req.output_schema = outs
    else:
        req.output_schema = None
    req.examples = [e for e in req.examples or [] if isinstance(e, dict) and isinstance(e.get("input"), dict)]
    req.kind = req.kind if req.kind in ("pure", "http") else "pure"
    req.api_details = str(req.api_details or "").strip() or PURE
    req.side_effects = req.side_effects if req.side_effects in _SIDE_EFFECTS else "none"
    req.http_fixtures = [f for f in req.http_fixtures or [] if isinstance(f, dict)]
    req.secrets = [s for s in dict.fromkeys(str(s).strip().upper() for s in req.secrets or []) if s]
    if not keep_name:
        base = _snake(req.name) or "generated_function"
        if len(base) < 3:
            base = f"{base}_fn"
        if not base[0].isalpha():
            base = f"f_{base}"
        taken = set(taken_names or [])
        name, n = base, 2
        while name in taken:
            name = f"{base[:60]}_{n}"
            n += 1
        req.name = name
    return req


def check(req: Any) -> List[str]:
    issues: List[str] = []
    if not NAME_RE.match(req.name or ""):
        issues.append(f"name '{req.name}' is not snake_case")
    if len(str(req.description or "").strip()) < 10:
        issues.append("description is missing or too short to implement from")
    problem = _schema_problem(req.input_schema)
    if problem:
        issues.append(f"input_schema is not a valid JSON Schema: {problem}")
    if req.output_schema:
        problem = _schema_problem(req.output_schema)
        if problem:
            issues.append(f"output_schema is not a valid JSON Schema: {problem}")
    for i, ex in enumerate(req.examples or [], 1):
        errs = _validate(ex.get("input"), req.input_schema or {})
        if errs:
            issues.append(f"example {i} input breaks input_schema — {'; '.join(errs)}")
        if req.output_schema and ex.get("output") is not None:
            errs = _validate(ex.get("output"), _without_required(req.output_schema))
            if errs:
                issues.append(f"example {i} output breaks output_schema — {'; '.join(errs)}")
    if req.kind == "http" and (not req.api_details or req.api_details.strip() == PURE):
        issues.append("kind is 'http' but api_details does not name the API")
    return issues
