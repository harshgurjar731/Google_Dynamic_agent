"""``DataFlowLayer``: fills in the content of a fixed graph — each agent's query template,
each tool's arguments, each condition's expression, and the input schema — then enforces
the data contract, re-applies bindings from the topology, enriches the templates, and
records contract issues for validation.

Bindings are re-applied from the topology, so the model cannot swap which agent runs a
step. The query templates are the highest-leverage text in the planner: a bare variable
reference wastes the agent's instructions. A silent fallback once produced workflows that
validated and then failed on their first run, hence the retry and the unwired issues
recorded as errors.
"""
from __future__ import annotations

import copy
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.decision import LONG_TIMEOUT_MS
from app.core.layer import NextFn
from app.layers.workflow.base import WorkflowDecisionLayer
from app.layers.workflow.topology_layer import BINDING_KEYS

logger = logging.getLogger(__name__)

_PIN_KEYS = ("tool_version", "code_requirement")
_FALLBACK_KEY = "dataflow_fell_back"
_CONTENT_KEYS = ("query_template", "arguments", "expression", "transform_code")


async def _noop(ctx: PipelineContext) -> PipelineContext:
    return ctx


def _fields_from_schema(schema: Any) -> List[Dict[str, Any]]:
    """JSON Schema properties (or an already-listed schema) → the run-form field list."""
    if isinstance(schema, list):
        return [dict(f) for f in schema if isinstance(f, dict) and f.get("name")]
    if not isinstance(schema, dict):
        return []
    required = set(schema.get("required") or [])
    out = []
    for name, prop in (schema.get("properties") or {}).items():
        prop = prop if isinstance(prop, dict) else {}
        field = {"name": name, "type": prop.get("type") or "string", "required": name in required,
                 "label": prop.get("label") or name.replace("_", " ").capitalize(),
                 "description": prop.get("description") or ""}
        for k in ("format", "enum", "example", "minimum", "maximum", "items", "accept", "multiple", "max_size_mb"):
            if k in prop:
                field[k] = prop[k]
        if prop.get("type") in ("object", "array") and (prop.get("properties") or prop.get("items")):
            field["schema"] = prop
        out.append(field)
    return out


def _activities_map(spec: Any) -> Dict[str, Dict[str, Any]]:
    inv = spec.inventory if isinstance(spec.inventory, dict) else {}
    out: Dict[str, Dict[str, Any]] = {}
    for a in inv.get("activities") or []:
        if isinstance(a, dict) and a.get("name"):
            out[a["name"]] = {**a, "input": a.get("parameters") or a.get("input"),
                              "output": a.get("output_schema") or a.get("output")}
    return out


def _upstream(steps: List[Dict[str, Any]], sid: str) -> List[Dict[str, Any]]:
    """Steps that run immediately before ``sid`` (as predecessors or group siblings' predecessors)."""
    groups: Dict[str, List[str]] = {}
    for s in steps:
        if s.get("parallel_group"):
            groups.setdefault(s["parallel_group"], []).append(s["id"])
    out = []
    for s in steps:
        nxt = set(s.get("next_steps") or [])
        cfg = s.get("config") or {}
        nxt |= {x for x in (cfg.get("true_step"), cfg.get("false_step")) if x}
        target_group = next((g for g, ids in groups.items() if sid in ids), None)
        if sid in nxt or (target_group and nxt & set(groups[target_group])):
            out.append(s)
    return out


class DataFlowLayer(WorkflowDecisionLayer):
    name = "data_flow"
    label = "Wire the data"
    phase = "data_flow"
    process_view = "data_flow"
    uses_prerequisites = True
    rewindable = True
    max_repairs = 2
    timeout_ms = LONG_TIMEOUT_MS
    temperature = 0.2
    status_message = "Wiring the data through the workflow…"

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        ctx.metadata.pop(_FALLBACK_KEY, None)
        await super().process(ctx, _noop)
        if ctx.metadata.pop(_FALLBACK_KEY, None):
            ctx.emit("status", {"message": "Wiring the data failed once — trying again…"})
            await super().process(ctx, _noop)
        return await next(ctx)

    # ------------------------------------------------------------------ prompt
    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.layers.workflow import data_contract_layer as dc
        from app.prompts_decisions import DATA_FLOW_SYSTEM_PROMPT, DATA_FLOW_USER_PROMPT

        spec = ctx.workflow_spec
        topo = spec.topology or {}
        agents = [{"step": cid, "agent_name": r.get("agent_name"), "description": r.get("description"),
                   "output_contract": r.get("output_contract"),
                   "output_contract_detail": r.get("output_contract_detail")}
                  for cid, r in (spec.provisioned_agents or {}).items()]
        acts = []
        for name, a in _activities_map(spec).items():
            acts.append({"name": name, "description": a.get("description"), "parameters": a.get("input"),
                         "output_schema": a.get("output")})
        reqs = ctx.metadata.get("activity_requirements") or {}
        for cid, req in reqs.items():
            if isinstance(req, dict) and not any(x["name"] == req.get("name") for x in acts):
                acts.append({"name": req.get("name"), "description": req.get("description"),
                             "parameters": req.get("input_schema"), "output_schema": req.get("output_schema")})
        user = DATA_FLOW_USER_PROMPT.format(
            goal=spec.goal, topology=json.dumps(topo, ensure_ascii=False, default=str)[:20000],
            agents=json.dumps(agents, ensure_ascii=False, default=str)[:12000],
            activities=json.dumps(acts, ensure_ascii=False, default=str)[:16000],
            wiring=dc.wiring_block(spec))
        return DATA_FLOW_SYSTEM_PROMPT, user

    # ------------------------------------------------------------------ apply
    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        spec = ctx.workflow_spec
        topo = spec.topology or {}
        given = {str(s.get("id")): s for s in data.get("steps") or [] if isinstance(s, dict)}
        steps = []
        for t in topo.get("steps") or []:
            m = given.get(t["id"]) or {}
            config = {k: copy.deepcopy(m[k]) for k in _CONTENT_KEYS if m.get(k) not in (None, "", {})}
            if isinstance(m.get("config"), dict):
                config.update({k: v for k, v in m["config"].items() if k not in BINDING_KEYS + _PIN_KEYS})
            steps.append(self._merged(ctx, t, config))
        self._finish(ctx, steps, data.get("input_schema"), str(data.get("reasoning") or ""), unwired=[])

    def _merged(self, ctx: PipelineContext, t: Dict[str, Any], config: Dict[str, Any]) -> Dict[str, Any]:
        spec = ctx.workflow_spec
        tcfg = t.get("config") or {}
        base = {k: copy.deepcopy(v) for k, v in tcfg.items() if k not in _CONTENT_KEYS}
        base.update({k: v for k, v in config.items() if k not in base or k in _CONTENT_KEYS})
        config = base
        for k in BINDING_KEYS + _PIN_KEYS:
            if k in tcfg:
                config[k] = copy.deepcopy(tcfg[k])
        if tcfg.get("oversight"):  # reviews and gates placed by OversightPlacementLayer keep their content
            for k in _CONTENT_KEYS:
                if k in tcfg:
                    config[k] = copy.deepcopy(tcfg[k])
        step = {"id": t["id"], "type": t["type"], "description": t.get("description") or "",
                "next_steps": list(t.get("next_steps") or []), "parallel_group": t.get("parallel_group"),
                "config": config}
        record = (spec.provisioned_agents or {}).get(t["id"]) or {}
        if record.get("tier"):
            step["tier"] = record["tier"]
        return step

    def _finish(self, ctx: PipelineContext, steps: List[Dict[str, Any]], input_schema: Any, reasoning: str,
                unwired: List[Dict[str, Any]]) -> None:
        from app.workflow_inputs.schema import normalise_input_schema

        spec = ctx.workflow_spec
        topo = spec.topology or {}
        entry = topo.get("entry_step") or (steps[0]["id"] if steps else None)
        for s in steps:
            if s["type"] == "agent" and not (s["config"].get("query_template") or "").strip():
                s["config"]["query_template"] = self._compose_template(ctx, steps, s, entry)
        fields = _fields_from_schema(input_schema)
        self._apply_contract(ctx, steps, fields)
        self._enrich_templates(ctx, steps, fields, before_schema=True)
        fields = normalise_input_schema(fields, steps, entry)
        self._enrich_templates(ctx, steps, fields, before_schema=False)
        spec.dag = {"name": topo.get("name") or spec.workflow_name, "description": topo.get("description")
                    or spec.description, "entry_step": entry, "steps": steps, "input_schema": fields,
                    "variables": {}}
        self._check_contracts(ctx, unwired)
        ctx.emit("data_flow", {"input_schema": fields,
                               "steps": [{"id": s["id"], "type": s["type"], "config_keys": sorted(s["config"])}
                                         for s in steps], "reasoning": reasoning[:1000]})
        ctx.set_layer_summary(self.name, f"{len(steps)} steps wired, {len(fields)} run input(s).")

    def postconditions(self, ctx: PipelineContext) -> List[str]:
        return [i["message"] for i in ctx.metadata.get("contract_issues") or []
                if isinstance(i, dict) and i.get("severity") == "error"]

    # ------------------------------------------------------------------ helpers
    def _compose_template(self, ctx: PipelineContext, steps: List[Dict[str, Any]], step: Dict[str, Any],
                          entry: Optional[str]) -> str:
        caps = {c.id: c for c in ctx.workflow_spec.capabilities or []}
        cap = caps.get(step["id"])
        purpose = (cap.purpose if cap else "") or step.get("description") or ""
        ups = _upstream(steps, step["id"])
        if step["id"] == entry or not ups:
            body = "The workflow was started with:\n{{workflow_input}}"
        else:
            parts = []
            for u in ups:
                name = caps[u["id"]].name if u["id"] in caps else u["id"]
                parts.append(f"{name}:\n{{{{step_{u['id']}_output}}}}")
            body = "You have been given the following from the preceding steps:\n\n" + "\n\n".join(parts)
        return f"{purpose}\n\n{body}\n\nProduce your result as described in your instructions.".strip()

    def _compose_arguments(self, ctx: PipelineContext, steps: List[Dict[str, Any]], step: Dict[str, Any],
                           params: Dict[str, Any], fields: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[str]]:
        props = (params or {}).get("properties") or {}
        required = list((params or {}).get("required") or [])
        names = {f["name"] for f in fields}
        args: Dict[str, Any] = {}
        ups = _upstream(steps, step["id"])
        outs = ctx.metadata.get("output_contracts") or {}
        for p in props:
            if p in names:
                args[p] = "{{" + p + "}}"
                continue
            for u in ups:
                schema = (outs.get(u["id"]) or {}).get("output_schema") or {}
                if p in (schema.get("properties") or {}):
                    args[p] = "{{step_" + u["id"] + "_output." + p + "}}"
                    break
        return args, [r for r in required if r not in args]

    def fallback(self, ctx: PipelineContext) -> None:
        spec = ctx.workflow_spec
        ctx.metadata[_FALLBACK_KEY] = True
        topo = spec.topology or {}
        steps = [self._merged(ctx, t, {}) for t in topo.get("steps") or []]
        fields: List[Dict[str, Any]] = [{"name": "workflow_input", "type": "string", "required": True,
                                         "label": "Workflow input", "description": "What the workflow works on."}]
        acts = _activities_map(spec)
        reqs = ctx.metadata.get("activity_requirements") or {}
        unwired: List[Dict[str, Any]] = []
        for s in steps:
            if s["type"] == "tool":
                name = s["config"].get("tool_name")
                params = (acts.get(name) or {}).get("input") or (reqs.get(s["id"]) or {}).get("input_schema") or {}
                args, missing = self._compose_arguments(ctx, steps, s, params, fields)
                s["config"]["arguments"] = args
                if missing:
                    unwired.append({"severity": "error", "code": "dataflow.unwired", "step_id": s["id"],
                                    "message": f"Step '{s['id']}' could not be wired automatically: no earlier step "
                                               f"or input provides {', '.join(missing)}."})
            elif s["type"] == "connector" and not s["config"].get("arguments"):
                unwired.append({"severity": "error", "code": "dataflow.unwired", "step_id": s["id"],
                                "message": f"Step '{s['id']}' could not be wired automatically: its connector "
                                           f"arguments are unknown."})
        self._finish(ctx, steps, fields, "Composed locally — the data-flow decision failed twice; the templates "
                                         "and arguments were composed from the plan.", unwired=unwired)

    def _apply_contract(self, ctx: PipelineContext, steps: List[Dict[str, Any]],
                        fields: List[Dict[str, Any]]) -> None:
        from app.layers.workflow import data_contract_layer as dc

        spec = ctx.workflow_spec
        c = dc.contract_of(spec)
        if not c:
            return
        bindings = {b.get("capability_id"): b for b in c.get("bindings") or [] if isinstance(b, dict)}
        acts = _activities_map(spec)
        reqs = ctx.metadata.get("activity_requirements") or {}
        for s in steps:
            b = bindings.get(s["id"])
            if not b:
                continue
            consumed = list(b.get("consumes") or [])
            if s["type"] == "tool":
                name = s["config"].get("tool_name")
                params = ((acts.get(name) or {}).get("input") or (reqs.get(s["id"]) or {}).get("input_schema")
                          or {}).get("properties") or {}
                args = s["config"].setdefault("arguments", {})
                if not isinstance(args, dict):
                    args = s["config"]["arguments"] = {}
                for rec in consumed:
                    if not params or rec in params:
                        args[rec] = dc.record_ref(spec, rec)
            elif s["type"] == "agent":
                out = dc.output_schema_for(spec, s["id"])
                if out:
                    s["config"]["output_schema"] = out
                s["config"]["input_records"] = {rec: dc.record_ref(spec, rec) for rec in consumed}
        names = {f["name"] for f in fields}
        for f in dc.run_input_fields(spec):
            if f["name"] not in names:
                fields.append(f)
                names.add(f["name"])

    def _enrich_templates(self, ctx: PipelineContext, steps: List[Dict[str, Any]], fields: List[Dict[str, Any]],
                          before_schema: bool) -> None:
        from app.layers.workflow import template_context

        spec = ctx.workflow_spec
        acts = _activities_map(spec)
        if before_schema:
            notes = template_context.ensure_capability_inputs(steps, spec.capabilities or [], fields, acts)
            ctx.metadata["dataflow_notes"] = notes or []
        else:
            template_context.add_value_legend(steps, spec.provisioned_agents or {}, acts, fields)

    def _check_contracts(self, ctx: PipelineContext, unwired: List[Dict[str, Any]]) -> None:
        from app.layers.codegen.contracts import check_output_references
        from app.layers.workflow import data_contract_layer as dc
        from app.services.workflow_engine.argument_shapes import check_argument_shapes

        spec = ctx.workflow_spec
        dag = spec.dag or {}
        acts = _activities_map(spec)
        schemas: Dict[str, Dict[str, Any]] = {}
        for s in dag.get("steps") or []:
            cfg = s.get("config") or {}
            if s["type"] == "tool":
                out = (acts.get(cfg.get("tool_name")) or {}).get("output") or \
                    (cfg.get("code_requirement") or {}).get("output_schema")
                if isinstance(out, dict):
                    schemas[s["id"]] = out
        issues: List[Dict[str, Any]] = []
        try:
            issues += check_output_references(dag, schemas)
        except Exception as exc:  # noqa: BLE001
            logger.info("output reference check failed: %s", exc)
        try:
            typed = [f["name"] for f in dc.run_input_fields(spec)]
            issues += check_argument_shapes(dag, acts, typed_inputs=typed)
        except Exception as exc:  # noqa: BLE001
            logger.info("argument shape check failed: %s", exc)
        issues += unwired
        issues += [n for n in ctx.metadata.get("dataflow_notes") or [] if isinstance(n, dict)]
        ctx.metadata["contract_issues"] = issues
