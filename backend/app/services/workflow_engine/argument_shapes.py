"""Plan-time check that every activity step is given arguments of the shape its input
schema declares.

It catches the wrong field name, a scalar where a record is required, and a missing
required nested field, each certain to fail the run with a 422. Only what is known
is judged: agent answers, transforms and promoted values have no declared type and
are never reported. An absent field is reported by
``contracts.check_output_references``, not here.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

_WHOLE = re.compile(r"^\s*\{\{\s*([^{}]+?)\s*\}\}\s*$")
_ANY = re.compile(r"\{\{[^{}]*\}\}")
_STEP_OUT = re.compile(r"^step_(.+?)_output$")

MISSING = object()


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _type(schema: Any) -> Optional[str]:
    if not isinstance(schema, dict):
        return None
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), None)
    if t is None and "properties" in schema:
        t = "object"
    if t == "file":
        t = "string"
    return t


def _schema_at(schema: Any, parts: List[str]) -> Any:
    node = schema
    for part in parts:
        if not isinstance(node, dict):
            return None
        if part.isdigit() or part == "[]":
            node = node.get("items")
            continue
        props = node.get("properties")
        if isinstance(props, dict):
            if part in props:
                node = props[part]
                continue
            if node.get("additionalProperties") in (None, False):
                return MISSING
            return None
        if _type(node) == "array" and isinstance(node.get("items"), dict):
            node = node["items"]
            sub = node.get("properties") if isinstance(node, dict) else None
            if isinstance(sub, dict) and part in sub:
                node = sub[part]
                continue
        return None
    return node


def _split(ref: str) -> List[str]:
    ref = ref.split("|", 1)[0].strip()
    parts: List[str] = []
    for chunk in ref.split("."):
        m = re.match(r"^([^\[]*)((?:\[\d+\])*)$", chunk)
        if not m:
            parts.append(chunk)
            continue
        if m.group(1):
            parts.append(m.group(1))
        parts += re.findall(r"\[(\d+)\]", m.group(2))
    return parts


def _type_name(t: Any) -> str:
    return getattr(t, "value", t) or ""


def activity_contract(step: Any, activities: Optional[Dict[str, Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    cfg = _get(step, "config") or {}
    t = _type_name(_get(step, "type"))
    if t == "agent":
        schema = cfg.get("output_schema")
        return {"output": schema} if isinstance(schema, dict) and schema else None
    if t != "tool":
        return None
    listing = (activities or {}).get(cfg.get("tool_name") or "")
    version = cfg.get("tool_version")
    if listing and (not version or not listing.get("version") or str(listing.get("version")) == str(version)):
        return {"input": listing.get("input"), "output": listing.get("output")}
    req = cfg.get("code_requirement")
    if isinstance(req, dict) and (req.get("input_schema") or req.get("output_schema")):
        return {"input": req.get("input_schema"), "output": req.get("output_schema")}
    if listing:
        return {"input": listing.get("input"), "output": listing.get("output")}
    return None


class _Context:
    def __init__(self, definition: Any, activities: Optional[Dict[str, Dict[str, Any]]],
                 typed_inputs: Optional[Iterable[str]] = None) -> None:
        allowed = set(typed_inputs) if typed_inputs is not None else None
        self.inputs: Dict[str, Any] = {}
        for field in _get(definition, "input_schema") or []:
            name = _get(field, "name")
            if not name or (allowed is not None and name not in allowed):
                continue
            schema = _get(field, "schema") or ({"type": _get(field, "type")} if _get(field, "type") else None)
            if schema:
                self.inputs[name] = schema
        self.contracts: Dict[str, Optional[Dict[str, Any]]] = {}
        for step in _get(definition, "steps") or []:
            self.contracts[_get(step, "id")] = activity_contract(step, activities)

    def reference(self, ref: str) -> Any:
        parts = _split(ref)
        if not parts:
            return None
        head = parts[0]
        m = _STEP_OUT.match(head)
        if m:
            contract = self.contracts.get(m.group(1))
            out = (contract or {}).get("output")
            if not isinstance(out, dict):
                return None
            return _schema_at(out, parts[1:]) if len(parts) > 1 else out
        if head == "input" and len(parts) > 1:
            head, parts = parts[1], parts[1:]
        schema = self.inputs.get(head)
        if schema is None:
            return None
        return _schema_at(schema, parts[1:]) if len(parts) > 1 else schema


def _compatible(expected: Any, got: Any, got_schema: Any = None) -> bool:
    if not expected or not got or expected == got:
        return True
    if {expected, got} <= {"number", "integer"}:
        return True
    if expected == "string":
        return True
    if expected in ("number", "integer", "boolean") and got == "string":
        return True
    if expected in ("number", "integer", "boolean", "array") and got == "object":
        props = (got_schema or {}).get("properties") if isinstance(got_schema, dict) else None
        if isinstance(props, dict) and len(props) == 1:
            return True
    if expected == "array" and got == "string":
        return True
    return False


def _describe(schema: Any) -> str:
    t = _type(schema)
    if t == "object":
        props = list(((schema or {}).get("properties") or {}).keys())
        if props:
            shown = ", ".join(props[:5]) + ("…" if len(props) > 5 else "")
            return f"a record with {shown}"
        return "a record"
    if t == "array":
        return "a list"
    return f"a {t}" if t else "a value"


class _Checker:
    def __init__(self, ctx: _Context, step_id: str, tool: str) -> None:
        self.ctx = ctx
        self.step_id = step_id
        self.tool = tool
        self.issues: List[Dict[str, Any]] = []

    def report(self, path: str, problem: str) -> None:
        self.issues.append({
            "severity": "error", "code": "dataflow.argument_shape", "step_id": self.step_id,
            "field": f"arguments.{path}" if path else "arguments",
            "message": f"Step '{self.step_id}' calls '{self.tool}': {path or 'arguments'} {problem}",
        })

    def check(self, value: Any, schema: Any, path: str) -> None:
        if not isinstance(schema, dict):
            return
        expected = _type(schema)
        if isinstance(value, dict):
            if expected not in (None, "object", "string"):
                self.report(path, f"should be {_describe(schema)}, but is given a record")
                return
            if expected == "object":
                props = schema.get("properties") or {}
                for req in schema.get("required") or []:
                    if req not in value:
                        self.report(f"{path}.{req}" if path else req, f"is required by {_describe(schema)} but is not given")
                for k, v in value.items():
                    if k in props:
                        self.check(v, props[k], f"{path}.{k}" if path else k)
                    elif schema.get("additionalProperties") is False:
                        self.report(f"{path}.{k}" if path else k, "is not a field of the input schema")
            return
        if isinstance(value, list):
            if expected not in (None, "array", "string"):
                self.report(path, f"should be {_describe(schema)}, but is given a list")
                return
            if expected == "array" and isinstance(schema.get("items"), dict):
                for i, item in enumerate(value):
                    self.check(item, schema["items"], f"{path}[{i}]")
            return
        if isinstance(value, str):
            m = _WHOLE.match(value)
            if m:
                got = self.ctx.reference(m.group(1))
                if got is MISSING or got is None:
                    return
                self.compare(schema, got, path, m.group(1))
                return
            if _ANY.search(value) and expected in ("object", "array"):
                self.report(path, f"should be {_describe(schema)}, but is given text with embedded references. "
                                  "Pass one reference to the whole value instead.")
            return
        if isinstance(value, (bool, int, float)) and expected in ("object", "array"):
            self.report(path, f"should be {_describe(schema)}, but is given the literal {value!r}")

    def compare(self, expected_schema: Dict[str, Any], got_schema: Dict[str, Any], path: str, ref: str) -> None:
        expected, got = _type(expected_schema), _type(got_schema)
        if not _compatible(expected, got, got_schema):
            self.report(path, f"should be {_describe(expected_schema)}, but {{{{{ref}}}}} is {_describe(got_schema)}")
            return
        if expected == "object" and got == "object":
            eprops = expected_schema.get("properties") or {}
            gprops = got_schema.get("properties") or {}
            if not gprops:
                return
            for req in expected_schema.get("required") or []:
                if req not in gprops:
                    self.report(f"{path}.{req}" if path else req,
                                f"is required, but {{{{{ref}}}}} ({_describe(got_schema)}) has no such field")
                elif isinstance(eprops.get(req), dict) and isinstance(gprops.get(req), dict):
                    self.compare(eprops[req], gprops[req], f"{path}.{req}" if path else req, f"{ref}.{req}")


def check_argument_shapes(definition: Any, activities: Optional[Dict[str, Dict[str, Any]]] = None,
                          typed_inputs: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    ctx = _Context(definition, activities, typed_inputs)
    issues: List[Dict[str, Any]] = []
    for step in _get(definition, "steps") or []:
        if _type_name(_get(step, "type")) != "tool":
            continue
        cfg = _get(step, "config") or {}
        contract = ctx.contracts.get(_get(step, "id")) or {}
        params = contract.get("input")
        if not isinstance(params, dict) or not params.get("properties"):
            continue
        args = cfg.get("arguments") or cfg.get("arguments_template")
        if not isinstance(args, dict):
            continue
        checker = _Checker(ctx, _get(step, "id"), cfg.get("tool_name") or "")
        props = params.get("properties") or {}
        for key, value in args.items():
            if key in props:
                checker.check(value, props[key], key)
        issues += checker.issues
    return issues


def catalog_from_listing(tools: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for t in tools or []:
        name = t.get("name")
        if not name:
            continue
        versions = t.get("versions") or [t]
        chosen = None
        for v in versions:
            status = (v.get("status") or "").lower()
            if v.get("is_active") or status in ("active", "approved") or v.get("approved"):
                chosen = v
                if v.get("is_active") or status == "active":
                    break
        chosen = chosen or t
        schema = chosen.get("schema") or chosen.get("tool_schema") or t.get("schema") or {}
        params = schema.get("function", {}).get("parameters") if isinstance(schema, dict) and "function" in schema else \
            (schema.get("parameters") if isinstance(schema, dict) and "parameters" in schema else schema)
        out[name] = {"input": params or None, "output": chosen.get("output_schema") or t.get("output_schema"),
                     "version": chosen.get("version") or t.get("version")}
    return out


def catalog_from_inventory(activities: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for a in activities or []:
        name = a.get("name")
        if not name:
            continue
        params = a.get("parameters") or a.get("input_schema") or {}
        if isinstance(params, dict) and params and "type" not in params and "properties" not in params:
            params = {"type": "object", "properties": params}
        out[name] = {"input": params or None, "output": a.get("output_schema"), "version": a.get("version")}
    return out
