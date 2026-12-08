"""G3 Test planning: decide what the code will be held to before it exists.

Model-written inputs are held to success only if they pass the input schema.
"""
from __future__ import annotations

from typing import Any

from app import llm
from app.synthesis.layers.base import Layer, Next, SynthesisContext
from app.synthesis.prompts import testplan as tp_prompt
from app.synthesis.testplan import validate_input

MAX_LLM_CASES = 3


class TestPlanLayer(Layer):
    __test__ = False
    name = "testplan"
    label = "Plan the tests"

    def process(self, ctx: SynthesisContext, next: Next) -> None:  # noqa: A002
        llm_inputs: list[dict[str, Any]] = []
        if ctx.profile.wants_llm_cases(ctx.spec) and ctx.spec.properties:
            llm_inputs = self._realistic_inputs(ctx)
        ctx.plan = ctx.profile.build_test_plan(ctx.spec, llm_inputs)
        if ctx.plan.weak:
            w = ("no input is known to be valid, so the tests can only show the code does not crash "
                 "— add worked examples to the spec")
            ctx.warnings.append(w)
            ctx.emit("warning", w)
        counts: dict[str, int] = {}
        for c in ctx.plan.cases:
            counts[c.expect] = counts.get(c.expect, 0) + 1
        ctx.emit("testplan", f"{len(ctx.plan.cases)} test case(s)", {"counts": counts})
        next(ctx)

    def _realistic_inputs(self, ctx: SynthesisContext) -> list[dict[str, Any]]:
        messages = [
            {"role": "system", "content": tp_prompt.SYSTEM},
            {"role": "user", "content": tp_prompt.user(ctx.spec)},
        ]
        try:
            obj, _model = llm.complete_json("testplan", messages)
        except Exception as e:  # noqa: BLE001 — degrade to schema samples
            w = f"realistic test inputs unavailable ({e}); using schema samples only"
            ctx.warnings.append(w)
            ctx.emit("warning", w)
            return []
        cases = obj.get("cases") if isinstance(obj, dict) else obj
        props = ctx.spec.properties
        out: list[dict[str, Any]] = []
        for case in cases or []:
            inp = case.get("input") if isinstance(case, dict) else None
            if not isinstance(inp, dict):
                continue
            inp = {k: v for k, v in inp.items() if k in props}
            if validate_input(ctx.spec.input_schema, inp) is not None:
                ctx.emit("testplan", "dropped a generated input that breaks the schema")
                continue
            out.append(inp)
            if len(out) >= MAX_LLM_CASES:
                break
        return out
