"""Reshape a tool step's arguments to the tool's input JSON schema, at every depth,
without inventing data.

Arguments usually come from model-written outputs, which get the content right and
the shape wrong in a few recurring ways; activities validate strictly, so each of
those failed the run with a 422. Every reshape is noted; when no safe reshape exists
the value is left for the tool to refuse. Records are never silently lost.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from app.services.workflow_engine.output_contracts import MISSING, find_field

_RANK_WORDS = {"critical", "urgent", "high", "medium", "moderate", "normal", "low", "minor", "major",
               "p0", "p1", "p2", "p3", "p4"}
_RANK_FIELDS = ("priority", "severity", "urgency", "importance", "level")
_GROUP_HINTS = ("owner", "assignee", "assigned_to", "person", "name", "member", "user", "student", "employee",
                "customer", "team", "department", "group", "category", "type", "kind", "section", "topic",
                "status", "level", "label", "key")
_TEXT_HINTS = ("description", "task", "text", "action", "item", "title", "name", "summary", "detail", "note",
               "content", "message", "value")
_CURRENCY = re.compile(r"^[\s$£€¥₹]+")
_TRUE = {"true", "yes", "y", "1", "on"}
_FALSE = {"false", "no", "n", "0", "off"}
_REJECT_STATUS = {"invalid", "rejected", "failed", "fail", "error", "declined"}


# --------------------------------------------------------------------------- schema helpers
def _types(schema: Dict[str, Any]) -> List[str]:
    t = schema.get("type")
    if isinstance(t, list):
        return [x for x in t if isinstance(x, str)]
    if isinstance(t, str):
        return [t]
    if "properties" in schema:
        return ["object"]
    if "items" in schema:
        return ["array"]
    return []


def _matches(value: Any, schema: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(schema, dict) or not schema:
        return True
    try:
        from jsonschema import Draft202012Validator

        return Draft202012Validator(schema).is_valid(value)
    except Exception:  # noqa: BLE001 - no validator or a bad schema: judge by type only
        return _type_ok(value, _types(schema))


def _type_ok(value: Any, types: List[str]) -> bool:
    if not types:
        return True
    checks = {
        "object": lambda v: isinstance(v, dict),
        "array": lambda v: isinstance(v, list),
        "string": lambda v: isinstance(v, str),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        "boolean": lambda v: isinstance(v, bool),
        "null": lambda v: v is None,
    }
    return any(checks.get(t, lambda v: True)(value) for t in types)


def _path(path: str, key: Any) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else str(key)


# --------------------------------------------------------------------------- public
def conform_arguments(arguments: Dict[str, Any], parameters: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[str]]:
    notes: List[str] = []
    if not isinstance(arguments, dict) or not isinstance(parameters, dict):
        return arguments, notes
    args = drop_optional_nulls(dict(arguments), parameters, notes, "")
    props = parameters.get("properties") or {}
    for key, schema in props.items():
        if key in args and isinstance(schema, dict):
            args[key] = conform(args[key], schema, notes, key)
    return args, notes


def drop_optional_nulls(value: Any, schema: Dict[str, Any], notes: List[str], path: str) -> Any:
    if not isinstance(value, dict) or not isinstance(schema, dict):
        return value
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    for key in list(value.keys()):
        if value[key] is not None or key in required:
            continue
        sub = props.get(key)
        if not isinstance(sub, dict) or "anyOf" in sub or "oneOf" in sub:
            continue
        types = _types(sub)
        if types and "null" not in types:
            del value[key]
            notes.append(f"{_path(path, key)}: null left out (the field is optional)")
    return value


def drop_optional_nulls_deep(value: Any, schema: Dict[str, Any], notes: List[str], path: str = "") -> Any:
    if isinstance(value, dict) and isinstance(schema, dict):
        value = drop_optional_nulls(value, schema, notes, path)
        for key, sub in (schema.get("properties") or {}).items():
            if key in value:
                value[key] = drop_optional_nulls_deep(value[key], sub, notes, _path(path, key))
    elif isinstance(value, list) and isinstance(schema, dict) and isinstance(schema.get("items"), dict):
        value = [drop_optional_nulls_deep(v, schema["items"], notes, _path(path, i)) for i, v in enumerate(value)]
    return value


def conform(value: Any, schema: Dict[str, Any], notes: List[str], path: str = "") -> Any:
    if not isinstance(schema, dict) or not schema:
        return value
    if _matches(value, schema):
        return _descend(value, schema, notes, path) if isinstance(value, (dict, list, str)) else value
    if "type" not in schema and (schema.get("anyOf") or schema.get("oneOf")):
        for branch in schema.get("anyOf") or schema.get("oneOf") or []:
            if isinstance(branch, dict) and _matches(value, branch):
                return value
        for branch in schema.get("anyOf") or schema.get("oneOf") or []:
            if not isinstance(branch, dict):
                continue
            trial_notes: List[str] = []
            out = conform(value, branch, trial_notes, path)
            if _matches(out, branch):
                notes.extend(trial_notes)
                return out
        return value
    targets = [t for t in _types(schema) if t != "null"]
    if not targets and not isinstance(schema.get("enum"), list):
        return value
    if not targets or _type_ok(value, targets):
        # the right type with a problem inside (enum spelling, nested shape): descend only;
        # every change _descend makes is a safe one, so partial fixes are kept
        return _descend(value, schema, notes, path)
    trial_notes: List[str] = []
    reshaped = _reshape(value, targets[0], schema, trial_notes, path)
    if reshaped is _NO:
        return value
    descended = _descend(reshaped, schema, trial_notes, path)
    if not _matches(descended, schema):
        if _type_ok(descended, targets) and not _type_ok(value, targets):
            notes.extend(trial_notes)
            return descended  # right shape now; the tool reports anything deeper
        return value
    notes.extend(trial_notes)
    return descended


_NO = object()


def _descend(value: Any, schema: Dict[str, Any], notes: List[str], path: str) -> Any:
    if isinstance(value, dict):
        value = _lift_required(dict(value), schema, notes, path)
        value = drop_optional_nulls(value, schema, notes, path)
        for key, sub in (schema.get("properties") or {}).items():
            if key in value and isinstance(sub, dict):
                value[key] = conform(value[key], sub, notes, _path(path, key))
        return value
    if isinstance(value, list):
        items = schema.get("items")
        if isinstance(items, dict):
            value = [conform(v, items, notes, _path(path, i)) for i, v in enumerate(value)]
            value = _drop_rejected(value, items, notes, path)
        return value
    if isinstance(value, str) and isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        for allowed in schema["enum"]:
            if isinstance(allowed, str) and allowed.lower() == value.strip().lower():
                notes.append(f"{path or 'value'}: '{value}' read as the allowed value '{allowed}'")
                return allowed
    return value


# --------------------------------------------------------------------------- reshape
def _parse_json(value: str) -> Any:
    text = value.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        return _NO


def _single(value: Any) -> Any:
    if isinstance(value, dict) and len(value) == 1:
        return next(iter(value.values()))
    return _NO


def _reshape(value: Any, target: str, schema: Dict[str, Any], notes: List[str], path: str) -> Any:
    where = path or "value"
    if isinstance(value, str) and target in ("object", "array"):
        parsed = _parse_json(value)
        if parsed is not _NO:
            notes.append(f"{where}: JSON text parsed")
            if target == "object" or isinstance(parsed, list):
                return parsed if _type_ok(parsed, [target]) else _reshape(parsed, target, schema, notes, path)
            value = parsed
    if target == "array":
        items = schema.get("items") if isinstance(schema.get("items"), dict) else {}
        if isinstance(value, dict):
            inner = _single(value)
            if isinstance(inner, list):
                notes.append(f"{where}: list taken out of its single-key wrapper")
                return inner
            if items and _types(items)[:1] == ["object"] and _matches(value, items):
                notes.append(f"{where}: one record wrapped in a list")
                return [value]
            if _is_group(value):
                return _to_array(value, items, notes, where)
            if items and _types(items)[:1] == ["object"]:
                notes.append(f"{where}: one record wrapped in a list")
                return [value]
            return _NO
        if value is not None and not isinstance(value, list) and (not items or _matches(value, items)):
            notes.append(f"{where}: single value wrapped in a list")
            return [value]
        return _NO
    if target == "object":
        if isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict):
            notes.append(f"{where}: record taken out of a one-item list")
            return value[0]
        return _NO
    if target == "string":
        inner = _single(value)
        if isinstance(inner, str):
            notes.append(f"{where}: text taken out of its single-key wrapper")
            return inner
        if isinstance(value, (dict, list, bool)):
            notes.append(f"{where}: sent as JSON text")
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, (int, float)):
            return str(value)
        return _NO
    if target in ("number", "integer"):
        inner = _single(value)
        if inner is not _NO:
            value = inner
        if isinstance(value, bool):
            return _NO
        if isinstance(value, str):
            text = _CURRENCY.sub("", value.replace(",", "")).strip()
            try:
                number = float(text)
            except ValueError:
                return _NO
            notes.append(f"{where}: '{value}' read as a number")
            value = number
        if isinstance(value, (int, float)):
            if target == "integer":
                if float(value).is_integer():
                    return int(value)
                return _NO
            return int(value) if isinstance(value, float) and value.is_integer() and isinstance(inner, int) else value
        return _NO
    if target == "boolean":
        inner = _single(value)
        if inner is not _NO:
            value = inner
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            low = value.strip().lower()
            if low in _TRUE:
                return True
            if low in _FALSE:
                return False
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        return _NO
    return _NO


# --------------------------------------------------------------------------- grouped objects
def _is_group(value: Any) -> bool:
    if not isinstance(value, dict) or not value:
        return False
    return all(isinstance(v, list) or _is_group(v) for v in value.values())


def _group_keys(value: Dict[str, Any]) -> List[List[str]]:
    levels: List[List[str]] = []

    def walk(node: Any, depth: int) -> None:
        if isinstance(node, dict) and _is_group(node):
            while len(levels) <= depth:
                levels.append([])
            for k, v in node.items():
                if k not in levels[depth]:
                    levels[depth].append(k)
                walk(v, depth + 1)

    walk(value, 0)
    return levels


def _pick_group_field(keys: List[str], props: Dict[str, Any], used: List[str]) -> Optional[str]:
    lower = {k.lower() for k in keys}
    for name, sub in props.items():
        if name in used or not isinstance(sub, dict):
            continue
        enum = sub.get("enum")
        if isinstance(enum, list) and lower <= {str(e).lower() for e in enum}:
            return name
    if lower <= _RANK_WORDS:
        for name in _RANK_FIELDS:
            if name in props and name not in used:
                return name
    for hint in _GROUP_HINTS:
        for name in props:
            if name not in used and (name.lower() == hint or hint in name.lower()):
                return name
    return None


def _canonical(value: str, sub: Any) -> str:
    if isinstance(sub, dict) and isinstance(sub.get("enum"), list):
        for e in sub["enum"]:
            if isinstance(e, str) and e.lower() == value.lower():
                return e
    return value


def _to_array(value: Dict[str, Any], items: Dict[str, Any], notes: List[str], where: str) -> Any:
    levels = _group_keys(value)
    props = items.get("properties") or {} if isinstance(items, dict) else {}
    required = list(items.get("required") or []) if isinstance(items, dict) else []
    fields: List[Optional[str]] = []
    for keys in levels:
        fields.append(_pick_group_field(keys, props, [f for f in fields if f]))
    text_field = None
    for hint in _TEXT_HINTS:
        candidates = [n for n in props if (n.lower() == hint or hint in n.lower()) and n not in fields]
        if candidates:
            text_field = next((c for c in candidates if c in required), candidates[0])
            break
    out: List[Any] = []

    def walk(node: Any, trail: List[str]) -> None:
        if isinstance(node, dict) and _is_group(node):
            for k, v in node.items():
                walk(v, trail + [k])
            return
        for leaf in node if isinstance(node, list) else [node]:
            if isinstance(leaf, dict):
                rec = dict(leaf)
            elif props and text_field:
                rec = {text_field: leaf}
            else:
                label = " / ".join(trail)
                out.append(f"[{label}] {leaf}" if label else leaf)
                continue
            for depth, key in enumerate(trail):
                f = fields[depth] if depth < len(fields) else None
                if f and f not in rec:
                    rec[f] = _canonical(key, props.get(f))
            out.append(rec)

    walk(value, [])
    kept = ", ".join(f for f in fields if f) or "as labels"
    notes.append(f"{where}: grouped object flattened into a list of {len(out)} (group keys kept as {kept})")
    return out


def _lift_required(value: Dict[str, Any], schema: Dict[str, Any], notes: List[str], path: str) -> Dict[str, Any]:
    props = schema.get("properties") or {}
    for req in schema.get("required") or []:
        if req in value:
            continue
        found = find_field(value, req)
        if found is MISSING:
            continue
        source = None
        norm = re.sub(r"[^a-z0-9]", "", req.lower())
        for k in list(value.keys()):
            if re.sub(r"[^a-z0-9]", "", str(k).lower()) == norm:
                source = k
                break
        value[req] = found
        if source is not None and source not in props:
            del value[source]
        notes.append(f"{_path(path, req)}: '{req}' taken from '{source or 'a nested field'}'")
    return value


def _rejected(rec: Any) -> bool:
    if not isinstance(rec, dict):
        return False
    for key in ("is_valid", "valid"):
        if rec.get(key) is False:
            return True
    status = rec.get("status")
    if isinstance(status, str) and status.strip().lower() in _REJECT_STATUS:
        return True
    for key in ("errors", "issues"):
        if isinstance(rec.get(key), list) and rec[key]:
            return True
    return False


def _drop_rejected(items: List[Any], schema: Dict[str, Any], notes: List[str], path: str) -> List[Any]:
    required = schema.get("required") or []
    if not required:
        return items
    drop = [i for i, rec in enumerate(items)
            if isinstance(rec, dict) and any(r not in rec for r in required) and _rejected(rec)]
    if not drop or len(drop) == len(items):
        return items
    notes.append(f"{path or 'value'}: {len(drop)} record(s) marked rejected and missing required fields left out")
    return [rec for i, rec in enumerate(items) if i not in drop]


# --------------------------------------------------------------------------- problems
def _errors(args: Any, params: Optional[Dict[str, Any]]):
    if not isinstance(params, dict) or not params:
        return []
    try:
        from jsonschema import Draft202012Validator

        return sorted(Draft202012Validator(params).iter_errors(args), key=lambda e: (len(list(e.path)), str(e.message)))
    except Exception:  # noqa: BLE001
        return []


def _short(value: Any, n: int) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return text if len(text) <= n else text[:n] + "…"


def argument_problem(args: Any, params: Optional[Dict[str, Any]]) -> str:
    errors = _errors(args, params)
    if not errors:
        return ""
    try:
        from jsonschema.exceptions import best_match

        err = best_match(errors) or errors[0]
    except Exception:  # noqa: BLE001
        err = errors[0]
    where = ".".join(str(p) for p in err.path) or "arguments"
    return f"{where}: {err.message} (got {_short(err.instance, 400)})"


def argument_problems(args: Any, params: Optional[Dict[str, Any]], limit: int = 8) -> List[str]:
    errors = _errors(args, params)
    out = []
    for err in errors[:limit]:
        where = ".".join(str(p) for p in err.path) or "arguments"
        out.append(f"{where}: {err.message} (got {_short(err.instance, 160)})")
    if len(errors) > limit:
        out.append(f"…and {len(errors) - limit} more")
    return out
