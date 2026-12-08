"""The activity profile: a deterministic workflow step whose output fields later
steps read by name.

It requires an output schema and exact examples, checks determinism, uses the
oracle, and never falls back at run time. Realistic inputs are always added:
the examples pin the arithmetic, but what breaks an activity at run time is the
input it really receives (upstream agents' JSON, rows with optional fields
missing).
"""
from __future__ import annotations

from app.synthesis.profiles.base import CodeProfile, ReviewDecision, RuntimePolicy
from app.synthesis.prompts import activity as prompts
from app.synthesis.spec import SynthesisSpec, Verdict
from app.synthesis.testplan import TestPlan


class ActivityProfile(CodeProfile):
    purpose = "activity"
    arbitrates = True

    def validate_purpose(self, spec: SynthesisSpec, strict: bool) -> tuple[list[str], list[str]]:
        soft: list[str] = []
        hard: list[str] = []
        warnings: list[str] = []
        if not spec.output_schema:
            soft.append("an activity needs an output_schema: later steps read its fields by name")
        elif spec.output_schema.get("type") not in (None, "object"):
            warnings.append("output_schema is not an object; later steps cannot read fields from it by name")
        need = 2 if spec.kind == "pure" else 1
        with_output = sum(1 for ex in spec.examples if ex.output is not None)
        if with_output < need:
            soft.append(f"an activity needs at least {need} worked example(s) with outputs (found {with_output})")
        if spec.side_effects in ("write", "delete"):
            hard.append(f"an activity cannot have '{spec.side_effects}' side effects — use a connector step for that")
        if strict:
            return hard + soft, warnings
        return hard, warnings + soft

    def wants_llm_cases(self, spec: SynthesisSpec) -> bool:
        return True

    def check_determinism(self, spec: SynthesisSpec) -> bool:
        return spec.kind == "pure"

    def boundary_cases(self, spec: SynthesisSpec) -> bool:
        return True

    def extra_forbidden_modules(self, spec: SynthesisSpec) -> tuple[str, ...]:
        mods = ("random", "uuid")
        return mods if spec.kind == "http" else mods + ("requests",)

    def system_prompt(self, spec: SynthesisSpec, plan: TestPlan | None) -> str:
        return prompts.system_prompt(spec, plan)

    def user_prompt(self, spec: SynthesisSpec) -> str:
        return prompts.user_prompt(spec)

    def review_purpose(self, spec: SynthesisSpec, verdict: Verdict | None, plan: TestPlan | None) -> ReviewDecision:
        examples = [c for c in (verdict.cases if verdict else []) if c.origin == "example"]
        if examples and all(c.ok for c in examples) and plan is not None and not plan.weak:
            return ReviewDecision(True, False, "every worked example reproduced exactly")
        return ReviewDecision(False, False, "no worked example was reproduced — needs a human check")

    def runtime_policy(self) -> RuntimePolicy:
        return RuntimePolicy(lenient_inputs=False, validate_output=True, allow_fallback=False)
