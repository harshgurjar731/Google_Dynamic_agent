"""The agent-tool profile: code an LLM agent calls.

It needs readable parameter descriptions, tolerance for loose values, and
output the agent can answer from. An agent tool's outputs may legitimately vary
(live data, wording), so examples pin shape and success, not exact values.
"""
from __future__ import annotations

from app.config import settings
from app.synthesis.profiles.base import CodeProfile, RuntimePolicy
from app.synthesis.prompts import tool as prompts
from app.synthesis.spec import SynthesisSpec
from app.synthesis.testplan import TestPlan


class ToolProfile(CodeProfile):
    purpose = "tool"

    def validate_purpose(self, spec: SynthesisSpec, strict: bool) -> tuple[list[str], list[str]]:
        missing = [n for n, d in spec.properties.items() if not (isinstance(d, dict) and d.get("description"))]
        warnings = [f"parameters without a description: {', '.join(missing)}"] if missing else []
        return [], warnings

    def wants_llm_cases(self, spec: SynthesisSpec) -> bool:
        return len(spec.examples) < 2

    def compare_example_outputs(self, spec: SynthesisSpec) -> bool:
        return False

    def system_prompt(self, spec: SynthesisSpec, plan: TestPlan | None) -> str:
        return prompts.system_prompt(spec, plan)

    def user_prompt(self, spec: SynthesisSpec) -> str:
        return prompts.user_prompt(spec)

    def runtime_policy(self) -> RuntimePolicy:
        # TOOL_RUNTIME_FALLBACK is read live (Settings page changes apply at once).
        return RuntimePolicy(lenient_inputs=True, validate_output=True,
                             allow_fallback=bool(settings.TOOL_RUNTIME_FALLBACK))
