"""Two checks on agent creation: ``FacetConsistencyLayer`` reconciles the independently
made facet decisions before creation; ``AgentEvaluationLayer`` tests the created agent on
designed prompts, judges the answers, repairs failing tools and instructions, and re-runs
the failed tests.

Tests run through the same runner workflows use, so tool calls are real. Only
dynamic-tier tools are rebuilt, and only from their first failing call. A designed
agent's instructions are revised without asking; a person-written agent asks first
(``CONFIRM_REVISION_KEY``). An evaluation failure never blocks the agent.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Tuple

from app.core.context import PipelineContext
from app.core.decision import LONG_TIMEOUT_MS, decide, parse_json
from app.core.layer import Layer, NextFn
from app.core.stages import emit_sublayer

logger = logging.getLogger(__name__)

CONFIRM_REVISION_KEY = "agent_evaluation_confirm_revision"

EVAL_DESIGN_SYSTEM = """You design acceptance tests for a newly created AI agent.

You are given the agent's profile: the request it was built for, its requirement, its instructions, its tools and connectors, and whether guardrails screen its input.

Design {count} test prompts a real user would send, each checking something the agent must do well:
- the main task, end to end;
- a case that needs its tools (when it has any) — the test passes only if it uses them correctly;
- an edge case from its constraints or a missing piece of information, where it must state its assumptions instead of inventing facts.
Never design a test that asks for something the guardrails would rightly refuse, or that needs data the agent cannot reach.

For each test give "prompt" (the exact message) and "criteria" (2–4 concrete, checkable statements a correct answer satisfies).

Return JSON:
{"tests": [{"prompt": "...", "criteria": ["..."]}]}"""

JUDGE_SYSTEM = """You judge an AI agent's answers to acceptance tests.

For each test you get the prompt, its criteria, the agent's answer, and the tool calls it made (with their results and errors). A test passes only when the answer satisfies every criterion; a fabricated figure, source or tool result fails it; an answer that ignores a tool error fails it.

When tests fail because of the agent's instructions (a missing step, a wrong output format, a misunderstood scope), give "instruction_changes": specific edits to the instructions that would make them pass. Do not propose changes for failures caused by a tool error alone.

Return JSON:
{"results": [{"index": 0, "passed": true, "reason": "..."}],
 "instruction_changes": ["..."],
 "reasoning": "..."}"""

REVISE_SYSTEM = """You revise an AI agent's system instructions to apply the listed changes.

Keep everything that is not affected by a change exactly as it is: the role, the sections (ROLE, TASK, REASONING APPROACH, OUTPUT FORMAT, CONSTRAINTS, FALLBACK), the output format and every rule. Apply each change precisely where it belongs. Do not add guardrail or moderation text; the platform enforces it.

Return JSON:
{"instructions": "the full revised instructions", "changes": ["what you changed"]}"""


def _settings() -> Any:
    from app.config import settings

    return settings


# --------------------------------------------------------------------------- consistency
class FacetConsistencyLayer(Layer):
    name = "facet_consistency"
    label = "Check the decisions agree"
    detail = "Reconcile the model, tools and documents decided separately."

    def should_run(self, ctx: Any) -> bool:
        return self.enabled and not ctx.agent_id and not ctx.conversation_id and not ctx.error

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.app_settings import catalog

        spec = ctx.agent_spec
        s = _settings()
        notes: List[str] = []
        model = spec.model or s.DEFAULT_AGENT_MODEL
        st = catalog.model_status(model, "chat")
        if st.get("status") in ("retired", "deprecated") and st.get("replacement"):
            notes.append(f"{model} → {st['replacement']} ({st.get('message')})")
            model = st["replacement"]
            emit_sublayer(ctx, self.name, "current", "completed", label="Model is current", summary=notes[-1])
        else:
            emit_sublayer(ctx, self.name, "current", "completed", label="Model is current",
                          summary=st.get("message") or st.get("status"))
        acts = bool(spec.tools or spec.connectors or spec.document_library_ids or spec.knowledge_graph)
        if acts:
            fc = catalog.model_status(model, "function_calling")
            if fc.get("status") == "incapable":
                large = s.AGENT_MODEL_LARGE
                ls = catalog.model_status(large, "function_calling")
                if ls.get("status") in ("ok", "unchecked"):
                    notes.append(f"{model} cannot call tools → {large}")
                    model = large
                    emit_sublayer(ctx, self.name, "tools", "completed", label="Model can use tools", summary=notes[-1])
                else:
                    notes.append("cannot call tools and no capable model is configured")
                    emit_sublayer(ctx, self.name, "tools", "failed", label="Model can use tools", error=notes[-1])
            else:
                emit_sublayer(ctx, self.name, "tools", "completed", label="Model can use tools",
                              summary=fc.get("status"))
        req = ctx.requirements
        if req is not None and req.needs_documents and not spec.document_library_ids and not spec.requested_library:
            msg = "No library — the agent will say it cannot reach the documents."
            notes.append(msg)
            emit_sublayer(ctx, self.name, "documents", "failed", label="Documents are reachable", error=msg)
        spec.model = model
        ctx.metadata["facet_consistency"] = notes
        ctx.set_layer_summary(self.name, "; ".join(notes) or "The decisions agree.")
        return await next(ctx)


# --------------------------------------------------------------------------- evaluation
async def _decide(ctx: PipelineContext, system: str, user: str, phase: str) -> Dict[str, Any]:
    try:
        raw = await decide(ctx.client, _settings().ORCHESTRATOR_MODEL, system, user, phase=phase,
                           timeout_ms=LONG_TIMEOUT_MS, temperature=0.2)
        data = parse_json(raw)
        return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001
        logger.info("%s failed: %s", phase, exc)
        return {}


async def _ask_agent(agent_id: str, i: int, prompt: str) -> Tuple[str, List[Dict[str, Any]]]:
    from app.services import tool_registry
    from app.services.workflow_engine.models import StepType, WorkflowStep
    from app.services.workflow_engine.step_runners import run_agent_step

    log: List[Dict[str, Any]] = []
    token = tool_registry.TOOL_CALL_LOG.set(log)
    try:
        step = WorkflowStep(id=f"evaluation_{i}", type=StepType.AGENT,
                            config={"agent_id": agent_id, "query_template": "{{prompt}}"})
        res = await run_agent_step(step, {"prompt": prompt})
        if res.status == "failed":
            return f"(the agent failed: {str(res.error or '')[:500]})", log
        out = res.output
        return (out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)), log
    except Exception as exc:  # noqa: BLE001
        return f"(the agent failed: {type(exc).__name__}: {str(exc)[:400]})", log
    finally:
        tool_registry.TOOL_CALL_LOG.reset(token)


class AgentEvaluationLayer(Layer):
    name = "agent_evaluation"
    label = "Test the agent"
    detail = "Run designed tests, judge the answers and repair what fails."

    def should_run(self, ctx: Any) -> bool:
        return self.enabled and bool(getattr(_settings(), "AGENT_EVALUATION", True)) and not ctx.agent_id \
            and not ctx.conversation_id and bool(ctx.created_agent_id) and not ctx.error

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        try:
            await self._evaluate(ctx)
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent evaluation failed: %s", exc)
            ctx.set_layer_summary(self.name, f"Evaluation could not complete: {str(exc)[:200]}")
        return await next(ctx)

    def _profile(self, ctx: PipelineContext) -> Dict[str, Any]:
        spec = ctx.agent_spec
        req = ctx.requirements
        return {"request": ctx.query,
                "requirement": {k: getattr(req, k) for k in ("intent", "task_type", "domain", "deliverable",
                                                             "success_criteria", "constraints")} if req else {},
                "instructions": (spec.agent_instructions or "")[:6000], "tools": spec.tools or [],
                "connectors": spec.connectors or [], "guardrails": bool(spec.guardrails and spec.guardrails.enabled)}

    async def _run(self, ctx: PipelineContext, tests: List[Dict[str, Any]], idx: List[int], prefix: str) -> None:
        agent_id = ctx.created_agent_id

        async def one(i: int) -> None:
            emit_sublayer(ctx, self.name, f"{prefix}:{i}", "active", label=f"{prefix.title()} {i + 1}")
            answer, calls = await _ask_agent(agent_id, i, tests[i]["prompt"])
            tests[i]["answer"], tests[i]["tool_calls"] = answer, calls
            emit_sublayer(ctx, self.name, f"{prefix}:{i}", "completed", summary=answer[:200])

        await asyncio.gather(*(one(i) for i in idx))

    async def _judge(self, ctx: PipelineContext, tests: List[Dict[str, Any]], idx: List[int],
                     sub: str) -> Dict[str, Any]:
        emit_sublayer(ctx, self.name, sub, "active", label="Judge the answers")
        payload = [{"index": i, "prompt": tests[i]["prompt"], "criteria": tests[i]["criteria"],
                    "answer": str(tests[i].get("answer") or "")[:4000],
                    "tool_calls": [{k: c.get(k) for k in ("tool", "arguments", "result", "error")}
                                   for c in tests[i].get("tool_calls") or []][:10]} for i in idx]
        data = await _decide(ctx, JUDGE_SYSTEM, json.dumps(payload, ensure_ascii=False, default=str)[:30000],
                             "agent_evaluation_judge")
        judged = {r.get("index"): r for r in data.get("results") or [] if isinstance(r, dict)}
        for i in idx:
            r = judged.get(i)
            tests[i]["passed"] = bool(r and r.get("passed"))
            tests[i]["reason"] = (r or {}).get("reason") or ("" if r else "not judged")
        emit_sublayer(ctx, self.name, sub, "completed",
                      summary=f"{sum(1 for i in idx if tests[i]['passed'])} of {len(idx)} pass")
        return data

    async def _repair_tools(self, ctx: PipelineContext, tests: List[Dict[str, Any]], failed: List[int]) -> List[str]:
        from app.services import code_rebuild
        from app.services.tool_resolver import tool_resolver

        first: Dict[str, Dict[str, Any]] = {}
        for i in failed:
            for c in tests[i].get("tool_calls") or []:
                if c.get("tier") == "dynamic" and c.get("error") and c.get("tool") not in first:
                    first[c["tool"]] = c
        if not first:
            return []
        try:
            listing = {t.get("name"): t for t in await tool_resolver.list_tools() or [] if isinstance(t, dict)}
        except Exception:  # noqa: BLE001
            listing = {}
        rebuilt = []
        for name, call in first.items():
            rec = listing.get(name) or {}
            tool_id = rec.get("active_version_id") or rec.get("id")
            if not tool_id:
                continue
            emit_sublayer(ctx, self.name, f"tool:{name}", "active", label=f"Rebuild {name}")
            try:
                res = await code_rebuild.rebuild_from_failure(
                    tool_id, str(call.get("error") or "")[:2000],
                    comment="The agent's test call failed with this error; make the tool handle this input.",
                    failing_input=call.get("arguments") if isinstance(call.get("arguments"), dict) else None)
                ok = (res or {}).get("status") in ("approved", "pending_approval")
            except Exception as exc:  # noqa: BLE001
                ok, res = False, {"error": str(exc)}
            emit_sublayer(ctx, self.name, f"tool:{name}", "completed" if ok else "failed",
                          summary=str((res or {}).get("version") or ""), error=None if ok else str((res or {}).get(
                              "error") or (res or {}).get("message") or "rebuild failed")[:300])
            if ok:
                rebuilt.append(name)
        return rebuilt

    async def _revise(self, ctx: PipelineContext, changes: List[str]) -> bool:
        from app.services import agent_service

        spec = ctx.agent_spec
        emit_sublayer(ctx, self.name, "revise", "active", label="Revise the instructions")
        current = spec.agent_instructions or ""
        data = await _decide(ctx, REVISE_SYSTEM, json.dumps({"instructions": current, "changes": changes},
                                                            ensure_ascii=False)[:20000], "agent_evaluation_revise")
        revised = str(data.get("instructions") or "")
        if len(revised.strip()) < 200:
            emit_sublayer(ctx, self.name, "revise", "failed", error="the revision was too short to use")
            return False
        confirm = ctx.metadata.get(CONFIRM_REVISION_KEY)
        if confirm is not None:
            ok = confirm(current, revised, changes)
            ok = await ok if asyncio.iscoroutine(ok) else ok
            if not ok:
                emit_sublayer(ctx, self.name, "revise", "skipped", summary="declined")
                return False
        await agent_service.update_agent(ctx.client, ctx.created_agent_id, {"instructions": revised})
        spec.agent_instructions = revised
        if isinstance(ctx.agent_config, dict):
            ctx.agent_config["instructions"] = revised
        emit_sublayer(ctx, self.name, "revise", "completed", summary="; ".join(changes)[:300])
        return True

    async def _evaluate(self, ctx: PipelineContext) -> None:
        count = int(getattr(_settings(), "AGENT_EVALUATION_TESTS", 3) or 3)
        emit_sublayer(ctx, self.name, "design", "active", label="Design tests")
        data = await _decide(ctx, EVAL_DESIGN_SYSTEM.replace("{count}", str(count)),
                             json.dumps(self._profile(ctx), ensure_ascii=False, default=str), "agent_evaluation_design")
        tests = [{"prompt": str(t["prompt"]), "criteria": [str(c) for c in t.get("criteria") or []]}
                 for t in data.get("tests") or [] if isinstance(t, dict) and t.get("prompt")][:count]
        if not tests:
            emit_sublayer(ctx, self.name, "design", "failed", error="no tests were designed")
            ctx.set_layer_summary(self.name, "Evaluation could not complete: no tests were designed.")
            return
        emit_sublayer(ctx, self.name, "design", "completed", summary=f"{len(tests)} test(s)")
        all_idx = list(range(len(tests)))
        await self._run(ctx, tests, all_idx, "test")
        verdict = await self._judge(ctx, tests, all_idx, "judge")
        passed_first = sum(1 for t in tests if t["passed"])
        failed = [i for i in all_idx if not tests[i]["passed"]]
        rebuilt: List[str] = []
        revised = False
        if failed:
            rebuilt = await self._repair_tools(ctx, tests, failed)
            changes = [str(c) for c in verdict.get("instruction_changes") or [] if str(c).strip()]
            if changes:
                revised = await self._revise(ctx, changes)
            if rebuilt or revised:
                await self._run(ctx, tests, failed, "retest")
                await self._judge(ctx, tests, failed, "rejudge")
        passed_after = sum(1 for t in tests if t["passed"])
        result = {"tests": tests, "passed_first": passed_first, "tools_rebuilt": rebuilt,
                  "instructions_revised": revised, "passed_after": passed_after}
        ctx.metadata["agent_evaluation"] = result
        ctx.emit("agent_evaluation", result)
        summary = f"{passed_after} of {len(tests)} test(s) pass"
        if rebuilt:
            summary += f"; rebuilt {', '.join(rebuilt)}"
        if revised:
            summary += "; instructions revised"
        ctx.set_layer_summary(self.name, summary)


__all__ = ["FacetConsistencyLayer", "AgentEvaluationLayer", "CONFIRM_REVISION_KEY", "EVAL_DESIGN_SYSTEM",
           "JUDGE_SYSTEM", "REVISE_SYSTEM"]
