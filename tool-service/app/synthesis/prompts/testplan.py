"""G3 test-plan prompt: realistic, schema-valid inputs a real caller would send.

A function that correctly rejects "sample_invoice" proves nothing; realistic
inputs let the plan hold the code to success.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from app.synthesis.prompts import common

if TYPE_CHECKING:  # pragma: no cover
    from app.synthesis.spec import SynthesisSpec

SYSTEM = """You write test inputs for a function, as a real caller would send them.

Return ONLY a JSON object: {"cases": [{"input": {...}, "note": "..."}]}

Write exactly 3 VALID cases:
1. every parameter filled with realistic values;
2. only the required parameters;
3. a realistic edge (a boundary value, an empty optional list, an unusual but legal value).

Every input must satisfy the input schema. Do not add parameters that are not in the schema.
"""


def user(spec: "SynthesisSpec") -> str:
    parts = [
        f"Function: {spec.name}",
        "Purpose:\n" + spec.description,
        "Data source:\n" + (spec.api_details or "No external API. Pure computation over the inputs."),
        "Input schema:\n" + json.dumps(spec.input_schema, indent=2),
        "Output schema:\n" + json.dumps(spec.output_schema or {}, indent=2),
    ]
    industry = common.industry_lines(spec)
    if industry:
        parts.append(
            "Industry rules, thresholds and formats the function follows (make case 3 sit near one of the thresholds):\n"
            + "\n".join(industry)
        )
    return "\n\n".join(parts)
