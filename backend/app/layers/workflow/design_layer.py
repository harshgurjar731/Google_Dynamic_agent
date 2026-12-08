"""``AgentDesignLayer``: designs every new workflow agent in its own completion, against
the capability's contract with its neighbours (what upstream produces, what downstream
expects). The result is an ``AgentSpec`` per capability: identity, model, tools,
connectors, libraries, instructions and guardrails.

In a pipeline an agent is defined by its contract with its neighbours; a whole-workflow
prompt never states that contract for any one agent. ``personal_data`` is judged from what
the agent is handed under the data contract.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, Iterable, List, Optional

from app.core.context import PipelineContext
from app.core.decision import LONG_TIMEOUT_MS, decide, parse_json
from app.core.layer import NextFn
from app.core.specs import AgentSpec, GuardrailSpec
from app.core.stages import emit_sublayer
from app.layers.workflow.base import WorkflowStepLayer

logger = logging.getLogger(__name__)

_VALID_TIERS = ("foundation", "domain", "use_case")
_MIN_INSTRUCTION_CHARS = 200


def _kept(selected: Any, valid: Iterable[str]) -> List[str]:
    allowed = set(valid or [])
    out: List[str] = []
    for s in selected if isinstance(selected, list) else []:
        key = s if isinstance(s, str) else (s.get("id") or s.get("connector_id") if isinstance(s, dict) else None)
        if key and key in allowed and key not in out:
            out.append(key)
    return out


def _str_list(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    return [str(v) for v in value or [] if str(v or "").strip()]


def _output_contract(cap: Any) -> str:
    outs = _str_list(cap.outputs)
    return ", ".join(outs) if outs else "a JSON object summarising the result of this step"


def _compose_instructions(cap: Any, data: Optional[Dict[str, Any]] = None) -> str:
    data = data or {}
    inputs = ", ".join(_str_list(cap.inputs)) or "the data handed to this step"
    outputs = _output_contract(cap)
    fields = _str_list(cap.outputs)
    out_example = "{" + ", ".join(f'"{f}": ...' for f in fields) + "}" if fields else '{"result": ...}'
    extra = str(data.get("agent_instructions") or "").strip()
    parts = [
        f"ROLE\nYou are the {cap.name} agent in an automated workflow. {cap.purpose}",
        f"TASK\nRead {inputs}. Carry out this step: {cap.purpose} Produce {outputs}.",
        "REASONING APPROACH\n1. Read every input field before deciding anything.\n2. Work through the task step by "
        "step, checking each conclusion against the inputs.\n3. Use your tools only where a fact or a calculation is "
        "needed; never estimate a figure you can compute.\n4. Check the result against the output format before "
        "returning it.",
        f"OUTPUT FORMAT\nReturn only a JSON object with exactly these fields: {out_example}. The next step reads these "
        f"fields by name; never rename or omit one.",
        "CONSTRAINTS\n- Use only the data you are given and what your tools return.\n- Never invent values, sources "
        "or identifiers.\n- Keep explanations short and factual.",
        "FALLBACK\nIf an input is missing or unusable, still return the JSON object: set the affected fields to "
        "null and explain what was missing in a short `notes` field.",
    ]
    if extra:
        parts.append("ADDITIONAL GUIDANCE\n" + extra)
    return "\n\n".join(parts)


def _minimal_spec(cap: Any) -> AgentSpec:
    from app.config import settings

    return AgentSpec(agent_name=f"{cap.id}_agent", description=(cap.purpose or cap.name or "")[:500],
                     tier=cap.tier if cap.tier in _VALID_TIERS else "domain", tools=[], connectors=[],
                     document_library_ids=[], model=settings.DEFAULT_AGENT_MODEL, temperature=0.3,
                     guardrails=GuardrailSpec(), agent_instructions=_compose_instructions(cap),
                     rationale={"design": "Design call unavailable — composed from the capability."})


class AgentDesignLayer(WorkflowStepLayer):
    name = "agent_design"
    label = "Design each new agent"
    detail = "Design every new agent against what its neighbours produce and expect."

    def _targets(self, ctx: PipelineContext) -> List[Any]:
        return [c for c in ctx.workflow_spec.capabilities or [] if c.kind == "agent" and not c.reuse_agent_id]

    def _prompt(self, ctx: PipelineContext, cap: Any) -> str:
        from app.build_prereqs import guidance as prerequisites
        from app.knowledge import industry_pipeline, pipeline as knowledge_pipeline
        from app.layers.agent import archetype
        from app.layers.workflow import data_contract_layer as dc
        from app.prompts_decisions import AGENT_DESIGN_USER_PROMPT
        from app.process import pipeline as process_pipeline

        spec = ctx.workflow_spec
        inv = spec.inventory if isinstance(spec.inventory, dict) else {}
        by_id = {c.id: c for c in spec.capabilities or []}
        upstream = [{"id": d, "name": by_id[d].name, "kind": by_id[d].kind, "outputs": by_id[d].outputs}
                    for d in cap.depends_on or [] if d in by_id]
        downstream = [{"id": c.id, "name": c.name, "kind": c.kind, "inputs": c.inputs}
                      for c in spec.capabilities or [] if cap.id in (c.depends_on or [])]
        capability = {"id": cap.id, "name": cap.name, "purpose": cap.purpose, "tier": cap.tier, "inputs": cap.inputs,
                      "outputs": cap.outputs, "agent_needs_tools": cap.agent_needs_tools,
                      "why_agent": cap.mode_rationale}
        user = AGENT_DESIGN_USER_PROMPT.format(
            goal=spec.goal,
            capability=json.dumps(capability, ensure_ascii=False, default=str),
            upstream=json.dumps(upstream, ensure_ascii=False, default=str) if upstream else "Nothing — this is an entry step.",
            downstream=json.dumps(downstream, ensure_ascii=False, default=str) if downstream
            else "Nothing — this is a terminal step.",
            tools=(inv.get("tool_descriptions") or "(none)") + "\nIds: " + ", ".join(inv.get("tool_keys") or []),
            connectors=(inv.get("connector_descriptions") or "(none)") + "\nIds: "
            + ", ".join(inv.get("connector_ids") or []),
            libraries=(inv.get("library_descriptions") or "(none)") + "\nIds: " + ", ".join(inv.get("library_ids") or []),
        )
        focus = f"{cap.name} {cap.purpose}"
        stage = getattr(cap, "process_stage", None)
        user += process_pipeline.block(ctx, "agent_design", focus=stage or focus,
                                       extra_instruction="Write the controls and exceptions that apply into "
                                                         "agent_instructions.")
        user += knowledge_pipeline.block(ctx, "agent_design", focus=focus)
        user += industry_pipeline.block(ctx, "design", focus=focus)
        user += archetype.design_block(cap)
        user += prerequisites.block(ctx, cap.id)
        user += dc.design_block(spec, cap)
        return user

    async def _design_one(self, ctx: PipelineContext, cap: Any) -> Optional[Dict[str, Any]]:
        from app.config import settings
        from app.prompts_decisions import AGENT_DESIGN_SYSTEM_PROMPT
        from app.safety import apply as safety

        emit_sublayer(ctx, self.name, f"design:{cap.id}", "active", label=f"Design {cap.name}")
        system = safety.apply(AGENT_DESIGN_SYSTEM_PROMPT, "workflow_agent_design")
        raw = await decide(ctx.client, settings.ORCHESTRATOR_MODEL, system, self._prompt(ctx, cap),
                           phase="workflow_agent_design", timeout_ms=LONG_TIMEOUT_MS, temperature=0.2)
        data = parse_json(raw)
        return data if isinstance(data, dict) else None

    def _record_refs(self, ctx: PipelineContext, cap: Any, data: Dict[str, Any]) -> None:
        from app.knowledge import industry_pipeline, pipeline as knowledge_pipeline
        from app.process import pipeline as process_pipeline

        for mod in (process_pipeline, knowledge_pipeline, industry_pipeline):
            try:
                mod.record_refs(ctx, self.name, data, target=cap.id)
            except Exception:  # noqa: BLE001
                pass

    def _build(self, ctx: PipelineContext, cap: Any, data: Optional[Dict[str, Any]]) -> AgentSpec:
        from app.build_prereqs import apply as prereq_apply
        from app.config import resolve_agent_model
        from app.layers.agent.guardrail_layer import handles_personal_data, parse_guardrails
        from app.layers.workflow import data_contract_layer as dc
        from app.services import tool_registry

        spec = ctx.workflow_spec
        if not data:
            agent = _minimal_spec(cap)
        else:
            self._record_refs(ctx, cap, data)
            inv = spec.inventory if isinstance(spec.inventory, dict) else {}
            try:
                temperature = max(0.0, min(1.0, float(data.get("temperature", 0.3))))
            except (TypeError, ValueError):
                temperature = 0.3
            tier = data.get("tier") if data.get("tier") in _VALID_TIERS else (
                cap.tier if cap.tier in _VALID_TIERS else "domain")
            instructions = str(data.get("agent_instructions") or "")
            if len(instructions.strip()) < _MIN_INSTRUCTION_CHARS:
                instructions = _compose_instructions(cap, data)
            requested = None
            lib = data.get("create_library")
            if isinstance(lib, dict) and str(lib.get("name") or "").strip():
                requested = {"name": str(lib["name"])[:100], "description": str(lib.get("description") or "")[:500]}
            contract_text = dc.design_block(spec, cap)
            personal = handles_personal_data(" ".join([cap.name or "", cap.purpose or "", spec.goal or "",
                                                       " ".join(_str_list(cap.inputs)), contract_text]))
            guardrails = parse_guardrails(data.get("guardrails"), f"{cap.name} {cap.purpose} {spec.goal}",
                                          personal_data=personal)
            agent = AgentSpec(
                agent_name=str(data.get("agent_name") or f"{cap.id}_agent")[:100],
                description=str(data.get("description") or cap.purpose or "")[:500],
                tier=tier, tools=_kept(data.get("tools"), inv.get("tool_keys") or []),
                connectors=_kept(data.get("connectors"), inv.get("connector_ids") or []),
                document_library_ids=_kept(data.get("document_library_ids"), inv.get("library_ids") or []),
                knowledge_graph=bool(data.get("knowledge_graph")), requested_library=requested,
                model=resolve_agent_model(data.get("model")), temperature=temperature, guardrails=guardrails,
                agent_instructions=instructions,
                rationale={"design": str(data.get("reasoning") or "")[:1000]})
        added = prereq_apply.equip_agent_spec(ctx, agent, cap.id)
        if added:
            agent.rationale = {**(agent.rationale or {}), "prerequisites": "Added by your choices: " + ", ".join(added)}
        db_text = prereq_apply.database_instructions(ctx, cap.id)
        if db_text and "## Your databases" not in (agent.agent_instructions or ""):
            agent.agent_instructions = (agent.agent_instructions or "") + "\n\n" + db_text
        why = (data or {}).get("tool_rationale") if isinstance((data or {}).get("tool_rationale"), dict) else {}
        ctx.metadata.setdefault("tool_rationale", {})[cap.id] = [
            {"tool": t, "why": str(why.get(t) or ""), "description": tool_registry.describe_tool(t)}
            for t in agent.tools or [] if isinstance(t, str)]
        if not cap.outputs:
            outs = dc.output_schema_for(spec, cap.id)
            cap.outputs = list(((outs or {}).get("properties") or {}).keys()) or cap.outputs
        out_schema = dc.output_schema_for(spec, cap.id)
        entry: Dict[str, Any] = {"output_contract": _output_contract(cap)}
        if out_schema:
            entry["output_contract_detail"] = json.dumps(out_schema, ensure_ascii=False)
            entry["output_schema"] = out_schema
        ctx.metadata.setdefault("output_contracts", {})[cap.id] = entry
        return agent

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.config import settings

        targets = self._targets(ctx)
        if not targets:
            return await next(ctx)
        ctx.emit("status", {"message": f"Designing {len(targets)} agent(s)…"})
        for cap in targets:
            emit_sublayer(ctx, self.name, f"design:{cap.id}", "pending", label=f"Design {cap.name}")
        gate = asyncio.Semaphore(max(1, int(getattr(settings, "WORKFLOW_DESIGN_CONCURRENCY", 4) or 4)))

        async def one(cap: Any) -> None:
            async with gate:
                try:
                    data = await self._design_one(ctx, cap)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("agent design for %s failed: %s", cap.id, exc)
                    data = None
                agent = self._build(ctx, cap, data)
                cap.spec = agent
                ctx.emit("agent_designed", {
                    "capability": cap.id, "agent_name": agent.agent_name, "tier": agent.tier, "model": agent.model,
                    "temperature": agent.temperature, "tools": agent.tools,
                    "tool_rationale": ctx.metadata.get("tool_rationale", {}).get(cap.id),
                    "why_agent": cap.mode_rationale, "agent_needs_tools": cap.agent_needs_tools,
                    "connectors": agent.connectors, "document_library_ids": agent.document_library_ids,
                    "knowledge_graph": agent.knowledge_graph,
                    "output_contract": ctx.metadata.get("output_contracts", {}).get(cap.id, {}).get("output_contract"),
                    "instruction_chars": len(agent.agent_instructions or ""),
                    "guardrails": agent.guardrails.describe() if agent.guardrails else None,
                    "requested_library": agent.requested_library,
                    "reasoning": (agent.rationale or {}).get("design")})
                emit_sublayer(ctx, self.name, f"design:{cap.id}", "completed",
                              summary=f"{agent.agent_name} ({agent.model})")

        results = await asyncio.gather(*(one(c) for c in targets), return_exceptions=True)
        for cap, res in zip(targets, results):
            if isinstance(res, BaseException):
                logger.warning("agent design task for %s failed: %s", cap.id, res)
            if getattr(cap, "spec", None) is None:
                cap.spec = _minimal_spec(cap)
                emit_sublayer(ctx, self.name, f"design:{cap.id}", "completed", summary="composed from the capability")
        ctx.set_layer_summary(self.name, f"{len(targets)} agent(s) designed.")
        return await next(ctx)
