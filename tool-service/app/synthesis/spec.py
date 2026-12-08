"""Typed carriers of the synthesis pipeline.

`SynthesisSpec` is the contract: what to build, for whom, and how to tell it
works. `Verdict` carries a fault class so the pipeline answers each failure
the right way (code → repair, spec → caller, harness → abort, transport →
model/network). Every parameter shape callers send is normalised here.
"""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Literal

Purpose = Literal["tool", "activity"]
Kind = Literal["pure", "http"]
Fault = Literal["code", "spec", "harness", "transport"]

PURE_API_DETAILS = "No external API. Pure computation over the inputs."

_PURPOSES = ("tool", "activity")
_KINDS = ("pure", "http")
_SIDE_EFFECTS = ("none", "read-only", "write", "delete")

_TYPE_FIXES = {
    "float": "number",
    "double": "number",
    "decimal": "number",
    "int": "integer",
    "str": "string",
    "text": "string",
    "bool": "boolean",
    "dict": "object",
    "map": "object",
    "list": "array",
    "tuple": "array",
}

_FEEDBACK_LIMITS = {"previous_code": 12000, "runtime_error": 4000, "comment": 2000}
_DIRECTIVE_LIMIT = 12
_DIRECTIVE_CHARS = 500
_REGRESSION_LIMIT = 20

_INDUSTRY_LIMITS = {
    "ref": 200,
    "title": 300,
    "category": 100,
    "force": 50,
    "body": 4000,
    "jurisdiction": 100,
    "as_of": 50,
    "path": 500,
}
_INDUSTRY_MAX = 12


# ── schema helpers ──────────────────────────────────────────────────────


def fix_schema_types(schema: Any) -> Any:
    """Recursively rewrite Python-ish type names to JSON Schema names."""
    if isinstance(schema, list):
        return [fix_schema_types(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "type":
            if isinstance(value, str):
                out[key] = _TYPE_FIXES.get(value.lower(), value)
            elif isinstance(value, list):
                out[key] = [_TYPE_FIXES.get(v.lower(), v) if isinstance(v, str) else v for v in value]
            else:
                out[key] = value
        elif key == "properties" and isinstance(value, dict):
            out[key] = {k: fix_schema_types(v) for k, v in value.items()}
        elif isinstance(value, (dict, list)):
            out[key] = fix_schema_types(value)
        else:
            out[key] = value
    return out


def normalise_input_schema(parameters: Any, required: Any = None) -> dict[str, Any]:
    """Accept every parameter shape callers send and return an object schema."""
    params = parameters if isinstance(parameters, dict) else {}
    if params.get("type") == "object" and isinstance(params.get("properties"), dict):
        schema = copy.deepcopy(params)
    elif (
        isinstance(params.get("properties"), dict)
        and params["properties"].get("type") == "object"
        and isinstance(params["properties"].get("properties"), dict)
    ):
        inner = params["properties"]
        schema = {"type": "object", "properties": copy.deepcopy(inner["properties"])}
        if inner.get("required") and required is None:
            required = inner.get("required")
    elif isinstance(params.get("properties"), dict) and "type" not in params:
        schema = {"type": "object", "properties": copy.deepcopy(params["properties"])}
        if params.get("required") and required is None:
            required = params.get("required")
    else:
        props: dict[str, Any] = {}
        for name, value in params.items():
            if isinstance(value, dict):
                props[name] = copy.deepcopy(value)
            elif isinstance(value, str):
                props[name] = {"type": "string", "description": value}
            else:
                props[name] = {"type": "string"}
        schema = {"type": "object", "properties": props}
    schema = fix_schema_types(schema)
    req = required if required is not None else schema.get("required")
    props = schema.get("properties") or {}
    schema["required"] = [r for r in (req or []) if isinstance(r, str) and r in props]
    if not schema["required"]:
        schema.pop("required")
    return schema


def _looks_pure(*texts: str) -> bool:
    blob = " ".join(t for t in texts if t).lower()
    if "no external api" in blob or "pure computation" in blob:
        return True
    return not any(word in blob for word in ("http", "endpoint", "api"))


def _clip(value: Any, limit: int) -> str:
    return str(value)[:limit]


def _feedback(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for key, limit in _FEEDBACK_LIMITS.items():
        if raw.get(key):
            out[key] = _clip(raw[key], limit)
    if isinstance(raw.get("failing_input"), dict):
        out["failing_input"] = copy.deepcopy(raw["failing_input"])
    directives = raw.get("directives")
    if isinstance(directives, list):
        clean = [_clip(d, _DIRECTIVE_CHARS) for d in directives if isinstance(d, str) and d.strip()]
        if clean:
            out["directives"] = clean[:_DIRECTIVE_LIMIT]
    if not (out.get("runtime_error") or out.get("comment") or out.get("directives")):
        return {}
    return out


def _regressions(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        key = json.dumps(item, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        out.append(copy.deepcopy(item))
    return out[-_REGRESSION_LIMIT:]


def _industry(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        clean = {k: _clip(item[k], lim) for k, lim in _INDUSTRY_LIMITS.items() if item.get(k) not in (None, "")}
        if not clean.get("title") or not clean.get("body"):
            continue
        out.append(clean)
        if len(out) >= _INDUSTRY_MAX:
            break
    return out


# ── examples ────────────────────────────────────────────────────────────


@dataclass
class Example:
    input: dict[str, Any]
    output: Any = None
    note: str = ""

    @classmethod
    def parse(cls, raw: Any) -> "Example | None":
        if not isinstance(raw, dict):
            return None
        inp = raw.get("input", raw.get("inputs", raw.get("arguments")))
        if not isinstance(inp, dict):
            return None
        if "output" in raw:
            out = raw["output"]
        elif "expected_output" in raw:
            out = raw["expected_output"]
        else:
            out = raw.get("expected")
        note = raw.get("note") or raw.get("explanation") or ""
        return cls(input=inp, output=out, note=str(note))

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"input": self.input, "output": self.output}
        if self.note:
            d["note"] = self.note
        return d


# ── the spec ────────────────────────────────────────────────────────────


@dataclass
class SynthesisSpec:
    name: str
    description: str
    purpose: Purpose = "tool"
    kind: Kind = "pure"
    input_schema: dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})
    output_schema: dict[str, Any] | None = None
    examples: list[Example] = field(default_factory=list)
    api_details: str = ""
    expected_output_shape: str = ""
    secrets: list[str] = field(default_factory=list)
    side_effects: str = "none"
    http_fixtures: list[dict[str, Any]] = field(default_factory=list)
    origin: str = "request"
    feedback: dict[str, Any] = field(default_factory=dict)
    regression_inputs: list[dict[str, Any]] = field(default_factory=list)
    industry_knowledge: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_request(cls, **kw: Any) -> "SynthesisSpec":
        name = str(kw.get("name") or kw.get("tool_name") or "").strip()
        description = str(kw.get("description") or kw.get("goal") or "").strip()
        purpose = kw.get("purpose") or "tool"
        if purpose not in _PURPOSES:
            purpose = "tool"
        api_details = str(kw.get("api_details") or kw.get("api") or "")
        kind = kw.get("kind")
        if kind not in _KINDS:
            kind = "pure" if _looks_pure(description, api_details) else "http"
        params = kw.get("input_schema")
        if params is None:
            params = kw.get("parameters", {})
        input_schema = normalise_input_schema(params, kw.get("required"))
        output_schema = kw.get("output_schema")
        output_schema = fix_schema_types(output_schema) if isinstance(output_schema, dict) else None
        examples = [e for e in (Example.parse(x) for x in (kw.get("examples") or [])) if e]
        side_effects = kw.get("side_effects") or "none"
        if side_effects not in _SIDE_EFFECTS:
            side_effects = "none"
        secrets = [str(s) for s in (kw.get("secrets") or kw.get("required_secrets") or []) if s]
        fixtures = [f for f in (kw.get("http_fixtures") or []) if isinstance(f, dict)]
        return cls(
            name=name,
            description=description,
            purpose=purpose,
            kind=kind,
            input_schema=input_schema,
            output_schema=output_schema,
            examples=examples,
            api_details=api_details,
            expected_output_shape=str(kw.get("expected_output_shape") or kw.get("expected_output") or ""),
            secrets=secrets,
            side_effects=side_effects,
            http_fixtures=fixtures,
            origin=str(kw.get("origin") or "request"),
            feedback=_feedback(kw.get("feedback")),
            regression_inputs=_regressions(kw.get("regression_inputs")),
            industry_knowledge=_industry(kw.get("industry_knowledge")),
        )

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SynthesisSpec":
        d = dict(d or {})
        return cls(
            name=d.get("name", ""),
            description=d.get("description", ""),
            purpose=d.get("purpose") if d.get("purpose") in _PURPOSES else "tool",
            kind=d.get("kind") if d.get("kind") in _KINDS else "pure",
            input_schema=d.get("input_schema") or {"type": "object", "properties": {}},
            output_schema=d.get("output_schema"),
            examples=[e for e in (Example.parse(x) for x in d.get("examples") or []) if e],
            api_details=d.get("api_details", ""),
            expected_output_shape=d.get("expected_output_shape", ""),
            secrets=list(d.get("secrets") or []),
            side_effects=d.get("side_effects") if d.get("side_effects") in _SIDE_EFFECTS else "none",
            http_fixtures=list(d.get("http_fixtures") or []),
            origin=d.get("origin", "request"),
            feedback=_feedback(d.get("feedback")),
            regression_inputs=_regressions(d.get("regression_inputs")),
            industry_knowledge=_industry(d.get("industry_knowledge")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "purpose": self.purpose,
            "kind": self.kind,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "examples": [e.to_dict() for e in self.examples],
            "api_details": self.api_details,
            "expected_output_shape": self.expected_output_shape,
            "secrets": list(self.secrets),
            "side_effects": self.side_effects,
            "http_fixtures": list(self.http_fixtures),
            "origin": self.origin,
            "feedback": dict(self.feedback),
            "regression_inputs": list(self.regression_inputs),
            "industry_knowledge": list(self.industry_knowledge),
        }

    @property
    def properties(self) -> dict[str, Any]:
        return self.input_schema.get("properties") or {}

    @property
    def required(self) -> list[str]:
        return list(self.input_schema.get("required") or [])

    def content_hash(self) -> str:
        payload: dict[str, Any] = {
            "name": self.name,
            "purpose": self.purpose,
            "kind": self.kind,
            "description": self.description,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "examples": [e.to_dict() for e in self.examples],
            "api_details": self.api_details,
        }
        if self.feedback:
            payload["feedback"] = self.feedback
        if self.regression_inputs:
            payload["regression_inputs"] = self.regression_inputs
        if self.industry_knowledge:
            payload["industry_knowledge"] = self.industry_knowledge
        blob = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def tool_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_schema,
            },
        }


CodeSpec = SynthesisSpec


# ── verdicts and candidates ─────────────────────────────────────────────


@dataclass
class CaseReport:
    case_id: str
    origin: str = ""
    ok: bool = False
    expectation: str = ""
    detail: str = ""
    input: Any = None
    expected: Any = None
    actual: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "origin": self.origin,
            "ok": self.ok,
            "expectation": self.expectation,
            "detail": self.detail,
            "input": self.input,
            "expected": self.expected,
            "actual": self.actual,
        }


@dataclass
class Verdict:
    ok: bool
    stage: str = ""
    diagnostic: str = ""
    fault: Fault = "code"
    repaired_code: str | None = None
    cases: list[CaseReport] = field(default_factory=list)
    mismatches: list[dict[str, Any]] = field(default_factory=list)

    @property
    def cases_passed(self) -> int:
        return sum(1 for c in self.cases if c.ok)

    @property
    def our_fault(self) -> bool:
        return self.fault in ("harness", "transport")

    def signature(self) -> str:
        failing = ",".join(sorted(c.case_id for c in self.cases if not c.ok))
        lines = [ln for ln in (self.diagnostic or "").strip().splitlines() if ln.strip()]
        last = lines[-1][:120] if lines else ""
        return f"{self.stage}|{failing}|{last}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "stage": self.stage,
            "diagnostic": self.diagnostic,
            "fault": self.fault,
            "cases": [c.to_dict() for c in self.cases],
            "cases_passed": self.cases_passed,
            "mismatches": list(self.mismatches),
        }


@dataclass
class Attempt:
    n: int
    stage: str
    ok: bool
    diagnostic: str = ""
    fault: str = ""
    model: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "n": self.n,
            "stage": self.stage,
            "ok": self.ok,
            "diagnostic": self.diagnostic,
            "fault": self.fault,
            "model": self.model,
        }


@dataclass
class Candidate:
    code: str
    model: str = ""
    attempts: list[Attempt] = field(default_factory=list)
    verdict: Verdict | None = None

    def record(self, verdict: Verdict, model: str = "") -> Attempt:
        attempt = Attempt(
            n=len(self.attempts) + 1,
            stage=verdict.stage,
            ok=verdict.ok,
            diagnostic=(verdict.diagnostic or "")[:2000],
            fault=verdict.fault,
            model=model or self.model,
        )
        self.attempts.append(attempt)
        self.verdict = verdict
        return attempt

    def history(self) -> list[dict[str, Any]]:
        return [a.to_dict() for a in self.attempts]
