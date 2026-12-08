"""Test plans: the cases a candidate must pass, each with an expectation.

- success:  must succeed (and match its expected output when one is given);
- envelope: any well-formed result;
- error:    must return an error envelope.

Only inputs known to be valid (worked examples, schema-valid model inputs,
fixtures, regressions) are held to success; schema samples only to envelope.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

import jsonschema

EXPECT_SUCCESS = "success"
EXPECT_ENVELOPE = "envelope"
EXPECT_ERROR = "error"

# Ordered: the first matching substring wins.
_NAME_HINTS: list[tuple[tuple[str, ...], Any]] = [
    (("timestamp", "date", "_at"), "2026-01-15"),
    (("email",), "person@example.com"),
    (("url",), "https://example.com/resource"),
    (("currency",), "GBP"),
    (("country",), "GB"),
    (("postcode",), "SW1A 1AA"),
    (("phone",), "+44 20 7946 0000"),
    (("reference", "id"), "REF-00123"),
    (("address",), "1 Example Street, London"),
    (("name",), "Example Name"),
    (("amount", "total", "price", "cost", "balance", "principal", "salary", "value", "fee"), 1250.0),
    (("rate", "percent"), 0.05),
    (("count", "quantity", "years", "age"), 3),
]


def _hint(name: str) -> Any:
    low = (name or "").lower()
    for keys, value in _NAME_HINTS:
        if any(k in low for k in keys):
            return value
    return None


@dataclass
class TestCase:
    __test__ = False  # not a pytest class

    case_id: str
    origin: str
    kwargs: dict[str, Any]
    expect: str = EXPECT_ENVELOPE
    expected: Any = None
    check_repeat: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "origin": self.origin,
            "kwargs": self.kwargs,
            "expect": self.expect,
            "expected": self.expected,
            "check_repeat": self.check_repeat,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "TestCase":
        return cls(
            case_id=str(d.get("case_id")),
            origin=d.get("origin", ""),
            kwargs=dict(d.get("kwargs") or {}),
            expect=d.get("expect", EXPECT_ENVELOPE),
            expected=d.get("expected"),
            check_repeat=bool(d.get("check_repeat")),
            note=d.get("note", ""),
        )


@dataclass
class TestPlan:
    __test__ = False

    cases: list[TestCase] = field(default_factory=list)
    weak: bool = False

    def add(self, case: TestCase) -> None:
        self.cases.append(case)

    def to_dict(self) -> dict[str, Any]:
        return {"cases": [c.to_dict() for c in self.cases], "weak": self.weak}

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "TestPlan":
        d = d or {}
        return cls(cases=[TestCase.from_dict(c) for c in d.get("cases") or []], weak=bool(d.get("weak")))


def _clamp(value: float, definition: dict[str, Any]) -> float:
    lo = definition.get("minimum", definition.get("exclusiveMinimum"))
    hi = definition.get("maximum", definition.get("exclusiveMaximum"))
    if isinstance(lo, (int, float)) and value < lo:
        value = lo
    if isinstance(hi, (int, float)) and value > hi:
        value = hi
    return value


def sample_value(name: str, definition: dict[str, Any] | None, depth: int = 0) -> Any:
    d = definition if isinstance(definition, dict) else {}
    if "default" in d:
        return copy.deepcopy(d["default"])
    if isinstance(d.get("enum"), list) and d["enum"]:
        return copy.deepcopy(d["enum"][0])
    if isinstance(d.get("examples"), list) and d["examples"]:
        return copy.deepcopy(d["examples"][0])
    t = d.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "null")
    if t == "object":
        props = d.get("properties")
        if isinstance(props, dict) and props and depth < 3:
            return {k: sample_value(k, v, depth + 1) for k, v in props.items()}
        return {"key": "value"}
    if t == "array":
        items = d.get("items") if isinstance(d.get("items"), dict) else {"type": "string"}
        return [sample_value(name, items, depth + 1)]
    if t == "boolean":
        return True
    if t == "integer":
        hint = _hint(name)
        base = int(hint) if isinstance(hint, (int, float)) and not isinstance(hint, bool) else 3
        return int(_clamp(base, d))
    if t == "number":
        hint = _hint(name)
        base = float(hint) if isinstance(hint, (int, float)) and not isinstance(hint, bool) else 1250.0
        return float(_clamp(base, d))
    if t == "null":
        return None
    hint = _hint(name)
    if isinstance(hint, str):
        return hint
    return f"sample_{name}"


def _boundary_value(definition: dict[str, Any]) -> tuple[bool, Any]:
    t = definition.get("type")
    if t == "array":
        return True, []
    if t in ("number", "integer"):
        lo = definition.get("minimum")
        return True, lo if isinstance(lo, (int, float)) else 0
    if t == "string" and not definition.get("enum"):
        return True, ""
    return False, None


def schema_cases(properties: dict[str, Any], required: list[str], boundary: bool = False) -> list[TestCase]:
    full = {k: sample_value(k, v) for k, v in properties.items()}
    req_only = {k: full[k] for k in required if k in full}
    cases = [
        TestCase("schema_empty", "schema_full", {}, EXPECT_ENVELOPE, note="no arguments at all"),
        TestCase("schema_full", "schema_full", full, EXPECT_ENVELOPE, note="every parameter, sampled"),
    ]
    if req_only != full:
        cases.append(TestCase("required_only", "required_only", req_only, EXPECT_ENVELOPE,
                              note="only the required parameters"))
    if boundary:
        for name, definition in properties.items():
            ok, value = _boundary_value(definition if isinstance(definition, dict) else {})
            if not ok:
                continue
            kwargs = dict(full)
            kwargs[name] = value
            cases.append(TestCase(f"boundary_{name}", "boundary", kwargs, EXPECT_ENVELOPE,
                                  note=f"{name} at its boundary ({value!r})"))
    return cases


def missing_required_cases(base: dict[str, Any], required: list[str]) -> list[TestCase]:
    cases = []
    for name in required[:3]:
        kwargs = {k: v for k, v in base.items() if k != name}
        cases.append(TestCase(f"missing_{name}", "missing_required", kwargs, EXPECT_ERROR,
                              note=f"required parameter '{name}' is missing"))
    return cases


def validate_input(schema: dict[str, Any] | None, value: Any) -> str | None:
    """The first schema error, or None when the value is valid."""
    if not isinstance(schema, dict):
        return None
    try:
        validator = jsonschema.Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(value), key=lambda e: list(e.path))
    except jsonschema.SchemaError as e:
        return f"input schema is invalid: {e.message}"
    if not errors:
        return None
    e = errors[0]
    path = "/".join(str(p) for p in e.path)
    return f"{path or '(root)'}: {e.message}"
