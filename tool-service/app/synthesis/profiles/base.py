"""CodeProfile: everything that differs between building a tool and an activity.

Spec validation, test planning, prompts, verification settings, arbitration,
review and runtime policy. The layers are shared; every difference lives here.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from typing import Any

import jsonschema

from app.synthesis.spec import PURE_API_DETAILS, SynthesisSpec, Verdict
from app.synthesis.sandbox import SandboxOptions
from app.synthesis.testplan import (
    EXPECT_SUCCESS,
    TestCase,
    TestPlan,
    missing_required_cases,
    sample_value,
    schema_cases,
    validate_input,
)

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass
class RuntimePolicy:
    lenient_inputs: bool
    validate_output: bool
    allow_fallback: bool


@dataclass
class ReviewDecision:
    auto_approve: bool
    review_required: bool  # a person must approve, whatever the settings say
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {"auto_approve": self.auto_approve, "review_required": self.review_required, "reason": self.reason}


def _strip_required(schema: Any) -> Any:
    if isinstance(schema, list):
        return [_strip_required(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    return {k: _strip_required(v) for k, v in schema.items() if k != "required"}


def _schema_problem(schema: Any) -> str | None:
    try:
        jsonschema.Draft202012Validator.check_schema(schema)
    except jsonschema.SchemaError as e:
        return e.message
    return None


class CodeProfile:
    purpose = "tool"
    arbitrates = False

    # ── knobs (overridden by subclasses) ──
    def compare_example_outputs(self, spec: SynthesisSpec) -> bool:
        return True

    def check_determinism(self, spec: SynthesisSpec) -> bool:
        return False

    def boundary_cases(self, spec: SynthesisSpec) -> bool:
        return False

    def wants_llm_cases(self, spec: SynthesisSpec) -> bool:
        return True

    def extra_forbidden_modules(self, spec: SynthesisSpec) -> tuple[str, ...]:
        return ()

    def sandbox_options(self, spec: SynthesisSpec) -> SandboxOptions:
        http = spec.kind == "http"
        return SandboxOptions(
            block_network=not http,
            http_stub=http,
            fixtures=list(spec.http_fixtures),
            secrets={name: "sandbox-test-secret" for name in spec.secrets} or None,
        )

    def allow_transport_errors(self, spec: SynthesisSpec) -> bool:
        return spec.kind == "http"

    def runtime_policy(self) -> RuntimePolicy:
        return RuntimePolicy(lenient_inputs=True, validate_output=True, allow_fallback=False)

    # ── prompts ──
    def system_prompt(self, spec: SynthesisSpec, plan: TestPlan | None) -> str:  # pragma: no cover
        raise NotImplementedError

    def user_prompt(self, spec: SynthesisSpec) -> str:  # pragma: no cover
        raise NotImplementedError

    # ── validation ──
    def validate_purpose(self, spec: SynthesisSpec, strict: bool) -> tuple[list[str], list[str]]:
        return [], []

    def validate_spec(self, spec: SynthesisSpec, strict: bool = True) -> tuple[list[str], list[str]]:
        issues: list[str] = []
        warnings: list[str] = []
        if not NAME_RE.match(spec.name or ""):
            issues.append(f"name '{spec.name}' must be snake_case, 3–64 characters, starting with a letter")
        if len((spec.description or "").strip()) < 10:
            issues.append("description must say what the code does (at least 10 characters)")
        input_ok = True
        problem = _schema_problem(spec.input_schema)
        if problem:
            issues.append(f"input_schema is not a valid JSON Schema: {problem}")
            input_ok = False
        output_ok = True
        if spec.output_schema is not None:
            problem = _schema_problem(spec.output_schema)
            if problem:
                issues.append(f"output_schema is not a valid JSON Schema: {problem}")
                output_ok = False
        for name, definition in spec.properties.items():
            if isinstance(definition, dict) and definition.get("type") == "object" and not definition.get("properties"):
                warnings.append(f"parameter '{name}' is an object with no declared properties")
            if not _IDENT_RE.match(name):
                warnings.append(f"parameter '{name}' is not a Python identifier")
        for i, ex in enumerate(spec.examples, 1):
            if input_ok:
                err = validate_input(spec.input_schema, ex.input)
                if err:
                    issues.append(f"example {i} input does not satisfy the input schema: {err}")
            if output_ok and spec.output_schema and ex.output is not None:
                err = validate_input(_strip_required(spec.output_schema), ex.output)
                if err:
                    issues.append(f"example {i} output does not satisfy the output schema: {err}")
        if spec.kind == "http" and (spec.api_details or "").strip() == PURE_API_DETAILS:
            issues.append("kind is 'http' but api_details says there is no external API")
        p_issues, p_warnings = self.validate_purpose(spec, strict)
        return issues + p_issues, warnings + p_warnings

    # ── test planning ──
    def build_test_plan(self, spec: SynthesisSpec, llm_inputs: list[dict[str, Any]] | None = None) -> TestPlan:
        plan = TestPlan()
        llm_inputs = list(llm_inputs or [])
        compare = self.compare_example_outputs(spec)
        repeat = self.check_determinism(spec)
        example_inputs = []
        for i, ex in enumerate(spec.examples, 1):
            example_inputs.append(ex.input)
            plan.add(TestCase(
                f"example_{i}", "example", copy.deepcopy(ex.input), EXPECT_SUCCESS,
                expected=copy.deepcopy(ex.output) if compare else None,
                check_repeat=repeat, note=ex.note or "worked example",
            ))
        for i, fx in enumerate(spec.http_fixtures, 1):
            if isinstance(fx.get("for_input"), dict):
                plan.add(TestCase(f"fixture_{i}", "fixture", copy.deepcopy(fx["for_input"]), EXPECT_SUCCESS,
                                  note="answered by a recorded API response"))
        failing = (spec.feedback or {}).get("failing_input")
        if isinstance(failing, dict) and failing not in example_inputs and validate_input(spec.input_schema, failing) is None:
            plan.add(TestCase("failed_input", "regression", copy.deepcopy(failing), EXPECT_SUCCESS,
                              check_repeat=repeat, note="the input the previous version failed on"))
        for i, reg in enumerate(spec.regression_inputs, 1):
            if validate_input(spec.input_schema, reg) is None:
                plan.add(TestCase(f"regression_{i}", "regression", copy.deepcopy(reg), EXPECT_SUCCESS,
                                  check_repeat=repeat, note="an input an earlier version had to handle"))
        for i, inp in enumerate(llm_inputs, 1):
            plan.add(TestCase(f"realistic_{i}", "llm", copy.deepcopy(inp), EXPECT_SUCCESS,
                              check_repeat=repeat, note="a realistic caller input"))
        for case in schema_cases(spec.properties, spec.required, self.boundary_cases(spec)):
            plan.add(case)
        if spec.examples:
            base = spec.examples[0].input
        elif llm_inputs:
            base = llm_inputs[0]
        else:
            base = {k: sample_value(k, v) for k, v in spec.properties.items()}
        for case in missing_required_cases(base, spec.required):
            plan.add(case)
        plan.weak = not any(c.expect == EXPECT_SUCCESS for c in plan.cases)
        return plan

    # ── review ──
    def review_purpose(self, spec: SynthesisSpec, verdict: Verdict | None, plan: TestPlan | None) -> ReviewDecision:
        return ReviewDecision(auto_approve=True, review_required=False, reason="verified")

    def review(self, spec: SynthesisSpec, verdict: Verdict | None, plan: TestPlan | None,
               auto_approve_enabled: bool) -> ReviewDecision:
        if spec.side_effects in ("write", "delete"):
            return ReviewDecision(False, True, f"declares '{spec.side_effects}' side effects")
        if not auto_approve_enabled:
            return ReviewDecision(False, False, "auto-approval is disabled on this service")
        return self.review_purpose(spec, verdict, plan)
