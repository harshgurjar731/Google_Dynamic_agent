"""G7 oracle: an independent reference implementation.

Written from the specification alone, never shown the candidate, and executed
to settle a code-versus-example disagreement. It computes rather than recalls:
asking the model for the value repeated the author's own arithmetic slip
(8884.87 for 8884.88 on an EMI example), while two independently written
programs agreeing is evidence.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from app.synthesis import policy
from app.synthesis.prompts import common

if TYPE_CHECKING:  # pragma: no cover
    from app.synthesis.spec import SynthesisSpec

SYSTEM = """You write a reference implementation used to check worked examples.

Return ONLY a Python module (no fences, no prose) whose function
`def run(**kwargs) -> dict` returns {"status": "success", "data": <result>, "source": "reference"}.

Rules:
- Follow the specification literally, including the method notes on the examples.
- Compute every value from the inputs. Never hardcode an answer.
- Assume the inputs are valid; no validation or error handling is needed.
- Use the Python standard library only.
"""


def user(spec: "SynthesisSpec") -> str:
    notes = [f"- example {i}: {ex.note}" for i, ex in enumerate(spec.examples, 1) if ex.note]
    parts = [
        f"Function name: {spec.name}",
        "Specification:\n" + spec.description,
        "Input schema:\n" + json.dumps(spec.input_schema, indent=2),
        "Output schema (the shape of data):\n" + json.dumps(spec.output_schema or {}, indent=2),
    ]
    if notes:
        parts.append("Method notes from the examples:\n" + "\n".join(notes))
    industry = common.industry_lines(spec)
    if industry:
        parts.append("Industry rules and formulas to apply:\n" + "\n".join(industry))
    parts.append("Allowed imports (standard library): " + ", ".join(policy.ALLOWED_STDLIB))
    return "\n\n".join(parts)
