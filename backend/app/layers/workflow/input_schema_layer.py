"""``InputSchemaLayer``: designs the workflow's run inputs and one coherent, valid example
payload on the large model (route ``input_schema``); ``workflow_inputs.designer`` then
corrects the result deterministically — names, bound types, undeclared references and
example validity.

The model may not invent inputs: the names are the ones the steps reference. Before this
layer existed, inputs were typed from their names, records were bare "object",
referenced inputs went undeclared, and examples failed the run check.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.decision import LONG_TIMEOUT_MS
from app.layers.workflow.base import WorkflowDecisionLayer

logger = logging.getLogger(__name__)

_MAX_FIELDS = 40
_MERGE_KEYS = ("type", "label", "description", "format", "enum", "example", "minimum", "maximum", "items",
               "accept", "multiple", "max_size_mb", "schema", "required")


def planning_catalogue(ctx: PipelineContext) -> List[Dict[str, Any]]:
    inv = ctx.workflow_spec.inventory if isinstance(ctx.workflow_spec.inventory, dict) else {}
    return [a for a in inv.get("activities") or [] if isinstance(a, dict)]


def planning_step_outputs(ctx: PipelineContext) -> Dict[str, Any]:
    return {c.id: list(c.outputs or []) for c in ctx.workflow_spec.capabilities or []}


def finalise_dag_inputs(ctx: PipelineContext, input_schema: Optional[List[Dict[str, Any]]],
                        example_payload: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    from app.workflow_inputs import designer

    dag = ctx.workflow_spec.dag or {}
    return designer.finalise_input_schema(input_schema, dag.get("steps") or [], dag.get("entry_step"),
                                          dag.get("variables") or {}, planning_catalogue(ctx), example_payload,
                                          planning_step_outputs(ctx))


def example_for(definition: Any) -> Dict[str, Any]:
    from app.workflow_inputs import designer

    schema = definition.get("input_schema") if isinstance(definition, dict) else getattr(definition, "input_schema",
                                                                                          None)
    return designer.example_payload_of(schema)


class InputSchemaLayer(WorkflowDecisionLayer):
    name = "input_schema"
    label = "Design the run inputs"
    phase = "input_schema"
    route = "input_schema"
    process_view = "data_flow"
    rewindable = True
    timeout_ms = LONG_TIMEOUT_MS
    status_message = "Designing the workflow's inputs and an example run…"

    def should_run(self, ctx: Any) -> bool:
        dag = getattr(getattr(ctx, "workflow_spec", None), "dag", None) or {}
        return super().should_run(ctx) and bool(dag.get("steps"))

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.prompts_decisions import INPUT_SCHEMA_SYSTEM_PROMPT
        from app.workflow_inputs import designer

        spec = ctx.workflow_spec
        dag = spec.dag
        draft = finalise_dag_inputs(ctx, dag.get("input_schema"))
        dag["input_schema"] = draft
        usage = designer.usage_report(dag.get("steps") or [], draft, planning_catalogue(ctx))
        steps = [{"id": s.get("id"), "type": s.get("type"), "description": s.get("description"),
                  "next_steps": s.get("next_steps")} for s in dag.get("steps") or []]
        user = "\n\n".join([
            f"TODAY: {_dt.date.today().isoformat()}",
            f"GOAL:\n{spec.goal}",
            f"WORKFLOW: {spec.workflow_name or dag.get('name') or ''} — {spec.description or ''}",
            "STEPS:\n" + json.dumps(steps, ensure_ascii=False, default=str)[:12000],
            "INPUTS (draft — names are fixed):\n" + json.dumps(draft[:_MAX_FIELDS], ensure_ascii=False, default=str),
            "WHERE EACH INPUT IS READ:\n" + "\n".join(usage.splitlines()[:_MAX_FIELDS]),
        ])
        return INPUT_SCHEMA_SYSTEM_PROMPT, user

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        dag = ctx.workflow_spec.dag
        draft = [dict(f) for f in dag.get("input_schema") or [] if isinstance(f, dict)]
        props = data.get("properties") if isinstance(data.get("properties"), dict) else {}
        required = set(data.get("required") or []) if isinstance(data.get("required"), list) else None
        for f in draft:
            p = props.get(f.get("name"))
            if not isinstance(p, dict):
                continue  # left out: keeps its draft
            for k in _MERGE_KEYS:
                if k in p and p[k] not in (None, ""):
                    f[k] = p[k]
            if required is not None:
                f["required"] = f.get("name") in required
        example = data.get("example_payload") if isinstance(data.get("example_payload"), dict) else None
        dag["input_schema"] = finalise_dag_inputs(ctx, draft, example)
        reasoning = str(data.get("reasoning") or "")[:1000]
        ctx.workflow_spec.rationale = {**(ctx.workflow_spec.rationale or {}), "input_schema": reasoning}
        self._emit(ctx, reasoning)

    def fallback(self, ctx: PipelineContext) -> None:
        dag = ctx.workflow_spec.dag
        dag["input_schema"] = finalise_dag_inputs(ctx, dag.get("input_schema"))
        self._emit(ctx, "Deterministic pass — the input design decision was unavailable.")

    def _emit(self, ctx: PipelineContext, reasoning: str) -> None:
        schema = ctx.workflow_spec.dag.get("input_schema") or []
        ctx.emit("input_schema", {
            "input_schema": [{k: f.get(k) for k in ("name", "type", "label", "required", "format", "description")}
                             for f in schema],
            "example_payload": example_for(ctx.workflow_spec.dag), "reasoning": reasoning})
        ctx.set_layer_summary(self.name, f"{len(schema)} input(s).")
