"""Codegen prompts for workflow activities: deterministic steps whose `data`
must match the output schema exactly."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.synthesis.prompts import common

if TYPE_CHECKING:  # pragma: no cover
    from app.synthesis.spec import SynthesisSpec
    from app.synthesis.testplan import TestPlan

_AUDIENCE = common.section(
    "WHO CALLS THIS",
    """
A workflow engine calls this activity, and later steps read the fields of
`data` by name. So `data` must match the output schema EXACTLY: the same keys,
the same types, nothing renamed, nothing missing.

The activity must be deterministic: the same input always gives the same
output. No randomness, no current time unless it is an input, no side effects,
no file or network I/O unless the data source says so.

Inputs come from upstream steps. Normalise unambiguous representations at every
level of nesting — JSON strings that hold objects or lists, numbers written as
text ("1,250.50"), "true"/"false" — then validate strictly and return a
validation_error for anything still wrong.

Reproduce the worked examples exactly, including rounding: money is
round(x, 2) unless the specification says otherwise.
""",
)


def system_prompt(spec: "SynthesisSpec", plan: "TestPlan | None" = None) -> str:
    parts = [
        "You write a workflow activity for an orchestration platform: one Python "
        "module that the platform imports and calls as run(**kwargs).\n",
        common.PRIME_DIRECTIVE,
        common.user_instructions(spec),
        _AUDIENCE,
        common.describe_plan(plan),
        common.FILE_STRUCTURE,
        common.ENVELOPE,
        common.VALIDATION,
        common.ROBUSTNESS,
    ]
    if spec.kind == "http":
        parts.append(common.HTTP_RULES)
    parts.append(common.imports_section())
    return "\n".join(p for p in parts if p)


def user_prompt(spec: "SynthesisSpec") -> str:
    return (
        "Implement this workflow activity as a Python module with `def run(**kwargs) -> dict`.\n\n"
        + common.spec_block(spec)
        + "\n"
        + common.OUTPUT_ONLY
    )
