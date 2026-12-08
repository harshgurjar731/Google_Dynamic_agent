"""``WorkflowGuardrailLayer``: reviews the assembled workflow's safety as a whole path —
input and output gates, missing gates, data exposure from entry to write-capable
connectors, and per-step policies. It reports and annotates; it never rewrites the graph.

Exposure is a property of the whole path: every step on it can look harmless alone.
Inserting steps here would invalidate the wiring the data-flow layer just did, so missing
gates are reported for a person to act on. ``max_total_steps`` is capped at the engine's
50. A failed review is recorded as ``reviewed: False`` — omitting it would read as
"reviewed and clean".
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Tuple

from app.core.context import PipelineContext
from app.core.decision import LONG_TIMEOUT_MS
from app.layers.workflow.base import WorkflowDecisionLayer

logger = logging.getLogger(__name__)

_VALID_PII = {"allow", "redact", "refuse"}
_ENGINE_MAX_STEPS = 50


def _str_list(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    return [str(v) for v in value or [] if v is not None and str(v).strip()]


def _reachable_connectors(spec: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for cid, rec in (spec.provisioned_agents or {}).items():
        for c in rec.get("connectors") or []:
            conn = c if isinstance(c, str) else (c.get("connector_id") or c.get("id"))
            if conn:
                out.append({"connector_id": conn, "via_agent": rec.get("agent_name"), "at_step": cid})
    for s in (spec.dag or {}).get("steps") or []:
        if s.get("type") == "connector":
            cfg = s.get("config") or {}
            out.append({"connector_id": cfg.get("connector_id") or cfg.get("connector_name"), "via_agent": None,
                        "at_step": s.get("id")})
    return out


class WorkflowGuardrailLayer(WorkflowDecisionLayer):
    name = "workflow_guardrail"
    label = "Review workflow safety"
    phase = "workflow_guardrail"
    process_view = "guardrail"
    rewindable = True
    timeout_ms = LONG_TIMEOUT_MS
    status_message = "Reviewing workflow safety…"

    def should_run(self, ctx: Any) -> bool:
        dag = getattr(getattr(ctx, "workflow_spec", None), "dag", None) or {}
        return super().should_run(ctx) and bool(dag.get("steps"))

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.prompts_decisions import WORKFLOW_GUARDRAIL_SYSTEM_PROMPT, WORKFLOW_GUARDRAIL_USER_PROMPT

        spec = ctx.workflow_spec
        agents = [{"step": cid, "agent_name": r.get("agent_name"), "description": r.get("description"),
                   "tools": r.get("tools"), "connectors": r.get("connectors"), "guardrails": r.get("guardrails")}
                  for cid, r in (spec.provisioned_agents or {}).items()]
        reach = _reachable_connectors(spec)
        return WORKFLOW_GUARDRAIL_SYSTEM_PROMPT, WORKFLOW_GUARDRAIL_USER_PROMPT.format(
            goal=spec.goal, dag=json.dumps(spec.dag, ensure_ascii=False, default=str)[:24000],
            agents=json.dumps(agents, ensure_ascii=False, default=str)[:8000],
            connector_detail=json.dumps(reach, ensure_ascii=False) if reach
            else "None — this workflow reaches no external systems.")

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        spec = ctx.workflow_spec
        steps = {s.get("id"): s for s in (spec.dag or {}).get("steps") or []}
        ins, outs = _str_list(data.get("input_gates")), _str_list(data.get("output_gates"))
        policies: Dict[str, Dict[str, Any]] = {}
        for p in data.get("step_policies") or []:
            if not isinstance(p, dict) or p.get("step_id") not in steps:
                continue
            pol = {k: p[k] for k in ("max_retries", "on_failure", "requires_review") if k in p}
            if pol.get("on_failure") not in (None, "halt", "skip", "fallback"):
                pol.pop("on_failure")
            policies[p["step_id"]] = pol
        wp = data.get("workflow_policy") if isinstance(data.get("workflow_policy"), dict) else {}
        try:
            max_steps = max(1, min(_ENGINE_MAX_STEPS, int(wp.get("max_total_steps") or _ENGINE_MAX_STEPS)))
        except (TypeError, ValueError):
            max_steps = _ENGINE_MAX_STEPS
        review = {
            "reviewed": True,
            "has_input_gate": bool(ins), "input_gate_step": ins[0] if ins else None,
            "has_output_gate": bool(outs), "output_gate_step": outs[0] if outs else None,
            "missing_gates": [g for g in data.get("missing_gates") or [] if isinstance(g, (dict, str))],
            "data_exposure": [e for e in data.get("data_exposure") or [] if isinstance(e, (dict, str))],
            "step_policies": policies,
            "workflow_policy": {"pii_policy": wp.get("pii_policy") if wp.get("pii_policy") in _VALID_PII else "redact",
                                "max_total_steps": max_steps, "halt_on": _str_list(wp.get("halt_on")),
                                "audit": wp.get("audit") if isinstance(wp.get("audit"), (bool, list)) else True},
            "reasoning": str(data.get("reasoning") or "")[:1500],
        }
        spec.guardrails = review
        for sid, pol in policies.items():
            steps[sid].setdefault("config", {})["guardrail_policy"] = pol
        ctx.emit("workflow_guardrails", review)
        ctx.set_layer_summary(self.name, f"{len(review['missing_gates'])} missing gate(s), "
                                         f"{len(review['data_exposure'])} exposure(s) noted.")

    def fallback(self, ctx: PipelineContext) -> None:
        review = {"reviewed": False, "reasoning": "The workflow safety review could not be completed."}
        ctx.workflow_spec.guardrails = review
        ctx.emit("workflow_guardrails", review)
