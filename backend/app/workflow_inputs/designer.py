"""The deterministic, model-free authority on a workflow's input schema.

Five concerns:
- usage: which steps read each input, and where;
- binding: the activity parameter schema each whole-value reference must satisfy;
- discovery: inputs the steps read that nobody declared (conservatively);
- cleanup: types, formats, enums, bounds and a nested schema for structured values;
- examples: one realistic example per field that passes the run check exactly.

``finalise_input_schema`` is pure and idempotent: running it on its own output changes
nothing, so it is safe on every save, after a revision and after the model's design.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from app.workflow_inputs import schema as base

_WHOLE_REF = re.compile(r"^\s*\{{2,}\s*([A-Za-z_][\w.]*)\s*\}{2,}\s*$")
_ANY_REF = re.compile(r"\{{2,}\s*([^{}\s]+?)\s*\}{2,}")
_STEP_OUTPUT = re.compile(r"^step_.+_output$")

FORMATS_BY_TYPE: Dict[str, Tuple[str, ...]] = {
    "string": ("text", "long_text", "email", "url", "date", "datetime", "currency", "percent", "integer"),
    "number": ("currency", "percent"),
    "integer": ("integer",),
}
_FORMAT_ALIASES = {
    "textarea": "long_text", "multiline": "long_text", "paragraph": "long_text",
    "date-time": "datetime", "timestamp": "datetime",
    "uri": "url", "link": "url",
    "money": "currency", "amount": "currency",
    "percentage": "percent",
    "int": "integer", "whole": "integer",
    "e-mail": "email",
}
_JSON_FORMATS = {"date": "date", "date-time": "datetime", "email": "email", "uri": "url", "url": "url"}
_ITEM_TYPES = ("string", "number", "integer", "boolean", "object")
_NUMERIC_STRING_FORMATS = ("currency", "percent", "integer")

# Example values by name substring, most specific first. None means "free text":
# the example is written long-text style from the field's description.
_HINTS: List[Tuple[str, Optional[str]]] = [
    ("email", "jane.doe@example.com"),
    ("website", "https://www.example.com"),
    ("url", "https://www.example.com"),
    ("link", "https://www.example.com"),
    ("phone", "+44 20 7946 0958"),
    ("mobile", "+44 20 7946 0958"),
    ("postcode", "SW1A 1AA"),
    ("post_code", "SW1A 1AA"),
    ("zip", "SW1A 1AA"),
    ("country", "United Kingdom"),
    ("currency", "GBP"),
    ("city", "London"),
    ("address", "10 Downing Street, London SW1A 2AA"),
    ("first_name", "Jane"),
    ("firstname", "Jane"),
    ("given_name", "Jane"),
    ("last_name", "Doe"),
    ("lastname", "Doe"),
    ("surname", "Doe"),
    ("family_name", "Doe"),
    ("company", "Acme Industries Ltd"),
    ("organisation", "Acme Industries Ltd"),
    ("organization", "Acme Industries Ltd"),
    ("employer", "Acme Industries Ltd"),
    ("vendor", "Acme Industries Ltd"),
    ("supplier", "Acme Industries Ltd"),
    ("customer_name", "Jane Doe"),
    ("full_name", "Jane Doe"),
    ("applicant", "Jane Doe"),
    ("name", "Jane Doe"),
    ("invoice", "INV-2026-0042"),
    ("policy", "POL-778812"),
    ("claim", "CLM-104233"),
    ("order", "PO-58231"),
    ("purchase", "PO-58231"),
    ("account", "ACC-0098812"),
    ("reference", "REF-00123"),
    ("ref", "REF-00123"),
    ("id", "REF-00123"),
    ("description", None),
    ("summary", None),
    ("notes", None),
    ("note", None),
    ("comment", None),
    ("message", None),
    ("text", None),
    ("content", None),
    ("body", None),
    ("details", None),
    ("reason", None),
    ("request", None),
    ("query", None),
    ("question", None),
]


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _stype(step: Any) -> str:
    t = _get(step, "type")
    return str(getattr(t, "value", t) or "")


def _config(step: Any) -> Dict[str, Any]:
    return _get(step, "config") or {}


# --------------------------------------------------------------------------- usage
def _walk(value: Any, path: str = "") -> Iterable[Tuple[str, str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _walk(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            yield from _walk(v, f"{path}.{i}" if path else str(i))


def _snippet(text: str, start: int, end: int, width: int) -> str:
    a = max(0, start - width)
    b = min(len(text), end + width)
    return ("…" if a else "") + text[a:b] + ("…" if b < len(text) else "")


def usages(steps: List[Any]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for step in steps or []:
        cfg = _config(step)
        for key, value in cfg.items():
            is_args = key in ("arguments", "arguments_template")
            for sub, text in _walk(value):
                for m in _ANY_REF.finditer(text):
                    ref = m.group(1)
                    root = ref.split(".", 1)[0].split("[", 1)[0]
                    if not root or _STEP_OUTPUT.match(root) or not base.valid_name(root):
                        continue
                    where = f"argument:{sub.split('.', 1)[0]}" if is_args and sub else key
                    out.setdefault(root, []).append({
                        "step_id": _get(step, "id"), "step_type": _stype(step), "where": where,
                        "path": ref[len(root) + 1:] if ref.startswith(root + ".") else "",
                        "snippet": _snippet(text, m.start(), m.end(), 200 if is_args else 160),
                        "whole": bool(_WHOLE_REF.match(text)),
                    })
    return out


# --------------------------------------------------------------------------- discovery
def _targets(step: Any) -> List[str]:
    cfg = _config(step)
    out = list(_get(step, "next_steps") or [])
    for k in ("true_step", "false_step"):
        if cfg.get(k):
            out.append(cfg[k])
    return [t for t in out if t]


def _upstream(steps: List[Any]) -> Dict[str, Set[str]]:
    parents: Dict[str, Set[str]] = {_get(s, "id"): set() for s in steps or []}
    for s in steps or []:
        for t in _targets(s):
            parents.setdefault(t, set()).add(_get(s, "id"))
    result: Dict[str, Set[str]] = {}
    for sid in parents:
        seen: Set[str] = set()
        stack = list(parents.get(sid, ()))
        while stack:
            p = stack.pop()
            if p in seen or p == sid:
                continue
            seen.add(p)
            stack.extend(parents.get(p, ()))
        result[sid] = seen
    return result


def _schema_props(sch: Any) -> Optional[Set[str]]:
    if isinstance(sch, dict) and isinstance(sch.get("properties"), dict):
        return set(sch["properties"].keys())
    return None


def _known_outputs(step: Any, lookup: "ParamLookup", step_outputs: Optional[Dict[str, Any]]) -> Optional[Set[str]]:
    sid = _get(step, "id")
    if step_outputs and sid in step_outputs and step_outputs[sid] is not None:
        return set(step_outputs[sid])
    stype = _stype(step)
    if stype in ("condition", "human_review"):
        return set()
    if stype == "tool":
        props = _schema_props(lookup.output_schema(step))
        return props
    if stype == "agent":
        cfg = _config(step)
        keys = cfg.get("output_fields") or cfg.get("output_keys")
        if isinstance(keys, list):
            return {str(k.get("name") if isinstance(k, dict) else k) for k in keys}
        props = _schema_props(cfg.get("output_schema"))
        return props
    return None


def undeclared_inputs(steps: List[Any], entry_step: Optional[str], declared: Iterable[str],
                      variables: Optional[Dict[str, Any]] = None, lookup: Optional["ParamLookup"] = None,
                      step_outputs: Optional[Dict[str, Any]] = None) -> List[str]:
    lookup = lookup or ParamLookup([])
    declared_set = set(declared) | set((variables or {}).keys())
    steps = list(steps or [])
    if not steps:
        return []
    entry = entry_step or _get(steps[0], "id")
    by_id = {_get(s, "id"): s for s in steps}
    ups = _upstream(steps)
    uses = usages(steps)
    out: List[str] = []
    for root, items in uses.items():
        if root in declared_set or root in out:
            continue
        for use in items:
            sid = use["step_id"]
            if sid == entry:
                out.append(root)
                break
            outputs = [_known_outputs(by_id[p], lookup, step_outputs) for p in ups.get(sid, ()) if p in by_id]
            if any(o is None for o in outputs):
                continue
            if not any(root in o for o in outputs):
                out.append(root)
                break
    return out


# --------------------------------------------------------------------------- binding
def _as_object_schema(params: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(params, dict) or not params:
        return None
    if params.get("type") == "object" or "properties" in params:
        return params
    # A flat {param: schema} dict.
    if all(isinstance(v, dict) for v in params.values()):
        return {"type": "object", "properties": params}
    return None


class ParamLookup:
    """Parameter/output schemas of a step's activity: its code requirement first, then the catalogue."""

    def __init__(self, catalogue: Optional[List[Dict[str, Any]]] = None) -> None:
        self._by_name: Dict[str, Dict[str, Any]] = {}
        for entry in catalogue or []:
            if not isinstance(entry, dict):
                continue
            fn = entry.get("function") if isinstance(entry.get("function"), dict) else None
            name = (fn or entry).get("name")
            if not name:
                continue
            self._by_name[name] = {
                "input_schema": (fn or {}).get("parameters") or entry.get("input_schema") or entry.get("parameters")
                or (entry.get("schema") or {}).get("input_schema"),
                "output_schema": entry.get("output_schema") or (entry.get("schema") or {}).get("output_schema"),
            }

    def _entry(self, step: Any) -> Dict[str, Any]:
        cfg = _config(step)
        name = cfg.get("tool_name") or ""
        return self._by_name.get(name) or self._by_name.get(name.split("@", 1)[0]) or {}

    def input_schema(self, step: Any) -> Optional[Dict[str, Any]]:
        req = _config(step).get("code_requirement") or {}
        return _as_object_schema(req.get("input_schema")) or _as_object_schema(self._entry(step).get("input_schema"))

    def output_schema(self, step: Any) -> Optional[Dict[str, Any]]:
        req = _config(step).get("code_requirement") or {}
        return _as_object_schema(req.get("output_schema")) or _as_object_schema(self._entry(step).get("output_schema"))


def _primary_type(sch: Any) -> Optional[str]:
    if not isinstance(sch, dict):
        return None
    t = sch.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), None)
    if t is None and isinstance(sch.get("properties"), dict):
        return "object"
    return t if isinstance(t, str) else None


def _nest(path: List[str], leaf: Dict[str, Any], required: bool = True) -> Dict[str, Any]:
    out = leaf
    for part in reversed(path):
        out = {"type": "object", "properties": {part: out}}
        if required:
            out["required"] = [part]
    return out


def _nest_optional(path: List[str], leaf: Dict[str, Any]) -> Dict[str, Any]:
    return _nest(path, leaf, required=False)


def _merge(a: Optional[Dict[str, Any]], b: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not a:
        return copy.deepcopy(b) if b else a
    if not b:
        return a
    out = copy.deepcopy(a)
    if _primary_type(out) == "object" and _primary_type(b) == "object":
        props = out.setdefault("properties", {})
        for k, v in (b.get("properties") or {}).items():
            props[k] = _merge(props.get(k), v) if k in props else copy.deepcopy(v)
        req = list(out.get("required") or [])
        for r in b.get("required") or []:
            if r not in req:
                req.append(r)
        if req:
            out["required"] = req
        return out
    for k, v in b.items():
        out.setdefault(k, copy.deepcopy(v))
    return out


def _sub_schema(sch: Optional[Dict[str, Any]], path: List[str]) -> Optional[Dict[str, Any]]:
    cur = sch
    for part in path:
        if not isinstance(cur, dict):
            return None
        if _primary_type(cur) == "array":
            cur = cur.get("items")
            if part.isdigit():
                continue
        props = (cur or {}).get("properties") if isinstance(cur, dict) else None
        if not isinstance(props, dict) or part not in props:
            return None
        cur = props[part]
    return cur if isinstance(cur, dict) else None


def _whole_refs(value: Any, sch: Optional[Dict[str, Any]], path: List[str]) -> Iterable[Tuple[str, Dict[str, Any]]]:
    if isinstance(value, str):
        m = _WHOLE_REF.match(value)
        sub = _sub_schema(sch, path) if path else None
        if m and sub:
            yield m.group(1), sub
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _whole_refs(v, sch, path + [str(k)])
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _whole_refs(v, sch, path + [str(i)])


def bindings(steps: List[Any], lookup: "ParamLookup") -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for step in steps or []:
        if _stype(step) != "tool":
            continue
        sch = lookup.input_schema(step)
        if not sch:
            continue
        cfg = _config(step)
        args = cfg.get("arguments") if cfg.get("arguments") is not None else cfg.get("arguments_template")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = None
        if not isinstance(args, dict):
            continue
        for ref, sub in _whole_refs(args, sch, []):
            parts = ref.split(".")
            root, rest = parts[0], [p for p in parts[1:] if not p.isdigit()]
            if _STEP_OUTPUT.match(root) or not base.valid_name(root):
                continue
            nested = _nest(rest, copy.deepcopy(sub)) if rest else copy.deepcopy(sub)
            out[root] = _merge(out.get(root), nested) if root in out else nested
    return out


def read_paths(steps: List[Any]) -> Dict[str, Dict[str, Any]]:
    """Every dotted path read from an input, as optional untyped properties."""
    out: Dict[str, Dict[str, Any]] = {}
    for root, uses in usages(steps).items():
        for use in uses:
            path = [p for p in (use["path"] or "").split(".") if p]
            path = [p.split("|", 1)[0].strip() for p in path]
            if not path or any(p.isdigit() or not p for p in path):
                continue
            leaf = {"description": f"Read by step '{use['step_id']}'."}
            out[root] = _merge(out.get(root), _nest_optional(path, leaf)) if root in out \
                else _nest_optional(path, leaf)
    return out


# --------------------------------------------------------------------------- examples
def _words(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name or "").lower()


def _hint(name: str) -> Tuple[bool, Optional[str]]:
    key = _words(name)
    for sub, value in _HINTS:
        if sub in key:
            return True, value
    return False, None


def _subject(name: str) -> str:
    return (base_label(name) or "value").lower()


def _number_for(name: str, sch: Optional[Dict[str, Any]], integer: bool) -> Any:
    key = _words(name)
    if any(w in key for w in ("percent", "pct", "rate", "ratio")):
        v: float = 7.5
    elif "age" in key.split("_"):
        v = 42
    elif key.endswith("year") or key == "year":
        v = date.today().year
    elif any(w in key for w in ("years", "term", "tenure")):
        v = 5
    elif "month" in key:
        v = 12
    elif "day" in key:
        v = 30
    elif any(w in key for w in ("count", "qty", "quantity", "number_of", "num_", "items", "units")):
        v = 3
    elif "score" in key:
        v = 720
    elif any(w in key for w in ("amount", "price", "cost", "total", "balance", "income", "salary", "limit", "fee",
                                "premium", "value")):
        v = 25000
    else:
        v = 10
    sch = sch or {}
    lo = _num(sch.get("minimum", sch.get("min")))
    hi = _num(sch.get("maximum", sch.get("max")))
    if lo is not None and hi is not None:
        if not (lo <= v <= hi):
            v = (lo + hi) / 2
    elif lo is not None and v < lo:
        v = lo
    elif hi is not None and v > hi:
        v = hi
    if integer:
        return int(v)
    return v


def _string_for(name: str, fmt: Optional[str], description: str = "") -> str:
    key = _words(name)
    today = date.today()
    if fmt == "email":
        return "jane.doe@example.com"
    if fmt == "url":
        return "https://www.example.com"
    if fmt == "date":
        if "birth" in key or "dob" in key:
            return "1985-06-14"
        if any(w in key for w in ("due", "deadline", "end", "expiry", "until")):
            return (today + timedelta(days=30)).isoformat()
        return (today - timedelta(days=7)).isoformat()
    if fmt == "datetime":
        return (today - timedelta(days=1)).isoformat() + "T09:30:00Z"
    if fmt == "currency":
        return "25000"
    if fmt == "percent":
        return "7.5"
    if fmt == "integer":
        return "3"
    found, value = _hint(name)
    subject = _subject(name)
    if fmt == "long_text" or (found and value is None):
        lead = (description or base_label(name)).rstrip(". ")
        return f"{lead}: Sample {subject} for a test run — replace it with the real {subject}."
    if found and value:
        return value
    return f"Sample {subject}"


def _vary(value: Any, i: int) -> Any:
    if i == 0:
        return value
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value + i
    if isinstance(value, str):
        if re.match(r"^\d{4}-\d{2}-\d{2}", value):
            return value
        return f"{value} ({i + 1})"
    if isinstance(value, dict):
        return {k: _vary(v, i) for k, v in value.items()}
    return value


def _singular(name: str) -> str:
    if name.endswith("ies"):
        return name[:-3] + "y"
    if name.endswith("s") and not name.endswith("ss"):
        return name[:-1]
    return name


def sample_from_schema(sch: Any, name: str = "", depth: int = 0) -> Any:
    if not isinstance(sch, dict):
        return _string_for(name, None)
    if "default" in sch:
        return sch["default"]
    if "example" in sch:
        return sch["example"]
    if isinstance(sch.get("examples"), list) and sch["examples"]:
        return sch["examples"][0]
    if isinstance(sch.get("enum"), list) and sch["enum"]:
        return sch["enum"][0]
    t = _primary_type(sch)
    if t == "object":
        if depth >= 4:
            return {}
        return {k: sample_from_schema(v, k, depth + 1) for k, v in (sch.get("properties") or {}).items()}
    if t == "array":
        n = max(1, min(int(sch.get("minItems") or 2), 3))
        item = sample_from_schema(sch.get("items") or {}, _singular(name), depth + 1) if depth < 4 else None
        return [_vary(item, i) for i in range(n)]
    if t == "integer":
        return _number_for(name, sch, True)
    if t == "number":
        return _number_for(name, sch, False)
    if t == "boolean":
        return True
    fmt = _JSON_FORMATS.get(str(sch.get("format") or ""), None) or _format_alias(sch.get("format"))
    return _string_for(name, fmt, sch.get("description") or "")


# --------------------------------------------------------------------------- coercion
def _to_number(value: str) -> Optional[float]:
    text = value.strip().replace(",", "")
    for sym in "£$€":
        text = text.replace(sym, "")
    text = text.strip()
    if text.endswith("%"):
        text = text[:-1].strip()
    try:
        return float(text)
    except ValueError:
        return None


def coerce_to_schema(value: Any, sch: Any) -> Any:
    if not isinstance(sch, dict):
        return value
    t = _primary_type(sch)
    if t in ("object", "array") and isinstance(value, str):
        try:
            parsed = json.loads(value)
            value = parsed
        except ValueError:
            return value
    if t == "object" and isinstance(value, dict):
        props = sch.get("properties") or {}
        return {k: coerce_to_schema(v, props.get(k)) for k, v in value.items()}
    if t == "array" and isinstance(value, list):
        return [coerce_to_schema(v, sch.get("items")) for v in value]
    if t in ("number", "integer") and isinstance(value, str):
        n = _to_number(value)
        if n is None:
            return value
        return int(n) if t == "integer" else (int(n) if n.is_integer() and "." not in value else n)
    if t == "boolean" and isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "false"):
            return low == "true"
    if t == "string" and isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return value


def coerce_example(field: Dict[str, Any], value: Any) -> Any:
    ftype = base.normalise_type(field.get("type"))
    enum = field.get("enum")
    if isinstance(enum, list) and enum and isinstance(value, str):
        for e in enum:
            if isinstance(e, str) and e.lower() == value.strip().lower():
                return e
    if ftype == "string":
        fmt = field.get("format")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value if fmt in _NUMERIC_STRING_FORMATS else str(value)
        return value
    if ftype in ("number", "integer"):
        sch: Dict[str, Any] = {"type": ftype}
    elif ftype == "boolean":
        sch = {"type": "boolean"}
    elif ftype in ("object", "array"):
        sch = dict(field.get("schema") or {"type": ftype})
        sch.setdefault("type", ftype)
    else:
        return value
    out = coerce_to_schema(value, sch)
    if isinstance(enum, list) and enum and not isinstance(out, str):
        for e in enum:
            if e == out:
                return e
    return out


# --------------------------------------------------------------------------- checking examples
def example_problem(field: Dict[str, Any], value: Any) -> Optional[str]:
    from app.workflow_inputs.run_input import check_value

    if value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, (list, dict))
                                                                           and not value):
        return "empty"
    problems = check_value(field, value)
    if problems:
        return problems[0]
    nested = field.get("schema")
    if isinstance(nested, dict) and nested:
        try:
            import jsonschema

            jsonschema.validate(value, nested)
        except ImportError:
            return None
        except Exception as exc:  # noqa: BLE001
            return getattr(exc, "message", str(exc))
    return None


def synthesise_example(field: Dict[str, Any]) -> Any:
    name = field.get("name") or ""
    ftype = base.normalise_type(field.get("type"))
    enum = field.get("enum")
    if isinstance(enum, list) and enum:
        return enum[0]
    nested = field.get("schema")
    if ftype in ("object", "array") and isinstance(nested, dict) and nested:
        return sample_from_schema(nested, name)
    if ftype == "object":
        return {}
    if ftype == "array":
        items = field.get("items")
        it = base.normalise_type(items.get("type") if isinstance(items, dict) else items or "string")
        if it in ("number", "integer"):
            return [_number_for(_singular(name), None, it == "integer") + i for i in range(2)]
        if it == "boolean":
            return [True, False]
        if it == "object":
            return [{}]
        one = _string_for(_singular(name), None)
        return [one, _vary(one, 1)]
    if ftype == "boolean":
        return True
    if ftype in ("number", "integer"):
        return _number_for(name, field, ftype == "integer")
    fmt = field.get("format")
    if fmt in _NUMERIC_STRING_FORMATS:
        return _number_for(name, field, fmt == "integer")
    return _string_for(name, fmt, field.get("description") or "")


def best_example(field: Dict[str, Any], *candidates: Any) -> Any:
    for cand in list(candidates) + [synthesise_example(field)]:
        if cand is None:
            continue
        value = coerce_example(field, cand)
        if example_problem(field, value) is None:
            return value
    return None


# --------------------------------------------------------------------------- cleanup
def base_label(name: str) -> str:
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name or "")
    text = re.sub(r"[_\-\s]+", " ", text).strip().lower()
    return text[:1].upper() + text[1:] if text else ""


def _bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "no", "0", "optional", "")
    return bool(value)


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        return _to_number(value)
    return None


def _format_alias(fmt: Any) -> Optional[str]:
    if not isinstance(fmt, str) or not fmt.strip():
        return None
    f = fmt.strip().lower()
    return _FORMAT_ALIASES.get(f, f)


def _format_for(fmt: Any, ftype: str) -> Optional[str]:
    f = _format_alias(fmt)
    if f is None:
        return None
    return f if f in FORMATS_BY_TYPE.get(ftype, ()) else None


_SCHEMA_KEYS = ("type", "description", "enum", "minimum", "maximum", "minItems", "maxItems", "format", "pattern",
                "minLength", "maxLength", "title")


def _clean(sch: Any, depth: int) -> Optional[Dict[str, Any]]:
    if not isinstance(sch, dict):
        return None
    out = {k: copy.deepcopy(sch[k]) for k in _SCHEMA_KEYS if k in sch}
    if depth < 6 and isinstance(sch.get("properties"), dict):
        props = {}
        for k, v in sch["properties"].items():
            c = _clean(v, depth + 1)
            props[k] = c if c is not None else {}
        out["properties"] = props
        req = [r for r in (sch.get("required") or []) if r in props]
        if req:
            out["required"] = req
        out.setdefault("type", "object")
    if depth < 6 and isinstance(sch.get("items"), dict):
        c = _clean(sch["items"], depth + 1)
        if c is not None:
            out["items"] = c
        out.setdefault("type", "array")
    return out


def clean_schema(sch: Any, depth: int = 0) -> Optional[Dict[str, Any]]:
    out = _clean(sch, depth)
    if out is None:
        return None
    try:
        from jsonschema import Draft202012Validator

        Draft202012Validator.check_schema(out)
    except ImportError:
        pass
    except Exception:  # noqa: BLE001
        return None
    return out


def _typed_enum(values: List[Any], ftype: str) -> List[Any]:
    out: List[Any] = []
    for v in values:
        if ftype in ("number", "integer"):
            n = _num(v)
            if n is None:
                continue
            v = int(n) if ftype == "integer" else n
        elif ftype == "string":
            v = str(v)
        if v not in out:
            out.append(v)
    return out


def finalise_field(raw: Dict[str, Any], bound: Optional[Dict[str, Any]] = None,
                   example_candidates: Iterable[Any] = ()) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or not base.valid_name(raw.get("name")):
        return None
    name = raw["name"]
    ftype = base.normalise_type(raw.get("type"))
    if ftype == "file":
        f = base.normalise_file_field(dict(raw))
        for k in ("example", "schema", "default"):
            f.pop(k, None)
        f["label"] = raw.get("label") or base_label(name)
        f["description"] = raw.get("description") or ""
        f["required"] = _bool(raw.get("required"))
        return f

    bound = bound or None
    nested: Optional[Dict[str, Any]] = None
    btype = _primary_type(bound) if bound else None
    if btype in ("string", "number", "integer", "boolean", "object", "array"):
        ftype = btype
    if bound and btype in ("object", "array"):
        nested = clean_schema(bound)
    elif isinstance(raw.get("schema"), dict) and ftype in ("object", "array"):
        nested = clean_schema(raw["schema"])

    f: Dict[str, Any] = {"name": name, "type": ftype}
    f["label"] = raw.get("label") or base_label(name)
    f["description"] = raw.get("description") or (bound or {}).get("description") or ""
    f["required"] = _bool(raw.get("required"))

    fmt = _format_for(raw.get("format"), ftype)
    if fmt is None and bound:
        fmt = _format_for(_JSON_FORMATS.get(str(bound.get("format") or ""), bound.get("format")), ftype)
    enum = raw.get("enum") if isinstance(raw.get("enum"), list) and raw.get("enum") else (bound or {}).get("enum")
    if isinstance(enum, list) and enum and ftype in ("string", "number", "integer"):
        typed = _typed_enum(enum, ftype)
        if typed:
            f["enum"] = typed
            fmt = None
    if fmt:
        f["format"] = fmt

    numeric = ftype in ("number", "integer") or (ftype == "string" and fmt in _NUMERIC_STRING_FORMATS)
    if numeric and "enum" not in f:
        lo = _num((bound or {}).get("minimum"))
        hi = _num((bound or {}).get("maximum"))
        if lo is None:
            lo = _num(raw.get("min", raw.get("minimum")))
        if hi is None:
            hi = _num(raw.get("max", raw.get("maximum")))
        if lo is not None and hi is not None and lo > hi:
            lo, hi = hi, lo
        if lo is not None:
            f["min"] = lo
        if hi is not None:
            f["max"] = hi

    if ftype in ("object", "array") and nested and _primary_type(nested) == ftype:
        f["schema"] = nested
    if ftype == "array":
        items = (nested or {}).get("items") if nested else None
        if isinstance(items, dict) and _primary_type(items) in _ITEM_TYPES:
            f["items"] = {"type": _primary_type(items)}
        else:
            declared = raw.get("items")
            it = declared.get("type") if isinstance(declared, dict) else declared
            it = base.normalise_type(it) if it else "string"
            f["items"] = {"type": it if it in _ITEM_TYPES else "string"}

    if "default" in raw and raw["default"] is not None:
        d = coerce_example(f, raw["default"])
        if example_problem(f, d) is None:
            f["default"] = d

    example = best_example(f, *list(example_candidates), raw.get("example"), raw.get("default"))
    if example is not None:
        f["example"] = example
    else:
        f.pop("example", None)
    return f


# --------------------------------------------------------------------------- whole schema
def _type_from_usage(uses: List[Dict[str, Any]]) -> str:
    if not uses:
        return "string"
    if any(u.get("path") for u in uses):
        return "object"
    for u in uses:
        if u["step_type"] != "condition" or u["where"] != "expression":
            return "string"
        if not re.search(r"\}{2,}\s*(?:[<>]=?|==|!=)\s*-?\d|-?\d\s*(?:[<>]=?|==|!=)\s*\{{2,}", u["snippet"]):
            return "string"
    return "number"


def finalise_input_schema(input_schema: Optional[List[Dict[str, Any]]], steps: List[Any],
                          entry_step: Optional[str] = None, variables: Optional[Dict[str, Any]] = None,
                          catalogue: Optional[List[Dict[str, Any]]] = None,
                          example_payload: Optional[Dict[str, Any]] = None,
                          step_outputs: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    lookup = ParamLookup(catalogue)
    bound = bindings(steps, lookup)
    payload = example_payload or {}
    out: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for raw in input_schema or []:
        if not isinstance(raw, dict) or raw.get("name") in seen:
            continue
        name = raw.get("name")
        cands = [payload[name]] if name in payload else []
        f = finalise_field(raw, bound.get(name), cands)
        if f is None:
            continue
        out.append(f)
        seen.add(f["name"])

    uses = usages(steps)
    for name in undeclared_inputs(steps, entry_step, seen, variables, lookup, step_outputs):
        if not base.valid_name(name) or name in seen:
            continue
        b = bound.get(name)
        ftype = _primary_type(b) if b else _type_from_usage(uses.get(name, []))
        raw = {"name": name, "type": ftype or "string", "required": True,
               "description": "Read by the workflow's steps; nothing earlier produces it."}
        cands = [payload[name]] if name in payload else []
        f = finalise_field(raw, b, cands)
        if f is not None:
            out.append(f)
            seen.add(name)

    paths = read_paths(steps)
    for f in out:
        if f["type"] != "object" or f["name"] not in paths:
            continue
        merged = _merge(f.get("schema") or {"type": "object", "properties": {}}, paths[f["name"]])
        cleaned = clean_schema(merged)
        if cleaned is not None and cleaned != f.get("schema"):
            f["schema"] = cleaned
        if "example" not in f or example_problem(f, f["example"]) is not None:
            ex = best_example(f, *([f["example"]] if "example" in f else []))
            if ex is None:
                f.pop("example", None)
            else:
                f["example"] = ex
    return out


def example_payload_of(input_schema: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for f in input_schema or []:
        if isinstance(f, dict) and f.get("name") and not base.is_file_field(f) and "example" in f:
            out[f["name"]] = f["example"]
    return out


def usage_report(steps: List[Any], input_schema: Optional[List[Dict[str, Any]]],
                 catalogue: Optional[List[Dict[str, Any]]] = None) -> str:
    bound = bindings(steps, ParamLookup(catalogue))
    uses = usages(steps)
    names = [f.get("name") for f in input_schema or [] if isinstance(f, dict)]
    names += [n for n in uses if n not in names]
    lines: List[str] = []
    for name in names:
        items = uses.get(name, [])
        lines.append(f"- {name}: used {len(items)} time(s)")
        for u in items[:6]:
            lines.append(f"    · step {u['step_id']} ({u['step_type']}, {u['where']}): {u['snippet']}")
        if name in bound:
            lines.append(f"    · must satisfy: {json.dumps(bound[name], ensure_ascii=False)[:600]}")
    return "\n".join(lines) or "(no step reads an input)"


def registry_catalogue() -> List[Dict[str, Any]]:
    try:
        from app.services.tool_registry import ALL_TOOLS
    except Exception:  # noqa: BLE001
        return []
    out = []
    for spec in ALL_TOOLS or []:
        fn = spec.get("function") if isinstance(spec, dict) else None
        if isinstance(fn, dict) and fn.get("name"):
            out.append({"name": fn["name"], "input_schema": fn.get("parameters") or {}})
    return out


def finalise_definition(definition: Any) -> bool:
    """Apply ``finalise_input_schema`` to a saved definition in place; True when it changed."""
    before = list(_get(definition, "input_schema") or [])
    after = finalise_input_schema(before, list(_get(definition, "steps") or []), _get(definition, "entry_step"),
                                  _get(definition, "variables") or {}, registry_catalogue())
    if json.dumps(after, sort_keys=True, default=str) == json.dumps(before, sort_keys=True, default=str):
        return False
    if isinstance(definition, dict):
        definition["input_schema"] = after
    else:
        definition.input_schema = after
    return True
