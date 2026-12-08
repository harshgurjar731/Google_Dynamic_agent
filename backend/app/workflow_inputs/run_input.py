"""The check a workflow run's input payload must pass before the run starts.

Returns a list of human-readable problems (empty when the input is fine). The messages
are shown to users, so keep their wording.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Dict, List

from app.workflow_inputs import schema

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_NUMERIC_FORMATS = {"integer", "currency", "money", "percent", "percentage"}


def _empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict)):
        return not value
    return False


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _bound(field: Dict[str, Any], *keys: str) -> Any:
    for k in keys:
        v = field.get(k)
        if _is_number(v):
            return v
    return None


def _check_format(label: str, fmt: Any, value: str) -> List[str]:
    fmt = str(fmt or "").lower()
    if fmt == "email" and not _EMAIL.match(value.strip()):
        return [f"{label} must be an email address"]
    if fmt == "url" and not re.match(r"^https?://\S+\.\S+", value.strip()):
        return [f"{label} must be a full http(s) URL"]
    if fmt == "date":
        try:
            date.fromisoformat(value.strip())
        except ValueError:
            return [f"{label} must be a date (YYYY-MM-DD)"]
    if fmt == "datetime":
        try:
            datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return [f"{label} must be a date and time (ISO 8601)"]
    return []


def _nested_problems(label: str, nested: Any, value: Any) -> List[str]:
    if not isinstance(nested, dict) or not nested:
        return []
    try:
        import jsonschema
    except ImportError:
        return []
    import copy

    from app.services.workflow_engine.conform import drop_optional_nulls_deep

    value = drop_optional_nulls_deep(copy.deepcopy(value), nested, [])
    try:
        validator = jsonschema.Draft202012Validator(nested)
        errors = sorted(validator.iter_errors(value), key=lambda e: list(e.absolute_path))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for err in errors[:3]:
        path = ".".join(str(p) for p in err.absolute_path)
        out.append(f"{label}.{path}: {err.message}" if path else f"{label}: {err.message}")
    return out


def _check_field(definition: Any, field: Dict[str, Any], value: Any) -> List[str]:
    name = field.get("name")
    label = f"'{name}'"
    ftype = schema.normalise_type(field.get("type"))

    if ftype == "file":
        if isinstance(value, str):
            return []
        refs = schema.document_refs(value)
        items = value if isinstance(value, list) else [value]
        if not refs or len(refs) != len(items):
            return [f"{label} must be an uploaded document (or its text pasted in)"]
        limit = schema.max_files(field)
        if len(refs) > limit:
            return [f"{label} accepts at most {limit} document(s)"]
        if definition is None:
            return []
        from app.workflow_inputs import documents

        workflow = schema._def_get(definition, "name") or ""
        return [f"{label}: {p}" for p in documents.check_refs(workflow, name, refs)]

    enum = field.get("enum")
    if isinstance(enum, list) and enum:
        if value not in enum:
            return [f"{label} must be one of: {', '.join(str(e) for e in enum)}"]
        return []

    fmt = str(field.get("format") or "").lower()
    if ftype == "string":
        if _is_number(value) and fmt in _NUMERIC_FORMATS:
            return []
        if not isinstance(value, str):
            return [f"{label} must be text"]
        return _check_format(label, fmt, value)

    if ftype in ("number", "integer"):
        if not _is_number(value):
            return [f"{label} must be a number"]
        problems = []
        if ftype == "integer" and float(value) != int(value):
            problems.append(f"{label} must be a whole number")
        lo = _bound(field, "min", "minimum")
        hi = _bound(field, "max", "maximum")
        if lo is not None and value < lo:
            problems.append(f"{label} must be at least {lo}")
        if hi is not None and value > hi:
            problems.append(f"{label} must be at most {hi}")
        return problems

    if ftype == "boolean":
        return [] if isinstance(value, bool) else [f"{label} must be true or false"]

    if ftype == "object":
        if not isinstance(value, dict):
            return [f"{label} must be a JSON object"]
        return _nested_problems(label, field.get("schema"), value)

    if ftype == "array":
        if not isinstance(value, list):
            return [f"{label} must be a list"]
        items = field.get("items")
        item_type = items.get("type") if isinstance(items, dict) else items
        item_type = schema.normalise_type(item_type) if item_type else None
        if item_type in ("number", "integer") and not all(_is_number(v) for v in value):
            return [f"every entry of {label} must be a number"]
        if item_type == "string" and not all(isinstance(v, str) for v in value):
            return [f"every entry of {label} must be text"]
        return _nested_problems(label, field.get("schema"), value)
    return []


def check_value(field: Dict[str, Any], value: Any) -> List[str]:
    """The same check for one non-document field, without a workflow."""
    if schema.is_file_field(field):
        return []
    return _check_field(None, field, value)


def check(definition: Any, payload: Any) -> List[str]:
    if not isinstance(payload, dict):
        return ["The run input must be a JSON object"]
    fields = schema.declared_fields(definition)
    implicit = schema.implicit_inputs(definition)
    if not fields and not implicit:
        return []
    known = [f["name"] for f in fields] + [n for n in implicit if n not in {f["name"] for f in fields}]
    problems: List[str] = []
    unknown = [k for k in payload if k not in known]
    if unknown:
        problems.append(f"Not inputs of this workflow: {', '.join(unknown)}. It accepts: {', '.join(known)}")
    missing: List[str] = []
    for field in fields:
        value = payload.get(field["name"])
        if _empty(value):
            if field.get("required") is not False:
                missing.append(field["name"])
            continue
        problems.extend(_check_field(definition, field, value))
    for name in implicit:
        if _empty(payload.get(name)) and name not in missing:
            missing.append(name)
    if missing:
        problems.insert(0, f"Missing required input(s): {', '.join(missing)}")
    return problems
